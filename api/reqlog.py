"""Request log: JSON lines, never item text. See api.core.Service.log_record for the fields."""
import json
import os
import threading

DEFAULT_LOG = os.path.join(os.path.expanduser("~"), "ddi-staging", "requests.log")


class RequestLog:
    def __init__(self, path=DEFAULT_LOG):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        self._f = os.fdopen(fd, "a", encoding="utf-8", errors="backslashreplace", buffering=1)  # line-buffered: one write per record

    def write(self, rec):
        try:
            line = json.dumps(rec, sort_keys=True, ensure_ascii=True) + "\n"  # ASCII only: cannot fail to encode
            with self._lock:
                self._f.write(line)
        except Exception:  # the log must never break an answer
            pass
