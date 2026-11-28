"""Client of the in-game bridge (\\\\.\\pipe\\pikoagent, served by native/proxy/control.cpp).
One text command per line, one reply line per command. The pipe takes one client at a time."""
from __future__ import annotations

import threading
import time


class BridgeError(RuntimeError):
    pass


class Bridge:
    PATH = r"\\.\pipe\pikoagent"

    def __init__(self, connect_timeout: float = 10.0):
        self._lock = threading.Lock()
        self._f = None
        self._connect(connect_timeout)

    def _connect(self, timeout: float):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                self._f = open(self.PATH, "r+b", buffering=0)
                return
            except OSError as e:   # game not running, or another client holds the pipe
                last = e
                time.sleep(0.3)
        raise BridgeError(f"cannot reach the game bridge ({last}); is PICO PARK running with the proxy DLL?")

    def cmd(self, line: str) -> str:
        with self._lock:
            for attempt in (0, 1):
                try:
                    self._f.write((line + "\n").encode())
                    out = bytearray()
                    while not out.endswith(b"\n"):
                        chunk = self._f.read(65536)
                        if not chunk:
                            raise BridgeError("bridge closed")
                        out += chunk
                    return out.decode().rstrip("\n")
                except (OSError, BridgeError):
                    if attempt:
                        raise
                    try:
                        self._f.close()
                    except OSError:
                        pass
                    self._connect(10.0)
        raise BridgeError("unreachable")

    def ok(self, line: str) -> str:
        r = self.cmd(line)
        if not r.startswith("ok") and not r.startswith("{"):
            raise BridgeError(f"{line.split()[0]}: {r}")
        return r

    def close(self):
        try:
            self._f.close()
        except OSError:
            pass
