"""Concurrent sign-ins cannot exhaust the console's memory."""
import hashlib
import threading
import time
import unittest
from unittest import mock

from orch import auth

class SignIns(unittest.TestCase):
    def test_password_hashing_is_bounded_however_many_arrive(self):
        running, most, lock = 0, 0, threading.Lock()

        def slow(*args, **kwargs):
            nonlocal running, most
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.05)
            with lock:
                running -= 1
            return hashlib.sha256(b"x").digest()

        with mock.patch.object(auth.hashlib, "scrypt", slow):
            threads = [threading.Thread(target=auth._hash, args=("p", b"s")) for _ in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertLessEqual(most, 2)


if __name__ == "__main__":
    unittest.main()
