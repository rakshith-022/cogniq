"""
COGNIQ - login brute-force protection.

Tracks failed logins in memory, keyed two ways:
  * (ip, email)  - stops guessing one account's password from one place
  * ip           - stops one machine spraying guesses across many accounts
Keying by (ip, email) rather than email alone means an attacker can't lock a
real student out of their own account just by hammering it from elsewhere.

HONEST LIMITATION: state lives in this process's memory. With several server
workers each keeps its own counters (so the effective limit is higher), and a
restart clears them. A production deployment would back this with Redis; the
interface here (check / fail / success) is what that swap would implement.
"""
import threading
import time
from typing import Dict, List

import config


class LoginLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._fails: Dict[str, List[float]] = {}

    @staticmethod
    def _keys(ip: str, email: str):
        return f"{ip}|{(email or '').strip().lower()}", f"{ip}|*"

    def _prune(self, key: str, now: float) -> List[float]:
        window = config.LOGIN_LOCKOUT_SECONDS
        recent = [t for t in self._fails.get(key, []) if now - t < window]
        if recent:
            self._fails[key] = recent
        else:
            self._fails.pop(key, None)
        return recent

    def seconds_locked(self, ip: str, email: str) -> int:
        """0 if allowed, otherwise seconds until the oldest counted failure expires."""
        now = time.time()
        pair_key, ip_key = self._keys(ip, email)
        with self._lock:
            wait = 0
            for key, limit in ((pair_key, config.LOGIN_MAX_ATTEMPTS), (ip_key, config.LOGIN_IP_MAX_ATTEMPTS)):
                recent = self._prune(key, now)
                if len(recent) >= limit:
                    wait = max(wait, int(config.LOGIN_LOCKOUT_SECONDS - (now - recent[0])) + 1)
            return wait

    def record_failure(self, ip: str, email: str) -> None:
        now = time.time()
        with self._lock:
            for key in self._keys(ip, email):
                self._fails.setdefault(key, []).append(now)

    def record_success(self, ip: str, email: str) -> None:
        pair_key, _ = self._keys(ip, email)
        with self._lock:
            self._fails.pop(pair_key, None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


limiter = LoginLimiter()
