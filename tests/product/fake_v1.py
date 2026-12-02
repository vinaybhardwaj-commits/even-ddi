"""Contract-faithful FAKE of the ORDER 071 API (ADD-071.md), used to validate test_contract_v1 until api-v1 ships the 071 round."""
import hashlib, hmac, json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import fakes

ENGINE_VERSION = "fake-0"


def serve(table_dir, keys, log_path, rate=50.0, burst=100):
    res, eng = fakes.FakeResolver(table_dir), fakes.FakeEngine(table_dir)
    buckets, lock = {}, threading.Lock()
    base = {"table_id": eng.table_id, "table_version": eng.table_id, "engine_version": ENGINE_VERSION, "api_version": "v1"}

    def key_id(k):
        h = hashlib.sha256(k.encode()).hexdigest()
        for e in keys:
            if hmac.compare_digest(h, e["sha256"]):
                return e["key_id"]
        return None

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, obj, hdr=None):
            b = json.dumps(dict(obj, **base), sort_keys=True).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
            for k, v in (hdr or {}).items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(b)

        def _auth(self):
            k = self.headers.get("Authorization", "")
            k = k[7:] if k.lower().startswith("bearer ") else self.headers.get("X-API-Key", "")
            return key_id(k) if k else None

        def _handle(self, method):
            u = urlparse(self.path); p = u.path
            body = None
            if method == "POST":
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if p in ("/v1/health", "/health"):
                return self._send(200, {"status": "ok", "refuted": eng.refuted, "pairs": len(eng.pairs)})
            if p == "/v1/version":
                return self._send(200, {"service_version": "fake", "resolver_version": "fake", "table_sha256": "0" * 64, "pack_format": "folder"})
            kid = self._auth()
            if not kid:
                return self._send(401, {"error": "unauthorized"})
            with lock:
                b = buckets.setdefault(kid, [burst, time.monotonic()])
                now = time.monotonic(); b[0] = min(burst, b[0] + (now - b[1]) * rate); b[1] = now
                ok = b[0] >= 1
                b[0] -= 1 if ok else 0
            if not ok:
                return self._send(429, {"error": "rate limited"}, {"Retry-After": "1"})
            t0 = time.perf_counter(); status = 200; out = {}
            if p in ("/v1/check", "/check") and method == "POST":
                try:
                    d = json.loads(body); items = d["items"]; assert isinstance(items, list)
                    cr = d.get("client_ref")
                    if cr is not None and not (isinstance(cr, str) and len(cr) <= 64 and all(c.isalnum() or c in "._:-" for c in cr)):
                        raise ValueError("client_ref")
                    out = fakes.compose(res, eng, items)
                except Exception:
                    status, out = 400, {"error": "bad input"}
                    d = {"items": [], "client_ref": None}
                else:
                    d["client_ref"] = cr
            elif p == "/v1/resolve" and method == "GET":
                q = (parse_qs(u.query).get("q") or [""])[0]
                out = res.resolve(q); d = {"items": [], "client_ref": None}
            else:
                status, out, d = 404, {"error": "not found"}, {"items": [], "client_ref": None}
            by = {}
            for a in out.get("alerts", []):
                by[a["grade"]] = by.get(a["grade"], 0) + 1
            with open(log_path, "a") as f:
                f.write(json.dumps({"ts": time.time(), "key_id": kid, "client_ref": d.get("client_ref"), "n_items": len(d.get("items", [])),
                                    "n_resolved": len(out.get("resolved", [])) - len(out.get("unresolved", [])), "n_unresolved": len(out.get("unresolved", [])),
                                    "n_alerts": by, "status": status, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}) + "\n")
            self._send(status, out)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1], lambda: (srv.shutdown(), srv.server_close())
