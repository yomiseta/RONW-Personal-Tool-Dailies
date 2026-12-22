"""LOGIN ONLY: two small pop-ups to choose an account and then one of its characters.

The bot then signs that character in as far as the game world (after Continue Adventure) and
stops there, with the game left open, so the player can take over."""
import tkinter as tk

import accounts
import theme
from widgets import GameButton

FONT_NAME = ("Consolas", -16)
ROW_H = 44


class LoginOnlyWindow:
    def __init__(self, root, log, position, start, heading="LOGIN ONLY"):
        """`start(account, number)` is called when a character is chosen. `heading` is the title
        of the account list (the same pop-ups are used to choose the character for AFK Grind)."""
        self.root, self.log, self.position, self.start = root, log, position, start
        self.heading = heading
        self.win = None          # the account list
        self.char_win = None     # the character list

    # ----- closing -----
    def close(self):
        self._close_chars()
        if self.win is not None:
            self.win.destroy()
            self.win = None

    def _close_chars(self):
        if self.char_win is not None:
            self.char_win.destroy()
            self.char_win = None

    def _popup(self, title, heading, sub, size, offset=(0, 0)):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=theme.BG)
        win.attributes("-topmost", True)
        win.geometry(f"{size[0]}x{size[1]}+{self.position[0] + offset[0]}+{self.position[1] + offset[1]}")
        tk.Label(win, text=heading, font=theme.FONT_TITLE, fg=theme.CYAN, bg=theme.BG).pack(pady=(12, 0))
        tk.Label(win, text=sub, font=theme.FONT_LOG, fg=theme.MUTED, bg=theme.BG).pack(pady=(2, 8))
        return win

    # ----- step 1: the accounts -----
    def open(self):
        if self.win is not None:
            self.win.lift()
            self.win.focus_force()
            return
        try:
            names = [acc.name for acc in accounts.load_all()]
        except accounts.AccountsError as err:
            self.log(str(err), "ERROR")
            return
        if not names:
            self.log("There is no account yet. Add one in ACCOUNTS.", "WARN")
            return
        win = self.win = self._popup(self.heading.title(), self.heading, "Choose the account.", (360, 520))
        win.protocol("WM_DELETE_WINDOW", self.close)
        bar = tk.Frame(win, bg=theme.BG)
        bar.pack(side="bottom", fill="x", padx=12, pady=12)
        GameButton(bar, "CLOSE", self.close, theme.RED).pack(fill="x", ipady=4)

        body = tk.Frame(win, bg=theme.PANEL, highlightthickness=2, highlightbackground=theme.CYAN)
        body.pack(fill="both", expand=True, padx=12)
        canvas = tk.Canvas(body, bg=theme.PANEL, highlightthickness=0, bd=0)
        scroll = tk.Scrollbar(body, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=theme.PANEL)
        item = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(item, width=e.width))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        for name in names:
            GameButton(inner, name, lambda n=name: self._choose_account(n), theme.GREEN).pack(
                fill="x", padx=8, pady=3, ipady=6)

    # ----- step 2: the characters -----
    def _choose_account(self, name):
        self._close_chars()
        win = self.char_win = self._popup("Characters", name, "Choose the character.", (320, 330), (380, 40))
        win.protocol("WM_DELETE_WINDOW", self._close_chars)
        for number, text in enumerate(("1st Character", "2nd Character", "3rd Character", "4th Character"), 1):
            GameButton(win, text, lambda n=number: self._choose_character(name, n), theme.CYAN).pack(
                fill="x", padx=24, pady=4, ipady=6)
        GameButton(win, "BACK", self._close_chars, theme.RED).pack(fill="x", padx=24, pady=(10, 0), ipady=4)

    def _choose_character(self, name, number):
        self.close()
        self.start(name, number)
