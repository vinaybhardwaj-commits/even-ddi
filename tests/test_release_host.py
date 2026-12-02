"""Release lane: the API binds 0.0.0.0 ONLY when DDI_IN_CONTAINER=1; version falls back to a VERSION file."""
import os
import tempfile
import unittest

from api import serve, server, versions


class FakeMod:
    pass


class TestHostRule(unittest.TestCase):
    def test_loopback_always(self):
        for h in ("127.0.0.1", "localhost"):
            self.assertTrue(server.host_allowed(h, {}))
            self.assertTrue(server.host_allowed(h, {"DDI_IN_CONTAINER": "1"}))

    def test_all_interfaces_only_in_container(self):
        self.assertFalse(server.host_allowed("0.0.0.0", {}))
        self.assertFalse(server.host_allowed("0.0.0.0", {"DDI_IN_CONTAINER": "0"}))
        self.assertFalse(server.host_allowed("0.0.0.0", {"DDI_IN_CONTAINER": "true"}))
        self.assertTrue(server.host_allowed("0.0.0.0", {"DDI_IN_CONTAINER": "1"}))

    def test_nothing_else_even_in_container(self):
        for h in ("", "::", "192.168.1.5", "example.com", "0.0.0.1"):
            self.assertFalse(server.host_allowed(h, {"DDI_IN_CONTAINER": "1"}), h)

    def test_make_server_refuses_without_flag(self):
        old = os.environ.pop("DDI_IN_CONTAINER", None)
        try:
            with self.assertRaises(ValueError):
                server.make_server(object(), "0.0.0.0", 0, keys=object())
            self.assertEqual(serve.main(["--table", "x", "--host", "0.0.0.0"]), 2)
        finally:
            if old is not None:
                os.environ["DDI_IN_CONTAINER"] = old


class TestVersionFile(unittest.TestCase):
    def test_version_file_used_when_no_git(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = os.path.join(d, "engine"); os.mkdir(pkg)
            with open(os.path.join(d, "VERSION"), "w") as f:
                f.write("abc1234\n")
            m = FakeMod(); m.__file__ = os.path.join(pkg, "__init__.py")
            self.assertEqual(versions._version_file(pkg), "abc1234")

    def test_bad_version_file_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = os.path.join(d, "engine"); os.mkdir(pkg)
            with open(os.path.join(d, "VERSION"), "w") as f:
                f.write("x; rm -rf /\n")
            self.assertIsNone(versions._version_file(pkg))


if __name__ == "__main__":
    unittest.main()
