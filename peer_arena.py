"""Peer Arena: sweeps every remaining daily attempt."""
import ingame
from errors import StepFailed

EVENT_LIST_AREA = (0.048, 0.281, 0.652, 0.765)   # the list of daily events
POPUP_AREA = (0.388, 0.206, 0.588, 0.315)        # title of the Peer Arena info window
MAIN_AREA = (0.017, 0.033, 0.224, 0.134)         # title of the Peer Arena main window
ATTEMPT_AREA = (0.682, 0.112, 0.992, 0.223)      # "Challenges Left Today: 5/5"
REMAINING_AREA = (0.64, 0.62, 0.90, 0.70)        # "Attempts remaining: 4/5" on the result screen

GO = (0.499, 0.745)
SWEEP = (0.695, 0.737)
CONTINUE = (0.753, 0.726)
EXIT = (0.494, 0.724)
MAX_ROUNDS = 10
SWEEP_WAIT = 3.0     # seconds the sweep gets to run before the result screen is read
RESULT_POLL = 0.25   # seconds between looks at the result screen after a sweep
EVENT_SCANS = 3    # scans of the open Event list for Peer Arena before it counts as not available
LIST_SETTLE = 1.0  # seconds for the Event list to fill after the window opens


def _scan_event_list(bot, hwnd):
    """Scans the open Event list for the word 'arena', EVENT_SCANS times, half a second apart.
    Returns its rectangle, or None when it was not found in any scan."""
    bot.sleep(LIST_SETTLE)
    for scan in range(1, EVENT_SCANS + 1):
        rect = ingame.find_word(ingame.read_words(bot, hwnd, EVENT_LIST_AREA), "arena")
        if rect:
            bot.sleep(0.3)   # look once more, so a moving screen cannot cause a misplaced click
            rect = ingame.find_word(ingame.read_words(bot, hwnd, EVENT_LIST_AREA), "arena")
            if rect:
                return rect
        bot.log(f"Peer Arena: not found in the Event list (scan {scan} of {EVENT_SCANS}).")
        if scan < EVENT_SCANS:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    # Not finding it only means "this account does not have it" when the Event window really is open
    # and its list was read. A window left open over the game (the Mail window, for example) would
    # look the same, and the activity would be marked as done without having been tried.
    if not ingame.event_open(bot, hwnd):
        raise StepFailed("Peer Arena: the Event window is not open, so its list could not be read.")
    if not ingame.read_words(bot, hwnd, EVENT_LIST_AREA):
        raise StepFailed("Peer Arena: the Event list is empty or could not be read.")
    return None


def run(bot, hwnd, daily):
    ingame.require_assets()

    ingame.begin(bot, hwnd, "Peer Arena: opening the Event window.")
    ingame.open_event_window(bot, hwnd)

    ingame.begin(bot, hwnd, "Peer Arena: looking for it in the Event list.")
    word = _scan_event_list(bot, hwnd)
    if word is None:
        # This account does not have Peer Arena yet. It is counted as done for today only, so it is
        # looked for again after the next daily reset, in case it has appeared by then.
        # The Event window stays open for the next activity.
        daily.peer_arena = 1
        bot.log("Peer Arena is not in the Event list of this account. Marked as done for today.", "WARN")
        return
    ingame.click_word(bot, hwnd, word, "Peer Arena")

    ingame.begin(bot, hwnd, "Peer Arena: checking the info window.")
    ingame.wait_word(bot, hwnd, POPUP_AREA, "arena", "Peer Arena info window")
    ingame.press_go(bot, hwnd, GO, POPUP_AREA, "arena", "Go", then=(MAIN_AREA, "arena"))

    attempts = None   # known after the first read, and then from each result screen
    used_up = False   # True once the attempts are 0/total: only then is Peer Arena done
    for _ in range(MAX_ROUNDS):
        ingame.begin(bot, hwnd, "Peer Arena: checking the main window.")
        ingame.wait_word(bot, hwnd, MAIN_AREA, "arena", "Peer Arena main window")

        if attempts is None:
            attempts, total = ingame.wait_ratio(bot, hwnd, ATTEMPT_AREA, "Peer Arena attempts")
        bot.log(f"Peer Arena attempts left: {attempts}/{total}.")
        if attempts == 0:
            used_up = True
            break

        # Nothing can pop up between the last look and this click, so it follows straight away.
        ingame.click_fraction(bot, hwnd, SWEEP, "Sweep")
        bot.sleep(SWEEP_WAIT)

        # The result screen shows the attempts left. One must have been used.
        left, _ = ingame.wait_ratio(bot, hwnd, REMAINING_AREA, "Peer Arena attempts remaining",
                                    accept=lambda first, second, before=attempts: first < before,
                                    poll=RESULT_POLL)
        bot.log(f"Attempts remaining: {left}/{total}.")
        if left == 0:
            used_up = True
            ingame.begin(bot, hwnd, "Peer Arena: no attempts left, leaving.")
            ingame.click_fraction(bot, hwnd, EXIT, "Exit")
            break
        attempts = left
        ingame.click_fraction(bot, hwnd, CONTINUE, "Continue")

    # The info window (Go) shows again behind the arena window, so it is closed too. The next
    # activity starts in the Event window.
    ingame.back_to_event(bot, hwnd, popup=(POPUP_AREA, "arena"))
    if not used_up:
        raise StepFailed(f"Peer Arena: {attempts} attempt(s) are still left after {MAX_ROUNDS} rounds. "
                         "It is not marked as done.")
    daily.peer_arena = 1
    bot.log("Peer Arena done.", "OK")