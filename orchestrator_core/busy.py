"""Google's temporary limits: wait a little, try twice more, then say so."""

from __future__ import annotations

import re
import time
from typing import Callable, TypeVar

T = TypeVar("T")

WAITS = (1.0, 3.0)  # Seconds before the second and the third try.
_BUSY = re.compile(r"RESOURCE_EXHAUSTED|\b(?:429|503)\b|too many requests", re.I)


class GoogleBusy(Exception):
    """Google was still busy after every try."""


def is_busy(text: object) -> bool:
    return bool(_BUSY.search(str(text or "")))


def busy_line(language: str = "en") -> str:
    if language == "es":
        return "Google está ocupado. Inténtalo de nuevo en un minuto."
    return "Google is busy. Try again in a minute."


def retry(call: Callable[[], T], failure: Callable[[T], object] = lambda _result: "") -> T:
    """Run `call`. Retry only temporary limits, whether raised or found by `failure`."""
    for wait in (*WAITS, None):
        try:
            result = call()
        except Exception as error:
            if not is_busy(error):
                raise
            if wait is None:
                raise GoogleBusy(str(error)) from error
        else:
            if wait is None or not is_busy(failure(result)):
                return result
        time.sleep(wait)
    raise AssertionError("unreachable")
