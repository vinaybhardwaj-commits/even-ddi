"""ddi-demo (python -m ddi_checker.demo): start the checker and the demo page on this computer.

Finds the released table (or downloads it once), verifies it, starts the checker on 127.0.0.1 on a free port with
a random key that lives only in memory, starts the page on http://localhost:8788 (or the next free port) and runs
until Ctrl+C. Standard library only; the same code on Linux, macOS and Windows."""
import argparse
import errno
import hashlib
import hmac
import os
import secrets
import signal
import socket
import sys
import threading
import time

MIN_PYTHON = (3, 10)
DEFAULT_PORT = 8788
PORT_TRIES = 50
EXIT_REFUSED = 2


class MemoryKeys:
    """One random key for this run. Only its digest is compared; nothing is written anywhere."""

    def __init__(self):
        self.key = secrets.token_urlsafe(32)
        self._digest = hashlib.sha256(self.key.encode("ascii")).digest()

    def authenticate(self, presented):
        if not isinstance(presented, str) or not presented:
            return None
        got = hashlib.sha256(presented.encode("utf-8", "replace")).digest()
        return "demo" if hmac.compare_digest(got, self._digest) else None


def _answers(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def bind_page(host, port, handler):
    """-> a listening page server on `port`, or on the next free port after it. Port 0 = any free port."""
    from .server import PageServer
    from .table import Refused
    last = port if port == 0 else min(65535, port + PORT_TRIES - 1)
    for p in range(port, last + 1):
        # "localhost" may reach either address, so a program listening on either one makes the port taken
        if p and (_answers("127.0.0.1", p) or _answers("::1", p)):
            continue
        try:
            return PageServer((host, p), handler)
        except OSError as e:
            if e.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(e, "winerror", None) not in (10013, 10048):
                raise Refused("The page cannot listen on %s port %d (%s)." % (host, p, e.strerror or "error")) from None
    raise Refused("No free port between %d and %d, so the page cannot start; choose another with --port." % (port, last))


class Demo:
    """The two servers of one run."""

    def __init__(self, table_path, host="127.0.0.1", port=DEFAULT_PORT):
        from api.ratelimit import RateLimiter
        from api.serve import load_service
        from api.server import make_server

        from . import table, v2
        from .server import make_handler
        self.checker = self.page = None
        self._threads = []
        table.require_checksum_file(table_path)
        try:
            service = load_service(str(table_path), expect_sha=table.CONTENT_SHA256)
            self.table_id = service.table_id
            self.keys = MemoryKeys()
            self.checker = make_server(service, "127.0.0.1", 0, self.keys, RateLimiter(50, 100), None)
            upstream = "http://127.0.0.1:%d" % self.checker.server_address[1]
            handler = make_handler(upstream, self.keys.key, table.formulary(table_path), v2.load_rules())
            self.page = bind_page(host, port, handler)
        except table.Refused:
            self.stop()
            raise
        except Exception as e:
            self.stop()
            table.verify(table_path)  # a wrong or damaged table gets its own plain sentence
            raise table.Refused("The demo could not start (%s: %s)." % (type(e).__name__, e)) from None
        except BaseException:
            self.stop()
            raise
        self.port = self.page.server_address[1]

    def start(self):
        for srv in (self.checker, self.page):
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            t.start()
            self._threads.append((srv, t))
        return self

    def stop(self):
        """Stop both servers and remove the temporary copy of the table. Safe to call twice."""
        for srv, t in reversed(self._threads):
            srv.shutdown()
            t.join(5)
        self._threads = []
        for srv in (self.page, self.checker):
            if srv is not None:
                srv.server_close()
        self.page = self.checker = None
        from api.serve import _cleanup
        _cleanup()


def _say(line):
    print(line, flush=True)


def _complain(line):
    print(line, file=sys.stderr, flush=True)


class Flag:
    """A yes/no mark with no lock inside, so a signal handler can set it at any moment."""

    def __init__(self):
        self._on = False

    def set(self):
        self._on = True

    def is_set(self):
        return self._on


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="ddi-demo", description="Start the interaction-check demo page on this computer.")
    ap.add_argument("--table", help="table file (.ddipack); default: DDI_TABLE, the cache folder, data/, else download")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="page port (default 8788; the next free one if taken)")
    ap.add_argument("--cache-dir", help="where a downloaded table is kept (default: your user cache folder)")
    ap.add_argument("--no-download", action="store_true", help="never use the internet")
    ap.add_argument("--host", default="127.0.0.1", help="page address; 0.0.0.0 is accepted only inside the container")
    return ap.parse_args(argv)


def run(a, stop, started=None):
    """Start, wait until `stop` is set, shut down. Raises table.Refused."""
    from api.server import host_allowed

    from . import table
    if not host_allowed(a.host):
        raise table.Refused("The address %s is not allowed: the demo listens on this computer only (0.0.0.0 is for "
                            "the demo container)." % a.host)
    if not 0 <= a.port <= 65535:
        raise table.Refused("The port %d is not a port number; use 1 to 65535." % a.port)
    cache = a.cache_dir or table.default_cache_dir()
    path, where = table.find_table(a.table, cache_dir=cache)
    if path is None:
        if a.no_download:
            raise table.Refused("No table was found and --no-download was given, so the demo will not start; give the "
                                "file with --table.")
        path = table.download(cache, out=_say)
        where = "downloaded just now"
    _say("Table file: %s (%s)" % (path, where))
    _say("Checking and loading the table. This can take a minute.")
    demo = Demo(path, a.host, a.port)
    try:
        demo.start()
        if started is not None:
            started.set()
        if a.port and demo.port != a.port:
            _say("Port %d is in use, so the page uses port %d." % (a.port, demo.port))
        _say("")
        _say("Demo page: http://localhost:%d" % demo.port)
        _say("Table: %s" % demo.table_id)
        if a.host == "0.0.0.0":
            _say("Running in a container: open the port you published with docker run -p.")
        _say("Press Ctrl+C to stop.")
        while not stop.is_set():
            time.sleep(0.2)
    finally:
        demo.stop()


def main(argv=None):
    if sys.version_info < MIN_PYTHON:
        _complain("This demo needs Python %d.%d or newer; this is Python %d.%d."
                  % (MIN_PYTHON + tuple(sys.version_info[:2])))
        return EXIT_REFUSED
    a = parse_args(argv)
    from . import table
    stop, started = Flag(), Flag()

    def on_signal(signum, frame):
        # once the servers run, only ask for the end: a second Ctrl+C must not cut the clean-up short
        if started.is_set():
            stop.set()
        else:
            raise KeyboardInterrupt

    old = {}
    if threading.current_thread() is threading.main_thread():
        # Ctrl+C (and Ctrl+Break on Windows, and a container stop) end the run through the same clean path
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                old[sig] = signal.signal(sig, on_signal)
    try:
        if hasattr(os, "getuid"):  # remove temporary table copies left by a run that was killed
            from api.serve import reap_stale_temp_dirs
            reap_stale_temp_dirs()
        run(a, stop, started)
    except KeyboardInterrupt:
        pass
    except table.Refused as e:
        _complain(str(e))
        return EXIT_REFUSED
    finally:
        for sig in old:
            signal.signal(sig, signal.SIG_IGN)
        from api.serve import _cleanup
        _cleanup()
        for sig, handler in old.items():
            signal.signal(sig, handler if handler is not None else signal.SIG_DFL)
    _say("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
