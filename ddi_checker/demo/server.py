"""The page server: serves the static page and forwards a fixed set of paths to the checker in this process.
The checker's key stays in memory: it is never printed, written to disk or sent to the browser."""
import json
import os
import socket
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import v2

HERE = Path(__file__).resolve().parent
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json"}
MAX_CHECK = 200000
MAX_ADVISE = 2000000


def page_files():
    """URL name -> file. Only these files are ever served."""
    out = {p.name: p for p in (HERE / "static").iterdir() if p.suffix in TYPES and p.is_file()}
    out.update({p.name: p for p in HERE.glob("*.json") if p.is_file()})
    return out


class PageServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let a second program take a port that is already in use.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_handler(upstream, key, formulary, rules):
    files = page_files()
    # never through a proxy: the checker is in this process, and the key must not leave it
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    class Handler(BaseHTTPRequestHandler):
        sys_version = ""
        timeout = 30

        def version_string(self):
            return "ddi-demo"

        def log_message(self, *args):  # never log request data
            pass

        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                self.close_connection = True

        def _forward(self, path, body=None):
            headers = {}
            if body is not None:
                headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
            req = urllib.request.Request(upstream + path, data=body, headers=headers)
            try:
                try:
                    with local.open(req, timeout=5) as r:
                        status, data = r.status, r.read()
                except urllib.error.HTTPError as e:
                    status, data = e.code, e.read()
            except Exception as e:
                return self._send(503, {"blocked": True, "error": "interaction check unavailable",
                                        "why": type(e).__name__})
            self._send(status, data)

        def _body(self, limit):
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return None
            return self.rfile.read(n) if 0 <= n <= limit else None

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/v1/health", "/v1/version"):
                return self._forward(path)
            if path == "/api/formulary":
                return self._send(200, formulary)
            name = "index.html" if path == "/" else path[1:]
            f = files.get(name)
            if f is None:
                return self._send(404, {"error": "not found"})
            try:
                data = f.read_bytes()
            except OSError:
                return self._send(404, {"error": "not found"})
            self._send(200, data, TYPES[f.suffix])

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if path not in ("/api/check", "/v1/check", "/api/v2/advise"):
                return self._send(404, {"error": "not found"})
            advise = path == "/api/v2/advise"
            raw = self._body(MAX_ADVISE if advise else MAX_CHECK)
            if raw is None:
                return self._send(400, {"error": "bad length"})
            if not advise:
                return self._forward("/v1/check", raw)
            try:
                out = v2.advise(rules, json.loads(raw.decode("utf-8")))
            except (ValueError, RecursionError):
                return self._send(400, {"error": "bad advise request"})
            except Exception:
                return self._send(503, {"unavailable": True, "error": "v2 preview unavailable"})
            self._send(200, out)

    return Handler
