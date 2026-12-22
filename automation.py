"""Background worker that runs the whole job without freezing the console.

Every step goes through sleep(), wait_until() or checkpoint(). Those are the places
where PAUSE blocks the worker and STOP ends it.
"""
import os
import re
import threading
import time
import traceback

import accounts
import actions
import daily_goals
import goals
import humanize
import ingame
import launcher
import logbook
import progress
import runerrors
import scene
import settings
import winutil
from character import WorldNotFound
from errors import Halt, Stopped, StepFailed
from collections import namedtuple

# One run of one character: the account, the character number (1 to 4) and the name used for it in
# the log, the ACTION bar, the daily progress and the file names (the account name for the first one).
Job = namedtuple("Job", "acc number label")


GOAL_TIMEOUT = 900     # seconds one goal may take before the bot gives up
MAX_FAILURES = 3       # failed passes in a row before the goal is abandoned
MAX_POPUP_RESCUES = 2  # times per goal that a stray pop-up may be closed before the bot gives up
CLOSE_WAIT = 20        # seconds the game gets to close by itself before its process is ended


class Automation:
    def __init__(self, log, set_action, on_done, launcher_path, area, login_only=None, afk=None):
        self._console_log = log         # callable: log(message, level)
        self.log = self._log            # every log line also goes to the log file
        self.set_action = set_action    # callable: set_action(text)
        self.on_done = on_done          # called once when the job ends, whatever the reason
        self.launcher_path = launcher_path
        self.area = area                # (x, y, w, h) of the free space right of the console
        self._logbook = logbook.LogFile()
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._thread = None
        self.action = actions.IDLE      # the current goal; the loops below run while it stays unchanged
        self.account = ""               # the account being automated, shown in the ACTION bar
        self.login_only = login_only    # (account name, character number): sign in only, then stop
        self.afk = afk                  # (account name, character number, monster name): AFK Grind only

    # ----- logging -----
    def _log(self, message, *level):
        self._logbook.add(message)
        self._console_log(message, *level)

    def _save_log(self):
        """Writes everything shown in the console during this run to the Logs folder,
        together with a screenshot of the game as it was when the run ended."""
        try:
            hwnd = goals.game_window()
        except Exception:
            hwnd = None
        try:
            saved = self._logbook.save(hwnd)
        except OSError as err:
            self._console_log(f"The log file could not be saved: {err}", "WARN")
            return
        if saved:
            log_path, shot_path = saved
            self._console_log(f"Log saved: Logs/{log_path.name}")
            if shot_path:
                self._console_log(f"Screenshot saved: Logs/{shot_path.name}")

    # ----- control, called from the GUI thread -----
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._resume.set()  # wake the worker if it is paused

    def pause(self):
        self._resume.clear()

    def resume(self):
        self._resume.set()

    def stopping(self):
        return self._stop.is_set()

    # ----- helpers used by the steps -----
    def checkpoint(self):
        """Raises Stopped after STOP and blocks while paused. Returns the seconds spent paused."""
        if self._stop.is_set():
            raise Stopped()
        paused = 0.0
        if not self._resume.is_set():
            started = time.monotonic()
            self._resume.wait()
            paused = time.monotonic() - started
        if self._stop.is_set():
            raise Stopped()
        return paused

    def sleep(self, seconds):
        """Sleeps while still reacting to PAUSE and STOP. Returns the seconds spent paused."""
        end = time.monotonic() + seconds
        paused_total = 0.0
        while True:
            paused_total += self.checkpoint()
            remaining = end + paused_total - time.monotonic()
            if remaining <= 0:
                return paused_total
            time.sleep(min(0.05, remaining))

    def wait_until(self, check, timeout, interval=0.7):
        """Calls check() repeatedly until it returns a truthy value, which is then returned.
        Returns None on timeout. Time spent paused does not count towards the timeout."""
        end = time.monotonic() + timeout
        while True:
            end += self.checkpoint()
            value = check()
            if value:
                return value
            if time.monotonic() >= end:
                return None
            end += self.sleep(interval)

    # ----- goals -----
    def _set_goal(self, title):
        self.action = title   # the goal loop compares against this, so it stays the plain title
        named = self.account and re.search(rf"\b{re.escape(self.account)}\b", title, re.IGNORECASE)
        if self.account and not named:
            self.set_action(f"{self.account} - {title}")
        else:
            self.set_action(title)

    def _close_stray_popup(self):
        """Last check before a goal is given up: a pop-up inside the game may be covering the screen.
        Returns True when its X was clicked."""
        hwnd = goals.game_window()
        if hwnd is None:
            return False
        try:
            return ingame.close_stray_popup(self, hwnd)
        except StepFailed:
            return False

    def _rescued(self, goal, rescues):
        """True when a stray pop-up was found and closed, so the goal may be tried again."""
        return (getattr(goal, "in_game", False) and rescues < MAX_POPUP_RESCUES
                and self._close_stray_popup())

    def pursue(self, goal):
        """Works on one goal until it is verified as done.
        The goal is re-checked from the screen on every pass, so the bot never assumes a step worked.
        Before a goal is given up, the screen is checked once for a stray pop-up that may be the cause."""
        self._set_goal(goal.title)
        started = time.monotonic()
        failures = 0
        rescues = 0
        while self.action == goal.title:
            started += self.checkpoint()
            if goal.is_done(self):
                self.log(f"Goal done: {goal.title}", "OK")
                return
            if time.monotonic() - started > getattr(goal, "timeout", GOAL_TIMEOUT):
                raise StepFailed(f"Goal not reached in time: {goal.title}")
            try:
                goal.step(self)
                failures = 0
            except WorldNotFound:
                raise   # the workflow restarts the game
            except Halt as err:
                if self._rescued(goal, rescues):
                    rescues += 1
                    failures = 0
                    self.log(f"A pop-up was covering the game and was closed. Trying again. ({err})", "WARN")
                    continue
                raise   # a problem that repeating cannot fix: stop right away
            except StepFailed as err:
                failures += 1
                if failures >= MAX_FAILURES:
                    if self._rescued(goal, rescues):
                        rescues += 1
                        failures = 0
                        self.log(f"A pop-up was covering the game and was closed. Trying again. ({err})", "WARN")
                        continue
                    raise
                self.log(f"{err} Trying again ({failures}/{MAX_FAILURES - 1})...", "WARN")
                self.sleep(2.0)

    # ----- the job itself -----
    def _run(self):
        self._logbook = logbook.LogFile()   # a new log for every run
        try:
            self._workflow()
        except Stopped:
            self.log("Automation stopped.", "WARN")
        except StepFailed as err:
            self.log(str(err), "ERROR")
            runerrors.add(self.account, err)
        except Exception as err:  # an unexpected bug: show it in the log and in the terminal
            self.log(f"Unexpected error: {type(err).__name__}: {str(err)[:200]}", "ERROR")
            traceback.print_exc()
        finally:
            if not self.login_only and not self.afk:
                self._save_log()          # LOGIN ONLY and AFK Grind (Shift+G) write no log file
            self.account = ""
            self.set_action(actions.IDLE)
            self.on_done()

    def _pending_accounts(self):
        """The checked accounts' characters that still have something to do today, in list order.
        Each account runs its chosen characters one after the other (the first one by default)."""
        cfg = settings.load()
        queue = accounts.enabled(cfg)
        if not queue:
            raise StepFailed("No account is checked. Open ACCOUNTS and tick at least one.")
        pending = []
        for acc in queue:
            for number in accounts.chars_of(cfg, acc.name):
                label = accounts.char_label(acc.name, number)
                if progress.is_complete(label):
                    self.log(f"{label}: all daily activities are already done today. Skipped.")
                else:
                    pending.append(Job(acc, number, label))
        return queue, pending

    def _snapshot_error(self, name):
        """A picture of the game at the moment of the problem. Returns the file name, or None."""
        try:
            return self._logbook.snapshot(goals.game_window(), name)
        except Exception:
            return None

    def _login(self, job):
        """Logs the character in. When the game world is not found, the game is closed and opened once
        more. When that fails as well, WorldNotFound goes to the caller, which skips the character."""
        acc = job.acc
        try:
            self.pursue(goals.LoginGoal(acc.name, acc.password, job.number, job.label))
        except WorldNotFound as err:
            self.log(f"{err} Restarting the game...", "WARN")
            self._close_game("Closing the game to open it again...")
            self.pursue(goals.LoginGoal(acc.name, acc.password, job.number, job.label))

    def _run_account(self, job):
        """Logs one character in and works through its daily activities."""
        self._login(job)
        daily = daily_goals.DailyState.load(job.label)
        order = daily_goals.shuffled_order()      # a different sequence for every character
        self.log("Order today: " + ", ".join(entry[2] for entry in order))
        first = True
        for key, goal_class, label, needs in order:
            if getattr(daily, key):
                self.log(f"{label} was already done today. Skipped.")
            elif needs and not getattr(daily, needs):
                self.log(f"{label} is skipped: {needs.replace('_', ' ')} is not done.", "WARN")
            else:
                if not first:
                    self._human_pause()
                first = False
                self.pursue(goal_class(daily))
        self._afk_grind_step(job, daily)

    def _afk_grind_step(self, job, daily):
        """The last activity: AFK Grind, only when a monster is set for this character and Monster
        Extermination is done. The goal itself checks that a boost is active."""
        monster = accounts.afk_monster(settings.load(), job.acc.name, job.number)
        if monster == "None":
            self.log(f"AFK Grind: no monster is set for {job.label}. Skipped.")
        elif not daily.monster:
            self.log("AFK Grind is skipped: Monster Extermination is not done.", "WARN")
        else:
            self._human_pause()
            self.pursue(daily_goals.AfkGoal(daily, monster))

    def _human_pause(self):
        """A short random pause between two activities, with a wandering pointer and now and then a
        camera fidget. It never decides anything and never fails the account."""
        hwnd = goals.game_window()
        if hwnd is None:
            return
        try:
            humanize.between_activities(self, hwnd, lambda: scene.world_visible(self, hwnd))
        except Stopped:
            raise
        except Exception as err:               # a detail of the pause must not stop the run
            self.log(f"Pause between activities skipped: {err}", "WARN")

    def _login_only_workflow(self):
        """LOGIN ONLY: signs one character in as far as the game world and stops. The game is left
        open for the player. No daily activity is done and no progress is saved."""
        name, number = self.login_only
        cfg = settings.load()
        acc = next((a for a in accounts.load_all() if a.name == name), None)
        if acc is None:
            raise StepFailed(f"The account {name} was not found.")
        job = Job(acc, number, accounts.char_label(name, number))
        self.log(f"LOGIN ONLY: {job.label}")
        self.account = job.label
        runerrors.clear()
        if goals.game_window() is not None:
            self._close_game("The game is already open. Closing it before the login...")
        count = winutil.minimize_all(skip_pid=os.getpid())
        self.log(f"Minimized {count} window(s).")
        launcher.open_and_arrange(self, self.launcher_path)
        try:
            self._login(job)
        except StepFailed as err:
            shot = self._snapshot_error(job.label)
            runerrors.add(job.label, err, shot)
            self.log(f"The login of {job.label} stopped because of a problem: {err}", "ERROR")
            if shot:
                self.log(f"Screenshot of the problem saved: Logs/{shot}")
            return
        self.log(f"{job.label}: Continue Adventure was clicked. The game stays open.", "OK")

    def _afk_workflow(self):
        """AFK Grind (SHIFT+G): the game is already open with the character in the game world. Runs
        the process of the character's monster, then closes the game."""
        import AfkGrind
        name, number, monster_name = self.afk
        module = AfkGrind.get(monster_name)
        label = accounts.char_label(name, number)
        if module is None:
            raise StepFailed(f"AFK Grind has no file for the monster {monster_name}.")
        hwnd = goals.game_window()
        if hwnd is None:
            raise StepFailed("AFK Grind needs the game open with the character in the game world.")
        self.account = label
        runerrors.clear()
        self.set_action(f"AFK Grind: {monster_name} ({label})")
        self.log(f"AFK Grind: {label} hunts {monster_name}.")
        try:
            from AfkGrind import process
            process.run(self, hwnd, module)
        except StepFailed as err:
            shot = self._snapshot_error(label)
            runerrors.add(label, err, shot)
            self.log(f"AFK Grind of {label} stopped because of a problem: {err}", "ERROR")
            if shot:
                self.log(f"Screenshot of the problem saved: Logs/{shot}")
            return
        self._close_game(f"AFK Grind is set for {label}. Closing the game...")
        self.log(f"AFK Grind done for {label}.", "OK")

    def _workflow(self):
        if self.afk:
            return self._afk_workflow()
        if self.login_only:
            return self._login_only_workflow()
        queue, pending = self._pending_accounts()
        if not pending:
            self.log("Every checked account has finished its daily activities today. Nothing to do.", "OK")
            return
        accounts_todo = len({job.acc.name for job in pending})
        self.log(f"Accounts to automate: {accounts_todo} of {len(queue)} checked.")
        if len(pending) != accounts_todo:
            self.log(f"Characters to run: {len(pending)} (some accounts run more than one character).")
        runerrors.clear()   # the ERRORS page of the remote shows only this run
        if goals.game_window() is not None:
            self._close_game("The game is already open. Closing it before starting...")
        count = winutil.minimize_all(skip_pid=os.getpid())
        self.log(f"Minimized {count} window(s).")
        launcher.open_and_arrange(self, self.launcher_path)
        skipped = []   # (account name, reason, screenshot file name) of the accounts that stopped because of a problem
        for number, job in enumerate(pending, 1):
            self.log(f"Account {number} of {len(pending)}: {job.label}")
            self.account = job.label
            try:
                self._run_account(job)
            except StepFailed as err:   # includes Halt; a STOP from the console is not caught here
                shot = self._snapshot_error(job.label)   # first, while the game still shows the problem
                skipped.append((job.label, str(err), shot))
                runerrors.add(job.label, err, shot)
                self.log(f"{job.label} is skipped because of a problem: {err}", "ERROR")
                if shot:
                    self.log(f"Screenshot of the problem saved: Logs/{shot}")
            # The game is closed after every account, the last one included, so nothing is left running.
            last = number == len(pending)
            self._close_game("All accounts are done. Closing the game..." if last
                             else "Closing the game for the next account...")
        self.account = ""
        if skipped:
            self.log(f"Finished. {len(skipped)} account(s) were skipped because of problems:", "WARN")
            for name, reason, shot in skipped:
                self.log(f"  {name}: {reason}" + (f" (screenshot: Logs/{shot})" if shot else ""), "WARN")
        else:
            self.log("All accounts finished the current automations.", "OK")

    def _close_game(self, message):
        """Closes the game. It is asked to close first, like the window's close button;
        if it ignores that, its process is ended."""
        hwnd = goals.game_window()
        if hwnd is None:
            return
        self.log(message)
        winutil.close_window(hwnd)
        if not self.wait_until(lambda: goals.game_window() is None, CLOSE_WAIT, 1.0):
            hwnd = goals.game_window()
            if hwnd is not None:
                self.log("The game did not close by itself. Ending its process...", "WARN")
                winutil.kill_process(hwnd)
            if not self.wait_until(lambda: goals.game_window() is None, 15, 1.0):
                raise StepFailed("The game did not close. Close it manually, then press START again.")
        self.sleep(2.0)