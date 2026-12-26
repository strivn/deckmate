from __future__ import annotations

import threading
import time
from collections.abc import Callable


class Clock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def wait(self, event: threading.Event, seconds: float) -> bool:
        return event.wait(seconds)

    def call_later(self, seconds: float, fn: Callable[[], None]) -> Callable[[], None]:
        timer = threading.Timer(seconds, fn)
        timer.daemon = True
        timer.start()
        return timer.cancel


REAL_CLOCK = Clock()
