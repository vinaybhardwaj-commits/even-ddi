"""Tests for the DDI molecule crosswalk."""

# --- SOCKET BLOCK (principal rule): tests never touch the network. Only loopback is reachable. ---
import ipaddress
import socket

_real_connect, _real_connect_ex = socket.socket.connect, socket.socket.connect_ex
_real_create_connection, _real_getaddrinfo = socket.create_connection, socket.getaddrinfo


class NetworkBlocked(OSError):
    pass


def _loopback(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host is None or host == "":
        return False
    h = str(host).strip().strip("[]").split("%")[0].lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _check(host, what):
    if not _loopback(host):
        raise NetworkBlocked("network blocked in tests: %s to %r; only loopback is allowed" % (what, host))


def _addr_host(sock, address):
    if sock.family == getattr(socket, "AF_UNIX", None):
        return "127.0.0.1"  # unix-domain sockets are local
    return address[0] if isinstance(address, tuple) else address


def _connect(self, address):
    _check(_addr_host(self, address), "connect")
    return _real_connect(self, address)


def _connect_ex(self, address):
    _check(_addr_host(self, address), "connect_ex")
    return _real_connect_ex(self, address)


def _create_connection(address, *a, **k):
    _check(address[0], "create_connection")
    return _real_create_connection(address, *a, **k)


def _getaddrinfo(host, *a, **k):
    _check(host, "getaddrinfo")
    return _real_getaddrinfo(host, *a, **k)


socket.socket.connect, socket.socket.connect_ex = _connect, _connect_ex
socket.create_connection, socket.getaddrinfo = _create_connection, _getaddrinfo
# --- END SOCKET BLOCK ---


# --- DDI_TABLE_DIR may be a .ddipack file (a team has no other copy of the table) ---
# Most tests read a table FOLDER. When DDI_TABLE_DIR names a .ddipack, it is unpacked once into a private temp folder
# for this run: DDI_TABLE_DIR then names that folder, and DDI_TABLE_PACK keeps the original file (test_three_ways uses it).
def _unpack_table_env():
    import atexit
    import csv
    import os
    import shutil
    import tempfile
    p = os.environ.get("DDI_TABLE_DIR")
    if not p or not os.path.isfile(p):
        return
    try:
        with open(p, "rb") as f:
            if not f.read(16).startswith(b"SQLite format 3"):
                return
    except OSError:
        return
    import ddipack
    d = tempfile.mkdtemp(prefix="ddi-testtable-")
    atexit.register(shutil.rmtree, d, True)
    with ddipack.open(p) as pack:
        for name in pack.names():
            cols = pack.columns(name)
            with open(os.path.join(d, name), "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(cols)
                for r in pack.rows(name):
                    w.writerow([r[c] for c in cols])
        with open(os.path.join(d, "RELEASE.json"), "w", encoding="utf-8", newline="") as f:
            f.write(pack.release_text)
    os.environ["DDI_TABLE_PACK"] = p
    os.environ["DDI_TABLE_DIR"] = d


_unpack_table_env()
