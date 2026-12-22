"""Global keyboard shortcuts of the console. They work while the game has the focus.

    Alt+D     pause / unpause
    Alt+S     stop / start
    Shift+G   AFK Grind for the character that is logged in

A small thread registers the keys with Windows and waits for them. Pressing one only puts a message
in the console queue; the console does the work on its own thread, like the phone remote does.
"""
import ctypes
import threading
from ctypes import wintypes

MOD_ALT, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0004, 0x4000
WM_HOTKEY, WM_QUIT, WM_APP = 0x0312, 0x0012, 0x8000
WM_SET_ENABLED = WM_APP + 1                      # wParam 1 registers the keys, 0 releases them
KEYS = ((1, MOD_ALT, ord("D"), "pause"), (2, MOD_ALT, ord("S"), "startstop"),
        (3, MOD_SHIFT, ord("G"), "afkgrind"))      # (id, modifier, virtual key, command)


class Hotkeys:
    def __init__(self, send, log, enabled=True):
        """`send(command)` is called for each press; `log(text, level)` reports problems.
        With enabled=False no key is taken from other programs until set_enabled(True)."""
        self._send, self._log = send, log
        self._enabled = enabled
        self._thread_id = None
        self._taken = []

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="hotkeys").start()

    def set_enabled(self, on):
        """Turns the shortcuts on or off. Off releases the keys, so other programs get them back."""
        self._enabled = bool(on)
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_SET_ENABLED, int(self._enabled), 0)

    def _register(self, user32):
        for key_id, mod, vk, command in KEYS:
            if key_id in self._taken:
                continue
            if user32.RegisterHotKey(None, key_id, mod | MOD_NOREPEAT, vk):
                self._taken.append(key_id)
            else:
                label = "Alt" if mod == MOD_ALT else "Shift"
                self._log(f"Shortcut {label}+{chr(vk)} could not be registered (another program uses it).", "WARN")

    def _release(self, user32):
        for key_id in self._taken:
            user32.UnregisterHotKey(None, key_id)
        self._taken = []

    def stop(self):
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _loop(self):
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        if self._enabled:
            self._register(user32)
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_SET_ENABLED:
                    if msg.wParam:
                        self._register(user32)
                    else:
                        self._release(user32)
                elif msg.message == WM_HOTKEY and self._enabled:
                    for key_id, mod, vk, command in KEYS:
                        if msg.wParam == key_id:
                            self._send(command)
        finally:
            self._release(user32)
