"""Tests for the DDI molecule crosswalk."""

# --- SOCKET BLOCK (principal ORDER 039e): tests never touch the network. Only loopback is reachable. ---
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
        raise NetworkBlocked("network blocked in tests (ORDER 039e): %s to %r; only loopback is allowed" % (what, host))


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
