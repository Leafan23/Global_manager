from queue import Empty, Queue
from threading import Thread


def submit(window, action, callback):
    completed = Queue()

    def worker():
        try:
            completed.put(action())
        except Exception as error:
            completed.put(error)

    def poll():
        try:
            result = completed.get_nowait()
        except Empty:
            window.after(80, poll)
            return
        callback(result)

    Thread(target=worker).start()
    window.after(80, poll)
