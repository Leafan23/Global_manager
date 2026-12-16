from concurrent.futures import CancelledError
from contextvars import ContextVar


_stop = ContextVar("scan_stop", default=None)


def checkpoint():
    event = _stop.get()
    if event is not None and event.is_set():
        raise CancelledError()


def scan_until_stopped(event, read):
    token = _stop.set(event)
    try:
        checkpoint()
        result = read()
        checkpoint()
        return result
    finally:
        _stop.reset(token)
