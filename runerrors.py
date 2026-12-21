"""The problems of the current run, for the ERRORS page of the phone remote.

The list is emptied when a run starts, so it only ever shows what happened in the live run.
Each entry holds the account (or character) that was skipped, the reason, and the file name of the
error screenshot in the Logs folder, when one was taken."""
import threading
import time

_lock = threading.Lock()
_items = []


def clear():
    """Starts a new list. Called when a run starts."""
    with _lock:
        _items.clear()


def add(account, message, screenshot=None):
    """Records one problem. `screenshot` is the file name inside the Logs folder, or None."""
    with _lock:
        _items.append({"time": time.strftime("%H:%M:%S"), "account": account or "",
                       "message": str(message), "shot": screenshot or None})


def items():
    """A copy of the problems so far, oldest first."""
    with _lock:
        return [dict(item) for item in _items]


def shot_names():
    """The screenshot file names that belong to this run's problems."""
    with _lock:
        return {item["shot"] for item in _items if item["shot"]}