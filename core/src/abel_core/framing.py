"""Bounded JSON replies on short-lived Unix connections."""

import json
import socket
import time


def reply_line(sock: socket.socket, limit: int = 65536):
    timeout = sock.gettimeout() or 5
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) <= limit:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        sock.settimeout(left)
        chunk = sock.recv(min(4096, limit + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
        if b"\n" in chunk:
            try:
                return json.loads(data.partition(b"\n")[0].decode("utf-8"))
            except RecursionError:
                raise ValueError("Too many nested objects") from None
    raise ValueError("Incomplete or oversized reply")
