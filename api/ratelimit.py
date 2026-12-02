"""Token bucket per key_id."""
import math
import threading
import time


def parse_rate(s):
    """'50' or '50:100' -> (rate_per_s, burst)."""
    parts = str(s).split(":")
    rate = float(parts[0])
    burst = float(parts[1]) if len(parts) > 1 else rate * 2
    if rate <= 0 or burst < 1:
        raise ValueError("rate must be > 0 and burst >= 1")
    return rate, burst


class RateLimiter:
    def __init__(self, rate=50.0, burst=100.0, clock=time.monotonic):
        self.rate, self.burst, self.clock = float(rate), float(burst), clock
        self._b = {}
        self._lock = threading.Lock()

    def take(self, key_id):
        """-> (allowed, retry_after_seconds)."""
        now = self.clock()
        with self._lock:
            tokens, last = self._b.get(key_id, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self._b[key_id] = (tokens - 1.0, now)
                return True, 0
            self._b[key_id] = (tokens, now)
            return False, max(1, int(math.ceil((1.0 - tokens) / self.rate)))
