"""HTTP layer: ThreadingHTTPServer, JSON in/out, loopback only, API-key auth, rate limit, request log."""
import json
import os
import select
import socket
import threading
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
    "/v1/monograph": ("GET", True, "monograph"),
    "/v1/search": ("GET", True, "search"),
}


def make_handler(service, keys, limiter, reqlog, fail_limiter=None, read_timeout=10.0, unrecognised=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = read_timeout  # socket timeout: a stalled client cannot hold a thread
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
            if close or self.server.draining:
                close = True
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
            if getattr(self, "request_version", "HTTP/0.9") not in ("HTTP/1.0", "HTTP/1.1"):
                self.request_version = "HTTP/1.1"  # never the HTTP/0.9 form (no status line)
            try:
                self._send(code, service.error(short), close=True)
            except OSError:
                self.close_connection = True

        def _drain(self):
            """Discard a small unread body (<= MAX_BODY, bounded by the socket timeout) so the client can read
            the answer. Larger bodies are NOT drained: the connection is closed after the answer."""
            try:
                left = int(self.headers.get("Content-Length") or 0)
                if left > MAX_BODY:
                    return
                while left > 0:
                    chunk = self.rfile.read(min(65536, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            except (ValueError, OSError):
                self.close_connection = True

        def handle_one_request(self):
            srv = self.server
            srv._waiting_begin(self.connection, self._fresh)
            try:
                super().handle_one_request()
            finally:
                srv._waiting_end()
                self._fresh = False
                if srv.draining:  # answered: do not keep the connection for another request
                    self.close_connection = True

        _fresh = True

        def parse_request(self):
            self.server._waiting_end()  # the request line has arrived: this connection is now busy
            ok = super().parse_request()
            if ok and self.request_version == "HTTP/0.9":  # version-less request line: answer with a status line
                self.request_version = "HTTP/1.0"
                self.close_connection = True
            return ok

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
            for k in ("minor_withheld", "needs_input"):  # counts only; written when there is something to count
                if info.get(k):
                    rec[k] = info[k]
            try:
                reqlog.write(rec)
            except Exception:
                pass  # logging must never break an answer

        def _count_unrecognised(self, info):
            """The optional unrecognised-name log: strings and counts only, nothing else of the request."""
            if unrecognised is not None:
                unrecognised.add(info.get("unrecognised", ()))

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
            if method == "HEAD" and name in ("health", "version"):
                method = want                  # HEAD of a GET route: the same status and headers, no body (_send)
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
                self._count_unrecognised(info)
                return self._send(status, body)
            if name in ("monograph", "search"):
                q = parse_qs(parts.query, keep_blank_values=True)
                one = lambda k: (q.get(k) or [None])[0]
                status, body, info = service.monograph_api(name, one("q"), one("form") or one("strength"), one("limit"))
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
                self._log(t0, path, key_id, 413)
                return self._send(413, service.error("request body over %d bytes" % MAX_BODY), close=True)
            try:
                raw = self.rfile.read(n)
            except socket.timeout:  # stalled sender: give up, answer, close
                self._log(t0, path, key_id, 408)
                return self._send(408, service.error("timed out reading the request body"), close=True)
            if len(raw) != n:
                self._log(t0, path, key_id, 400)
                return self._send(400, service.error("body shorter than Content-Length"), close=True)
            status, obj, info = service.check(raw)
            self._log(t0, path, key_id, status, info)
            self._count_unrecognised(info)
            self._send(status, obj)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")
        do_DELETE = do_PATCH = do_OPTIONS = do_PUT

        def do_HEAD(self):
            self._handle("HEAD")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    FRESH_GRACE = 1.0  # drain: a new connection that has sent nothing this long after the signal is closed

    def __init__(self, *a, **k):
        self._conns = 0          # connection threads alive (counted from accept, so a thread that has not started yet is counted)
        self._waiting = {}       # thread id -> [socket, fresh]: connections blocked waiting for a request line
        self._idle = threading.Condition()
        self.draining = False    # plain attributes: set from the signal handler, which must not take a lock
        self.drain_t0 = 0.0
        super().__init__(*a, **k)

    def begin_drain(self):
        """Mark the server as draining (safe from a signal handler: no lock, no I/O). Answers sent from now on
        carry Connection: close and idle keep-alive connections are closed by drain()."""
        if not self.draining:
            self.drain_t0 = time.monotonic()
            self.draining = True

    def process_request(self, request, client_address):
        with self._idle:
            self._conns += 1
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._done()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._waiting_end()
            self._done()

    def _done(self):
        with self._idle:
            self._conns -= 1
            self._idle.notify_all()

    def _waiting_begin(self, sock, fresh):
        with self._idle:
            self._waiting[threading.get_ident()] = [sock, fresh]

    def _waiting_end(self):
        with self._idle:
            self._waiting.pop(threading.get_ident(), None)

    def _sweep_waiting(self):
        """Close (read side) every connection that is only waiting for a next request and has nothing to read:
        keep-alive connections at once, brand-new ones after FRESH_GRACE. One with bytes already arrived is left
        alone: it is a request and gets its answer."""
        with self._idle:
            cands = [v[:] for v in self._waiting.values()]
        grace_over = time.monotonic() - self.drain_t0 >= self.FRESH_GRACE
        for sock, fresh in cands:
            if fresh and not grace_over:
                continue
            try:
                if select.select([sock], [], [], 0)[0]:
                    continue
                sock.shutdown(socket.SHUT_RD)
            except (OSError, ValueError):
                pass

    def drain(self, timeout=10.0):
        """Shutdown path (SIGTERM), called after serve_forever has stopped: serve the connections already waiting in
        the listen queue, close the listening socket (new connections are refused from here on), close idle
        keep-alive connections, then wait up to `timeout` seconds for the requests in flight.
        Returns the number of requests still running when the time ran out (0 = all finished)."""
        self.begin_drain()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline and select.select([self.socket], [], [], 0.05)[0]:
                self._handle_request_noblock()
        except (OSError, ValueError):
            pass
        try:
            self.socket.close()
        except OSError:
            pass
        while True:
            self._sweep_waiting()
            with self._idle:
                if self._conns <= 0:
                    return 0
                left = deadline - time.monotonic()
                if left <= 0:
                    return max(0, self._conns - len(self._waiting))  # requests being served; idle ones are just closed
                self._idle.wait(min(left, 0.02))

    def server_bind(self):
        super().server_bind()
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def get_request(self):
        s, a = super().get_request()
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s, a


def make_server(service, host="127.0.0.1", port=0, keys=None, limiter=None, reqlog=None, fail_limiter=None,
                read_timeout=10.0, unrecognised=None):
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
                  make_handler(service, keys, limiter, reqlog, fail_limiter, read_timeout, unrecognised))
