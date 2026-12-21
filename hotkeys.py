"""Global keyboard shortcuts of the console. They work while the game has the focus.

    Alt+D   pause / unpause
    Alt+S   stop / start

A small thread registers the keys with Windows and waits for them. Pressing one only puts a message
in the console queue; the console does the work on its own thread, like the phone remote does.
"""
import ctypes
import threading
from ctypes import wintypes

MOD_ALT, MOD_NOREPEAT = 0x0001, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
KEYS = ((1, ord("D"), "pause"), (2, ord("S"), "startstop"))   # (id, virtual key, command)


class Hotkeys:
    def __init__(self, send, log):
        """`send(command)` is called for each press; `log(text, level)` reports problems."""
        self._send, self._log = send, log
        self._thread_id = None

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="hotkeys").start()

    def stop(self):
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _loop(self):
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        taken = []
        for key_id, vk, command in KEYS:
            if user32.RegisterHotKey(None, key_id, MOD_ALT | MOD_NOREPEAT, vk):
                taken.append(key_id)
            else:
                self._log(f"Shortcut Alt+{chr(vk)} could not be registered (another program uses it).", "WARN")
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    for key_id, vk, command in KEYS:
                        if msg.wParam == key_id:
                            self._send(command)
        finally:
            for key_id in taken:
                user32.UnregisterHotKey(None, key_id)