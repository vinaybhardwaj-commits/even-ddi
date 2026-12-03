"""SIGTERM drain: every accepted connection is answered, keep-alive connections do not hold the stop, no false 'cut' line."""
import json
import signal
import socket
import threading
import time
import unittest

from tests import test_api_r5 as r5

_free_port = r5._free_port

BODY = json.dumps({"items": [{"text": "warfarin 5 mg tablet"}, {"text": "aspirin 75 mg tablet"}]}).encode()


class Drain(r5.ServeProcess):
    def req(self, port, close):
        return ("POST /v1/check HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\n"
                "Content-Length: %d\r\n%s\r\n" % (self.keys.key, len(BODY), "Connection: close\r\n" if close else "")
                ).encode() + BODY

    def up(self):
        pack = self.build_pack()
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        return p, port

    @staticmethod
    def err(p):
        return [l for l in p.stderr.read().splitlines() if l.strip() and not l.startswith("WARNING:")]

    @staticmethod
    def read_one(c):
        """One response read by its Content-Length (the connection stays open)."""
        data = b""
        while b"\r\n\r\n" not in data:
            data += c.recv(65536)
        head, _, rest = data.partition(b"\r\n\r\n")
        n = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length:")][0].split(b":")[1])
        while len(rest) < n:
            rest += c.recv(65536)
        return head + b"\r\n\r\n" + rest

    @staticmethod
    def read_all(c):
        data = b""
        try:
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
        except OSError:
            pass
        return data

    def test_concurrent_requests_just_before_sigterm_all_answered(self):
        runs = 20
        for _ in range(runs):
            p, port = self.up()
            socks = [socket.create_connection(("127.0.0.1", port), timeout=20) for _ in range(8)]
            req = self.req(port, True)
            for c in socks:
                c.sendall(req)
            p.send_signal(signal.SIGTERM)          # a few ms after the requests went out
            for c in socks:
                data = self.read_all(c)
                c.close()
                self.assertTrue(data.startswith(b"HTTP/1.1 200"), data[:80])
                self.assertIn(b'"alerts"', data)
            self.assertEqual(p.wait(timeout=20), 0)
            self.assertEqual(self.err(p), [])

    def test_idle_keepalive_does_not_hold_the_stop(self):
        p, port = self.up()
        c = socket.create_connection(("127.0.0.1", port), timeout=20)
        c.sendall(self.req(port, False))
        first = self.read_one(c)
        self.assertTrue(first.startswith(b"HTTP/1.1 200"), first[:80])
        self.assertNotIn(b"Connection: close", first)   # not draining yet: kept alive
        time.sleep(0.3)
        t0 = time.monotonic()
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(self.err(p), [])          # no "cut" line
        self.assertEqual(c.recv(10), b"")               # the idle connection was closed
        c.close()

    def test_keepalive_request_in_flight_is_answered_then_closed(self):
        p, port = self.up()
        c = socket.create_connection(("127.0.0.1", port), timeout=20)
        c.sendall(self.req(port, False))
        self.assertTrue(self.read_one(c).startswith(b"HTTP/1.1 200"))
        head = self.req(port, False)
        c.sendall(head[:-5])                            # second request on the same connection, body half sent
        time.sleep(0.3)
        p.send_signal(signal.SIGTERM)
        time.sleep(0.3)
        c.sendall(head[-5:])
        data = self.read_all(c)                         # answered, with Connection: close, then EOF
        c.close()
        self.assertTrue(data.startswith(b"HTTP/1.1 200"), data[:80])
        self.assertIn(b"Connection: close", data.split(b"\r\n\r\n")[0])
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual(self.err(p), [])

    def test_slow_request_answered_and_new_connection_refused(self):
        p, port = self.up()
        c = socket.create_connection(("127.0.0.1", port), timeout=20)
        r = self.req(port, True)
        c.sendall(r[:-20])
        time.sleep(0.3)
        p.send_signal(signal.SIGTERM)
        time.sleep(0.8)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        c.sendall(r[-20:])
        data = self.read_all(c)
        c.close()
        self.assertTrue(data.startswith(b"HTTP/1.1 200"), data[:80])
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual(self.err(p), [])


for _n in [n for n in dir(r5.ServeProcess) if n.startswith("test_") and n not in Drain.__dict__]:
    setattr(Drain, _n, None)  # the base class's own tests run in test_api_r5, not again here


if __name__ == "__main__":
    unittest.main()
