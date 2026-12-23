"""Pairing codes and paired phones. Only hashes of the phones' tokens are stored."""
import hashlib
import json
import os
import secrets
import time

MAX_FAILS = 5
PAUSE_SECONDS = 60


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, path, on_code=lambda code: None, clock=time.monotonic):
        self.path = path
        self.on_code = on_code  # called with each replacement code, not the first
        self.clock = clock
        self.fails = 0
        self.blocked_until = 0.0
        self.code = self._random_code()

    @staticmethod
    def _random_code():
        return f"{secrets.randbelow(10**8):08d}"

    def new_code(self):
        self.code = self._random_code()
        self.fails = 0
        self.on_code(self.code)

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return list(json.load(f))
        except (FileNotFoundError, ValueError, TypeError):
            return []

    def wait_seconds(self):
        return max(0, round(self.blocked_until - self.clock()))

    def pair(self, code):
        """Return a token for the phone, or None. A code works once."""
        if self.clock() < self.blocked_until:
            return None
        digits = "".join(c for c in str(code) if c in "0123456789")
        if not secrets.compare_digest(digits, self.code):
            self.fails += 1
            if self.fails >= MAX_FAILS:
                self.blocked_until = self.clock() + PAUSE_SECONDS
                self.new_code()
            return None
        token = secrets.token_urlsafe(32)
        hashes = self._load() + [_hash(token)]
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(hashes, f)
        os.replace(tmp, self.path)
        self.new_code()
        return token

    def check(self, token):
        # Reads the file each time, so forgetting phones takes effect at once.
        if not token:
            return False
        h = _hash(token)
        return any(secrets.compare_digest(h, str(x)) for x in self._load())
