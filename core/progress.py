from contextvars import ContextVar


_listener = ContextVar("progress_listener", default=None)


def with_progress(action, listener):
    token = _listener.set(listener)
    try:
        return action()
    finally:
        _listener.reset(token)


def report_progress(done, total=None):
    listener = _listener.get()
    if listener is not None:
        listener((done, total))
