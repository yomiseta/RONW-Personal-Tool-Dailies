"""The console window: control buttons, skin, log and the ACTION status bar."""
import collections
import ctypes
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog

import accounts
import accounts_window
import actions
import config_window
import AfkGrind
import hotkeys
import login_only_window
import picker
import remote
import screen
import settings
import skin
import theme
from automation import Automation
from widgets import GameButton

IDLE, RUNNING, PAUSED = "IDLE", "RUNNING", "PAUSED"


class Console:
    BAR_H = 44  # height of the ACTION status bar at the bottom edge

    def __init__(self):
        self.root = tk.Tk()
        self.state = IDLE
        self.stopping = False
        self.automation = None
        self.settings = settings.load()
        self.ui_queue = queue.Queue()  # messages from the worker thread to the GUI thread
        self.history = collections.deque(maxlen=800)   # the log lines, for the remote control page
        self.history_lock = threading.Lock()
        self._line_number = 0
        self.action_text = actions.IDLE


        # The console takes the left quarter of the work area (the screen minus the taskbar).
        left, top, right, bottom = screen.get_work_area()
        self.w = (right - left) // 4
        self.h = bottom - top
        self.top_h = self.h // 2
        self.log_h = self.h - self.top_h - self.BAR_H
        # Everything to the right of the console is reserved for the launcher and the game: (x, y, w, h).
        self.game_area = (left + self.w, top, (right - left) - self.w, self.h)

        self.root.title("RONW AUTOniBOSS")
        self.root.overrideredirect(True)
        self.on_top = tk.BooleanVar(value=bool(self.settings.get("always_on_top", True)))
        self.keys_on = tk.BooleanVar(value=bool(self.settings.get("key_commands", True)))
        self.root.attributes("-topmost", self.on_top.get())
        self._geometry = f"{self.w}x{self.h}+{left}+{top}"
        self.root.geometry(self._geometry)
        self.root.configure(bg=theme.BG)
        self._minimized = False
        self.root.bind("<Map>", self._on_map)

        self._build_top()
        self._build_log()
        self._build_action_bar()
        self._refresh_buttons()
        self.root.after(50, self._drain_queue)
        self.log("Console ready. Press START.", "OK")
        self.picker = picker.Picker(self.root, self.log, lambda: self.state != IDLE or not self.keys_on.get())
        self.picker.start()
        self.accounts_window = accounts_window.AccountsWindow(
            self.root, self.settings, self.log, (self.game_area[0] + 40, self.game_area[1] + 40))
        self.config_window = config_window.ConfigWindow(
            self.root, self.log, (self.game_area[0] + 40, self.game_area[1] + 40))
        self.login_only_window = login_only_window.LoginOnlyWindow(
            self.root, self.log, (self.game_area[0] + 40, self.game_area[1] + 40), self.start_login_only)
        self.last_char = None        # (account, character) logged in by LOGIN ONLY; the game is still open
        self.afk_window = login_only_window.LoginOnlyWindow(
            self.root, self.log, (self.game_area[0] + 40, self.game_area[1] + 40), self.start_afk_grind,
            heading="AFK GRIND")
        self.remote = remote.start_if_enabled(self)    # the phone page, only when REMOTE = on in config.ini
        # Alt+D pauses or resumes, Alt+S stops or starts, also while the game has the focus.
        self.hotkeys = hotkeys.Hotkeys(lambda command: self.ui_queue.put(("hotkey", command)), self.log,
                                       enabled=self.keys_on.get())
        self.hotkeys.start()
        self.root.after(300, self._show_in_taskbar)

    # ---------- layout ----------
    def _build_top(self):
        self.canvas = tk.Canvas(self.root, width=self.w, height=self.top_h,
                                highlightthickness=0, bd=0, bg=theme.BG)
        self.canvas.place(x=0, y=0)
        self._apply_skin()

        title = "RONW AUTOniBOSS"
        cx, cy = self.w // 2, 32
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (-2, 2), (2, -2)):
            self.canvas.create_text(cx + dx, cy + dy, text=title, fill="#e8f4ff", font=theme.FONT_TITLE)
        self.canvas.create_text(cx, cy, text=title, fill="#0a1020", font=theme.FONT_TITLE)
        self.status_id = self.canvas.create_text(self.w // 2, 64, text="", fill=theme.TEXT, font=theme.FONT_STATUS)

        bw, bh, x = self.w - 60, 44, 30
        self.btn_start = GameButton(self.canvas, "START", self.on_start_stop, theme.GREEN)
        self.btn_pause = GameButton(self.canvas, "PAUSE", self.on_pause, theme.YELLOW)
        self.btn_quit = GameButton(self.canvas, "QUIT", self.on_quit, theme.RED)
        self.btn_accounts = GameButton(self.canvas, "ACCOUNTS", self.on_accounts, theme.CYAN)
        self.btn_config = GameButton(self.canvas, "CONFIG", self.on_config, theme.TEXT)
        self.btn_login_only = GameButton(self.canvas, "LOGIN ONLY", self.on_login_only, theme.GREEN)
        self.btn_skin = GameButton(self.canvas, "CHANGE SKIN", self.on_change_skin, theme.MAGENTA)
        for i, btn in enumerate((self.btn_start, self.btn_pause, self.btn_quit)):
            self.canvas.create_window(x, 100 + i * 56, window=btn, anchor="nw", width=bw, height=bh)
        self.canvas.create_window(x, 100 + 3 * 56, window=self.btn_accounts, anchor="nw", width=bw, height=bh)
        self.canvas.create_window(x, 100 + 4 * 56, window=self.btn_config, anchor="nw", width=bw, height=bh)
        # The skin button sits at the bottom of this area; on a short screen the rows are packed closer.
        step = min(56, max(40, (self.top_h - 84 - 100 - bh - 6) // 5))
        self.canvas.create_window(x, 100 + 5 * step, window=self.btn_login_only, anchor="nw", width=bw, height=bh)
        self.canvas.create_window(x, self.top_h - 84, window=self.btn_skin, anchor="nw", width=bw, height=36)
        self.top_check = tk.Checkbutton(
            self.canvas, text="Always on top", variable=self.on_top, command=self.on_toggle_top,
            font=theme.FONT_LOG, fg=theme.TEXT, bg=theme.BG, activebackground=theme.BG,
            activeforeground=theme.GREEN, selectcolor=theme.BG, highlightthickness=0, bd=0,
            cursor="hand2", anchor="w")
        self.canvas.create_window(x, self.top_h - 42, window=self.top_check, anchor="nw", width=bw // 2 - 4, height=30)
        self.keys_check = tk.Checkbutton(
            self.canvas, text="Key Command", variable=self.keys_on, command=self.on_toggle_keys,
            font=theme.FONT_LOG, fg=theme.TEXT, bg=theme.BG, activebackground=theme.BG,
            activeforeground=theme.GREEN, selectcolor=theme.BG, highlightthickness=0, bd=0,
            cursor="hand2", anchor="w")
        self.canvas.create_window(x + bw // 2, self.top_h - 42, window=self.keys_check, anchor="nw",
                                  width=bw // 2, height=30)
        self.btn_minimize = GameButton(self.canvas, "\u2013", self.on_minimize, theme.YELLOW)
        self.canvas.create_window(self.w - 6, 6, window=self.btn_minimize, anchor="ne", width=40, height=28)

    def _build_log(self):
        frame = tk.Frame(self.root, bg=theme.PANEL, highlightthickness=2, highlightbackground=theme.CYAN)
        frame.place(x=0, y=self.top_h, width=self.w, height=self.log_h)
        scroll = tk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(frame, bg=theme.PANEL, fg=theme.TEXT, font=theme.FONT_LOG, wrap="word",
                                bd=0, highlightthickness=0, state="disabled", yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        scroll.config(command=self.log_text.yview)
        for level, color in (("INFO", theme.TEXT), ("OK", theme.GREEN), ("WARN", theme.YELLOW),
                             ("ERROR", theme.RED)):
            self.log_text.tag_config(level, foreground=color)
        self.log_text.tag_config("TIME", foreground=theme.MUTED)

    def _build_action_bar(self):
        """The permanent ACTION bar along the bottom edge of the console."""
        bar = tk.Frame(self.root, bg=theme.BG, highlightthickness=2, highlightbackground=theme.MAGENTA)
        bar.place(x=0, y=self.h - self.BAR_H, width=self.w, height=self.BAR_H)
        tk.Label(bar, text="ACTION", font=theme.FONT_STATUS, fg=theme.MUTED, bg=theme.BG).pack(
            side="left", padx=(10, 8))
        self.action_label = tk.Label(bar, text=actions.IDLE, font=theme.FONT_BTN, fg=theme.CYAN,
                                     bg=theme.BG, anchor="w")
        self.action_label.pack(side="left", fill="x", expand=True)

    def _apply_skin(self):
        # Tk discards an image that has no Python reference, so it is stored on self.
        self.skin_image = skin.load_skin(self.settings["skin"], (self.w, self.top_h))
        if hasattr(self, "skin_item"):
            self.canvas.itemconfig(self.skin_item, image=self.skin_image)
        else:
            self.skin_item = self.canvas.create_image(0, 0, image=self.skin_image, anchor="nw")
            self.canvas.tag_lower(self.skin_item)

    # ---------- messages from any thread ----------
    def log(self, message, level="INFO"):
        """Adds a line to the log. Safe to call from any thread."""
        stamp = time.strftime("%H:%M:%S")
        with self.history_lock:    # the remote control page reads the same lines
            self._line_number += 1
            self.history.append((self._line_number, stamp, level, message))
        self.ui_queue.put(("log", stamp, level, message))

    def set_action(self, text):
        """Changes the text of the ACTION bar. Safe to call from any thread."""
        self.action_text = text
        self.ui_queue.put(("action", text))

    def _drain_queue(self):
        """Applies queued updates on the GUI thread. Tk widgets must only be touched from that thread."""
        try:
            while True:
                try:
                    item = self.ui_queue.get_nowait()
                except queue.Empty:
                    break
                self._handle(item)
        finally:
            self.root.after(50, self._drain_queue)

    def _handle(self, item):
        kind = item[0]
        if kind == "log":
            _, stamp, level, message = item
            self.log_text.config(state="normal")
            self.log_text.insert("end", f"[{stamp}] ", "TIME")
            self.log_text.insert("end", f"{message}\n", level)
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 1000:  # keep the log bounded during long runs
                self.log_text.delete("1.0", f"{lines - 1000}.0")
            self.log_text.config(state="disabled")
            self.log_text.see("end")
        elif kind == "action":
            self.action_label.config(text=item[1])
        elif kind == "done":  # the worker finished, failed or was stopped
            self.state = IDLE
            self.stopping = False
            self.automation = None
            self._refresh_buttons()
        elif kind == "remote":  # a button pressed on the phone page
            self._remote_command(item[1])
        elif kind == "hotkey":  # Alt+D or Alt+S
            self._hotkey_command(item[1])

    def _hotkey_command(self, command):
        """Alt+D pauses a running bot and resumes a paused one. Alt+S stops a running or paused bot
        and starts an idle one. Like the remote, it does nothing when it makes no sense."""
        if command == "pause":
            if self.state in (RUNNING, PAUSED):
                self.log("Shortcut Alt+D.", "INFO")
                self.on_pause()
        elif command == "afkgrind":
            self.log("Shortcut Shift+G.", "INFO")
            self.on_afk_grind()
        elif command == "startstop":
            self.log("Shortcut Alt+S.", "INFO")
            if self.state == IDLE and not self.settings.get("launcher_path"):
                self.log("The launcher is not selected yet. Press START once.", "WARN")
                return
            self.on_start_stop()

    def _remote_command(self, command):
        """Carries out a command of the phone page like the matching button, and only when it makes
        sense in the current state, so a late or repeated tap does nothing."""
        self.log(f"Remote control: {command}.", "INFO")
        if command == "start" and self.state == IDLE:
            if not self.settings.get("launcher_path"):
                self.log("Remote control: the launcher is not selected yet. Press START on the PC once.", "WARN")
                return
            self.on_start_stop()
        elif command == "stop" and self.state != IDLE and not self.stopping:
            self.on_start_stop()
        elif command == "pause" and self.state == RUNNING:
            self.on_pause()
        elif command == "resume" and self.state == PAUSED:
            self.on_pause()
        

    # ---------- buttons ----------
    def _refresh_buttons(self):
        running = self.state != IDLE
        if self.stopping:
            self.btn_start.set_text("STOPPING...")
        else:
            self.btn_start.set_text("STOP" if running else "START")
        self.btn_start.set_enabled(not self.stopping)
        self.btn_pause.set_text("UNPAUSE" if self.state == PAUSED else "PAUSE")
        self.btn_pause.set_enabled(running and not self.stopping)
        text, color = {IDLE: ("IDLE", theme.MUTED), RUNNING: ("RUNNING", theme.GREEN),
                       PAUSED: ("PAUSED", theme.YELLOW)}[self.state]
        self.canvas.itemconfig(self.status_id, text=f"STATUS: {text}", fill=color)

    def _ensure_launcher_path(self):
        """Returns the saved launcher executable and asks for it on first use. None if the user cancels."""
        path = self.settings.get("launcher_path", "")
        if path:
            return path
        self.log("Select the RONW launcher .exe (first time only)...", "INFO")
        path = filedialog.askopenfilename(
            title="Select the Ragnarok The New World launcher",
            filetypes=[("Programs", "*.exe"), ("All files", "*.*")])
        if not path:
            self.log("No launcher selected. Not started.", "WARN")
            return None
        self.settings["launcher_path"] = path
        settings.save(self.settings)
        return path

    def on_start_stop(self):
        if self.stopping:
            return
        if self.state == IDLE:
            path = self._ensure_launcher_path()
            if not path:
                return
            self.last_char = None      # a normal run closes the game, so Shift+G no longer has a character
            self.accounts_window.close()
            self.config_window.close(force=True)
            self.automation = Automation(
                log=self.log, set_action=self.set_action,
                on_done=lambda: self.ui_queue.put(("done",)),
                launcher_path=path, area=self.game_area)
            self.state = RUNNING
            self.log("Automation STARTED.", "OK")
            self.automation.start()
        else:
            self.stopping = True
            self.log("Stopping...", "WARN")
            self.automation.stop()
        self._refresh_buttons()


    def on_accounts(self):
        if self.state != IDLE:
            self.log("The account list can only be changed while the automation is stopped.", "WARN")
            return
        self.accounts_window.open()


    def on_afk_grind(self):
        """Shift+G: AFK Grind for the character that LOGIN ONLY logged in. When the console does not
        know which character is in the game, the account and character are asked first."""
        if self.state != IDLE:
            self.log("AFK Grind can only be started while the automation is stopped.", "WARN")
            return
        if self.last_char:
            self.start_afk_grind(*self.last_char)
        else:
            self.afk_window.open()

    def start_afk_grind(self, name, number):
        """Starts AFK Grind for a character, in the game that is already open."""
        if self.state != IDLE:
            return
        label = accounts.char_label(name, number)
        monster = accounts.afk_monster(self.settings, name, number)
        if monster == AfkGrind.NONE:
            self.log(f"AFK Grind: no monster is set for {label}. Choose one in ACCOUNTS > CHAR.", "WARN")
            return
        if AfkGrind.get(monster) is None:
            self.log(f"AFK Grind: there is no file for the monster {monster} in the AfkGrind folder.", "ERROR")
            return
        self.accounts_window.close()
        self.config_window.close(force=True)
        self.last_char = None
        self.automation = Automation(
            log=self.log, set_action=self.set_action,
            on_done=lambda: self.ui_queue.put(("done",)),
            launcher_path=self.settings.get("launcher_path", ""), area=self.game_area,
            afk=(name, number, monster))
        self.state = RUNNING
        self.log(f"AFK Grind started: {label}, {monster}.", "OK")
        self.automation.start()
        self._refresh_buttons()

    def on_login_only(self):
        if self.state != IDLE:
            self.log("LOGIN ONLY can only be used while the automation is stopped.", "WARN")
            return
        self.login_only_window.open()

    def start_login_only(self, name, number):
        """Starts a run that only signs the chosen character in (up to the game world)."""
        if self.state != IDLE:
            return
        path = self._ensure_launcher_path()
        if not path:
            return
        self.accounts_window.close()
        self.config_window.close(force=True)
        self.automation = Automation(
            log=self.log, set_action=self.set_action,
            on_done=lambda: self.ui_queue.put(("done",)),
            launcher_path=path, area=self.game_area, login_only=(name, number))
        self.state = RUNNING
        self.last_char = (name, number)      # the game stays open with this character: Shift+G uses it
        self.log(f"LOGIN ONLY started: {name}, character {number}.", "OK")
        self.automation.start()
        self._refresh_buttons()

    def on_config(self):
        if self.state != IDLE:
            self.log("The config can only be changed while the automation is stopped.", "WARN")
            return
        self.config_window.open()


    def on_pause(self):
        if self.stopping or self.automation is None:
            return
        if self.state == RUNNING:
            self.state = PAUSED
            self.automation.pause()
            self.log("Paused. It stops at the next step.", "WARN")
        elif self.state == PAUSED:
            self.state = RUNNING
            self.automation.resume()
            self.log("Resumed.", "OK")
        self._refresh_buttons()

    # ---------- window: minimize, taskbar, always on top ----------
    def _show_in_taskbar(self):
        """The console has no title bar (overrideredirect), so Windows does not list it in the
        taskbar. Giving its window the "app window" style makes it show there, like a normal app."""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            style = user32.GetWindowLongW(hwnd, -20)                 # GWL_EXSTYLE
            user32.SetWindowLongW(hwnd, -20, (style & ~0x00000080) | 0x00040000)   # no tool window, app window
            self.root.withdraw()
            self.root.after(30, self.root.deiconify)
        except Exception:
            pass

    def on_minimize(self):
        """Minimizes to the taskbar. A window without a title bar cannot be iconified, so the
        title bar is given back for the moment and taken away again when the window is restored."""
        self._minimized = True
        self.root.overrideredirect(False)
        self.root.iconify()

    def _on_map(self, event):
        if event.widget is self.root and self._minimized and self.root.state() == "normal":
            self._minimized = False
            self.root.overrideredirect(True)
            self.root.geometry(self._geometry)
            self.root.attributes("-topmost", self.on_top.get())
            self.root.after(50, self._show_in_taskbar)

    def on_toggle_top(self):
        """The "Always on top" tick box: when it is off, other apps can cover the console."""
        self.root.attributes("-topmost", self.on_top.get())
        self.settings["always_on_top"] = self.on_top.get()
        settings.save(self.settings)

    def on_toggle_keys(self):
        """The "Key Command" tick box: off releases Alt+D, Alt+S and Shift+G (and the picker keys
        are ignored), so no key command works and other programs can use those keys."""
        on = self.keys_on.get()
        self.hotkeys.set_enabled(on)
        self.settings["key_commands"] = on
        settings.save(self.settings)
        self.log("Key commands are on." if on else "Key commands are off.")

    def on_quit(self):
        self.hotkeys.stop()
        if self.automation:
            self.automation.stop()
        self.root.destroy()

    def on_change_skin(self):
        path = filedialog.askopenfilename(title="Choose a skin image",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp")])
        if not path:
            return
        self.settings["skin"] = path
        settings.save(self.settings)
        self._apply_skin()
        self.log(f"Skin changed: {path}", "INFO")

    def run(self):
        self.root.mainloop()