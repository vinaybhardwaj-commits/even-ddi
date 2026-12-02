"""HTTP layer: ThreadingHTTPServer, JSON in/out, loopback only, API-key auth, rate limit, request log."""
import json
import os
import socket
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

MAX_BODY = 256 * 1024
ALLOWED_HOSTS = ("127.0.0.1", "localhost")
CONTAINER_HOST = "0.0.0.0"  # all-interfaces bind: ONLY inside a container that sets DDI_IN_CONTAINER=1


def host_allowed(host, environ=None):
    """Loopback always; 0.0.0.0 only when DDI_IN_CONTAINER=1 (the container's own network namespace)."""
    env = os.environ if environ is None else environ
    return host in ALLOWED_HOSTS or (host == CONTAINER_HOST and env.get("DDI_IN_CONTAINER") == "1")

# path -> (method, needs_key, handler name). /check and /health are deprecated aliases of /v1/*.
ROUTES = {
    "/v1/check": ("POST", True, "check"), "/check": ("POST", True, "check"),
    "/v1/health": ("GET", False, "health"), "/health": ("GET", False, "health"),
    "/v1/version": ("GET", False, "version"),
    "/v1/resolve": ("GET", True, "resolve"),
}


def make_handler(service, keys, limiter, reqlog, fail_limiter=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ddi-api"
        sys_version = ""

        def log_message(self, *a):  # never log request data
            pass

        def _send(self, status, obj, close=False, headers=None):
            try:
                data = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
            except (UnicodeEncodeError, ValueError):
                data = json.dumps(obj, sort_keys=True, ensure_ascii=True).encode("ascii")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if getattr(self, "command", None) != "HEAD":
                self.wfile.write(data)

        def send_error(self, code, message=None, explain=None):
            """Replace the stdlib HTML error page: every answer is JSON with the version fields."""
            try:
                short = self.responses[code][0].lower()
            except (KeyError, TypeError):
                short = "error"
            try:
                self._send(code, service.error(short), close=True)
            except OSError:
                self.close_connection = True

        def _drain(self, limit=8 * 1024 * 1024):
            """Discard an unread (bounded) body so the client can read the answer."""
            try:
                left = min(int(self.headers.get("Content-Length") or 0), limit)
            except ValueError:
                return
            while left > 0:
                chunk = self.rfile.read(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)

        def _key(self):
            h = self.headers.get("Authorization", "")
            if h[:7].lower() == "bearer ":
                return h[7:].strip()
            return (self.headers.get("X-API-Key") or "").strip()

        def _log(self, t0, path, key_id, status, info=None):
            if reqlog is None:
                return
            info = info or {}
            rec = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                   "path": path, "key_id": key_id, "status": status,
                   "client_ref": info.get("client_ref"),
                   "n_items": info.get("n_items", 0), "n_resolved": info.get("n_resolved", 0),
                   "n_unresolved": info.get("n_unresolved", 0),
                   "alerts_by_grade": info.get("alerts_by_grade", {}),
                   "context_present": bool(info.get("context_present", False)),
                   "unresolved": info.get("unresolved", []), "no_data": info.get("no_data", []),
                   "no_row_pairs": info.get("no_row_pairs", []),
                   "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3)}
            if info.get("no_row_pairs_total", 0) > len(rec["no_row_pairs"]):
                rec["no_row_pairs_total"] = info["no_row_pairs_total"]
            try:
                reqlog.write(rec)
            except Exception:
                pass  # logging must never break an answer

        def _handle(self, method):
            try:
                self._handle1(method)
            except (BrokenPipeError, ConnectionError):
                self.close_connection = True
            except Exception:  # last resort: JSON 500 with the version fields; no request text is logged
                self.close_connection = True
                try:
                    self._log(time.perf_counter(), "?", None, 500)
                    self._send(500, service.error("internal error"), close=True)
                except Exception:
                    pass

        def _handle1(self, method):
            t0 = time.perf_counter()
            parts = urlsplit(self.path)
            path = parts.path
            route = ROUTES.get(path)
            if route is None:
                self._drain()
                return self._send(404, service.error("not found"), close=True)
            want, needs_key, name = route
            if method != want:
                self._drain()
                return self._send(405, service.error("use %s for %s" % (want, path)), close=True,
                                  headers={"Allow": want})
            key_id = None
            if needs_key:
                key_id = keys.authenticate(self._key())
                if key_id is None:
                    self._drain()
                    if fail_limiter is not None:  # failed auth: per remote address bucket
                        ok, retry = fail_limiter.take(self.client_address[0])
                        if not ok:
                            self._log(t0, path, None, 429)
                            return self._send(429, service.error("rate limit exceeded", retry_after=retry),
                                              close=True, headers={"Retry-After": str(retry)})
                    self._log(t0, path, None, 401)
                    return self._send(401, service.error("unauthorized"), close=True,
                                      headers={"WWW-Authenticate": "Bearer"})
                ok, retry = limiter.take(key_id)
                if not ok:
                    self._drain()
                    self._log(t0, path, key_id, 429)
                    return self._send(429, service.error("rate limit exceeded", retry_after=retry),
                                      close=True, headers={"Retry-After": str(retry)})
            if name == "health":
                return self._send(200, service.health())
            if name == "version":
                return self._send(200, service.version())
            if name == "resolve":
                q = parse_qs(parts.query, keep_blank_values=True)
                one = lambda k: (q.get(k) or [None])[0]
                status, body, info = service.resolve(one("q"), one("code"), one("form"), one("route"))
                self._log(t0, path, key_id, status, info)
                return self._send(status, body)
            # check
            if self.headers.get("Transfer-Encoding"):
                self._log(t0, path, key_id, 400)
                return self._send(400, service.error("chunked bodies not supported; send Content-Length"), close=True)
            cl = self.headers.get("Content-Length")
            if cl is None:
                self._log(t0, path, key_id, 411)
                return self._send(411, service.error("Content-Length required"), close=True)
            try:
                n = int(cl)
                if n < 0:
                    raise ValueError
            except ValueError:
                self._log(t0, path, key_id, 400)
                return self._send(400, service.error("bad Content-Length"), close=True)
            if n > MAX_BODY:
                self._drain()
                self._log(t0, path, key_id, 413)
                return self._send(413, service.error("request body over %d bytes" % MAX_BODY), close=True)
            raw = self.rfile.read(n)
            if len(raw) != n:
                self._log(t0, path, key_id, 400)
                return self._send(400, service.error("body shorter than Content-Length"), close=True)
            status, obj, info = service.check(raw)
            self._log(t0, path, key_id, status, info)
            self._send(status, obj)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")
        do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_PUT

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def server_bind(self):
        super().server_bind()
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def get_request(self):
        s, a = super().get_request()
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s, a


def make_server(service, host="127.0.0.1", port=0, keys=None, limiter=None, reqlog=None, fail_limiter=None):
    if not host_allowed(host):
        raise ValueError("refusing to bind %r: loopback only (127.0.0.1/localhost); 0.0.0.0 needs DDI_IN_CONTAINER=1" % host)
    if keys is None:
        raise ValueError("an API key store is required (auth is not optional)")
    if limiter is None:
        from .ratelimit import RateLimiter
        limiter = RateLimiter()
    if fail_limiter is None:
        from .ratelimit import RateLimiter as _RL
        fail_limiter = _RL(10, 20)  # failed auth per remote address: 10/s, burst 20
    return Server(("127.0.0.1" if host == "localhost" else host, port),
                  make_handler(service, keys, limiter, reqlog, fail_limiter))
