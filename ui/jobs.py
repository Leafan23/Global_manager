from collections import deque
from queue import Empty, Queue
from threading import Thread
from core.progress import with_progress


def submit(window, action, callback, *, progress=None):
    completed = Queue()
    updates = deque(maxlen=1)

    def worker():
        try:
            completed.put(with_progress(action, updates.append) if progress else action())
        except Exception as error:
            completed.put(error)

    def poll():
        try:
            result = completed.get_nowait()
        except Empty:
            if updates:
                progress(*updates.pop())
            window.after(80, poll)
            return
        callback(result)

    Thread(target=worker).start()
    window.after(80, poll)
