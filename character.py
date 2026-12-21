"""Getting from the game's title screen into the game world.

Each call to advance() looks at the screen once, works out where the game is and performs
the single action that moves it forward. Nothing relies on the previous call having worked,
so the goal loop can simply call it again until the game world is ready.

Screens, in the order they are recognised:
  Recent News       "Recent News" window                     -> close it with its X button
  title screen      "Tap" below the logo                     -> tap the screen
  reward window     "Congrats" / "Tap blank area to close"   -> click it
  character select  "Continue Adventure" is visible          -> pick the first character, continue
  offline battle    "Info" window after Continue Adventure   -> Confirm
  game world        HP colour + SP colour + inventory icon, or the Game Menu -> close pop-ups, clear the menu
  death screen      "Revive" on its button                   -> Return to save point
  anything else     loading or unknown                       -> wait

Right after Continue Adventure the bot waits for the game world in a fixed routine (_await_world):
it waits 5 seconds and looks for the world markers; when they are not there it checks for the
offline notice, the death screen and the reward window, and presses Esc once when none of them
is showing. It then repeats this every second, up to WORLD_ROUNDS times. When the world still has
not been found, WorldNotFound is raised and the workflow restarts the game.
"""
import random
import re
import time
from pathlib import Path

import game
import ingame
import humanize
import inputs
import lootshot
import scene
import vision
import winutil
from errors import Halt, StepFailed

BASE = Path(__file__).parent
CLOSE_X_ICON = BASE / "assets" / "close_x.png"
CLOSE_X_REF_WIDTH = 1225        # game window width when the X picture was captured
CLOSE_X_THRESHOLD = 0.5
CLOSE_X_AREA = (0.0, 0.04, 1.0, 1.0)

CONGRATS_AREA = (0.2, 0.15, 0.8, 0.65)   # middle of the window, as fractions of its size
CONGRATS_TITLE_AREA = (0.43, 0.36, 0.58, 0.43)   # the "Congrats" ribbon of the reward window
LEVEL_AREA = (0.04, 0.24, 0.30, 0.40)    # where the first character's "Lv." sits, as fractions of the window
CONTINUE_POINT = (0.883, 0.828)          # Continue Adventure never moves, so it is clicked by position
# The 2nd, 3rd and 4th characters of the list: the area of the "Lv." text and the point that is clicked.
CHAR_SLOTS = {2: ((0.090, 0.393, 0.196, 0.437), (0.135, 0.409)),
              3: ((0.099, 0.509, 0.202, 0.547), (0.133, 0.515)),
              4: ((0.096, 0.620, 0.210, 0.663), (0.130, 0.625))}
MAX_SELECT_MISSES = 3           # passes in which the chosen character is not found before the run is stopped

NEWS_AREA = (0.444, 0.184, 0.613, 0.235)   # title of the "Recent News" window
NEWS_CLOSE = (0.890, 0.210)                # its close button
TAP_AREA = (0.406, 0.677, 0.587, 0.727)    # the "Tap the screen" text of the title screen
TAP_POINT = (0.501, 0.704)                 # where the screen is tapped
TAP_POLL = 0.5                             # seconds between looks for "Tap" after the news is closed
TAP_POLLS = 10                             # looks before the normal flow takes over

OFFLINE_TITLE_AREA = (0.475, 0.292, 0.527, 0.333)   # "Info" title of the Offline Battle notice
OFFLINE_CONFIRM = (0.624, 0.691)                    # its Confirm button
OFFLINE_LOOKS = 2               # quick looks for that notice right after Continue Adventure
OFFLINE_LOOK_GAP = 0.7          # seconds before each of those looks

CLAIM_AREA = (0.380, 0.847, 0.619, 0.892)   # "Tap to Claim Today's Reward" of the monthly Kafra pass screen
CLAIM_POINT = (0.500, 0.870)                # where that text is tapped (the centre of the area)
CLAIM_WAIT = 1.5                            # seconds the claim screen gets to change after the tap

LOOT_SETTLE = 0.8               # seconds the Congrats window gets to show all its rewards before the picture is taken
LOOT_SHOT_GAP = 3.0             # seconds in which the same Congrats window is not photographed again

FIRST_WORLD_WAIT = 5.0          # seconds after Continue Adventure before the world is looked for
WORLD_ROUNDS = 20               # further looks, one second apart, before the game is restarted
ROUND_WAIT = 1.0

REVIVE_POINT = (0.786, 0.90)    # "Return to save point" on the Death screen
REVIVE_WAIT = 2.0               # seconds to wait after it, before the game world is looked for again
MAX_REVIVES = 5

LEVEL_POLL = 0.3                # seconds between looks for the "Lv." text
LEVEL_POLLS = 20                # looks per attempt
SAME_SPOT = 3                   # pixels the "Lv." may differ between two looks and still count as still
CONTINUE_DELAY = 0.7            # seconds between selecting the character and pressing Continue
CONTINUE_RETRY_AFTER = 6        # seconds before Continue Adventure is pressed again
LOAD_TIMEOUT = 150              # seconds the world may take to load after Continue Adventure
WORLD_RECHECK = 0.5             # seconds to look again before acting in the game world
MAX_RESIZES = 4
MAX_MISFITS = 6                 # times in a row the window may need re-fitting before giving up
MAX_UNKNOWN = 60                # unrecognised looks (about a second apart) before the bot gives up
MAX_POPUPS = 12
MAX_MENU_ESC = 20
MAX_MENU_CLOSE = 3

MENU_OPEN_WAIT = 0.5     # seconds for the Game Menu to slide in after Esc
MENU_CLOSE_WAIT = 0.8    # seconds for it to slide out after Esc


class WorldNotFound(Halt):
    """The game world was not found after Continue Adventure. The workflow restarts the game once."""


class CharacterState:
    """What the stages have already done. The screen itself stays the source of truth."""

    def __init__(self, character=1):
        self.character = character    # which character of the account is played (1 to 4)
        self.select_misses = 0        # passes in which that character was not found in the list
        self.use_strip = False        # the quick bottom-strip read is used once the game has got past the title
        self.just_tapped = False      # the title screen was just tapped: go straight to the character list
        self.awaiting_world = False   # Continue Adventure was pressed: _await_world looks for the world
        self.fast_misses = 0
        self.resizes = 0
        self.misfits = 0
        self.character_selected = False   # the first character was clicked; retries only press Continue
        self.continue_clicked_at = None
        self.unknown_count = 0
        self.popups_closed = 0
        self.popups_scanned = False   # the pop-up X search already ran in this round
        self.world_stable = False     # the world markers were seen once and are being checked a second time
        self.menu_esc = 0
        self.menu_seen = False        # the Game Menu was opened by us and still has to be closed
        self.menu_close_tries = 0
        self.revives = 0
        self.loot_shot_at = -LOOT_SHOT_GAP   # when the last Congrats picture was taken
        self.ready = False


def _rect_of(word):
    return word.x, word.y, word.x + word.w, word.y + word.h


def _same_spot(a, b, tolerance=SAME_SPOT):
    """True when two rectangles (left, top, right, bottom) sit at the same place, give or take a few pixels."""
    return all(abs(p - q) <= tolerance for p, q in zip(a, b))


def _continue_button(words):
    """Rectangle of the "Continue Adventure" text, which OCR reads as two lines. Only used to
    recognise the character screen; the button itself is pressed by its fixed position."""
    hits = vision.find_phrases(words, "continue adventure")
    if hits:
        return hits[0]
    first, second = vision.find_phrases(words, "continue"), vision.find_phrases(words, "adventure")
    if first and second:
        a, b = first[0], second[0]
        return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
    return None


def _find_level(bot, hwnd, area=LEVEL_AREA):
    """Looks for the "Lv." text of a character, and only in the small area where it sits.
    Reading just that area is quick, and nothing else on the screen can be mistaken for it."""
    rect = winutil.get_rect(hwnd)
    words = vision.ocr_words(bot, vision.region(rect, *area), "both")
    found = [w for w in words if re.fullmatch(r"lv\w{0,3}", vision.norm(w.text))]
    return min(found, key=lambda w: w.y) if found else None


def _level_center(word):
    """The middle of the "Lv." letters themselves. OCR may read "Lv.94" as one word, and the
    middle of that whole word would land on the number."""
    text = word.text.strip()
    share = min(3, len(text)) / max(len(text), 1)
    return int(word.x + word.w * share / 2), int(word.y + word.h / 2)


def _press_escape(bot, hwnd):
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.press_escape(bot)
    bot.sleep(random.uniform(0.4, 0.6))


def _click_phrase(bot, hwnd, words, phrase):
    hits = vision.find_phrases(words, phrase)
    if not hits:
        return False
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_rect(bot, hwnd, hits[0])
    return True


def _find_popup_x(bot, rect):
    hits, _ = vision.find_image(bot, vision.region(rect, *CLOSE_X_AREA), CLOSE_X_ICON,
                                CLOSE_X_THRESHOLD, rect[2] / CLOSE_X_REF_WIDTH)
    return hits[0] if hits else None


def _reward_popup(words, rect):
    """The full-width "Congrats" reward window (shown after being offline, for example).
    Escape cannot close it, only a click can. Returns where to click, or None when it is not showing.
    The "Tap blank area to close" text is the backup marker when OCR misses the title."""
    x, y, w, h = rect
    left, top = x + w * CONGRATS_AREA[0], y + h * CONGRATS_AREA[1]
    right, bottom = x + w * CONGRATS_AREA[2], y + h * CONGRATS_AREA[3]
    for hit in vision.find_phrases(words, "congrats"):
        if left <= (hit[0] + hit[2]) / 2 <= right and top <= (hit[1] + hit[3]) / 2 <= bottom:
            return hit
    if scene.has(words, "tap blank area"):
        cx, cy = int(x + w * 0.5), int(y + h * 0.36)
        return cx - 40, cy - 15, cx + 40, cy + 15
    return None


def _shoot_loot(bot, hwnd, st):
    """Takes a picture of the Congrats window before it is closed. Only done in the first game world
    scene: after Continue Adventure was pressed and until the world is ready. Congrats windows that
    appear later in the run are not photographed (this file is not used after the login)."""
    if st.continue_clicked_at is None or st.ready:
        return
    if time.monotonic() - st.loot_shot_at < LOOT_SHOT_GAP:
        return   # the same window is still showing
    bot.sleep(LOOT_SETTLE)
    st.loot_shot_at = time.monotonic()
    lootshot.save(bot, hwnd)


def _close_reward_popup(bot, hwnd, rect, words, st):
    """Clicks the reward window away. Returns True when it was showing."""
    popup = _reward_popup(words, rect)
    if not popup:
        return False
    st.unknown_count = 0
    st.fast_misses = 0
    _shoot_loot(bot, hwnd, st)
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_rect(bot, hwnd, popup, jitter=0.15)
    bot.log("Reward window (Congrats) closed with a click.")
    bot.sleep(random.uniform(0.6, 0.9))
    return True


def _close_congrats_ribbon(bot, hwnd, st):
    """The reward window is also recognised by its big "Congrats" ribbon, which lies outside the
    bottom strip. Only the ribbon is read, so it is quick. Returns True when the window was closed."""
    words = vision.ocr_words(bot, vision.region(winutil.get_rect(hwnd), *CONGRATS_TITLE_AREA), "both")
    hits = [w for w in words if "congrat" in vision.norm(w.text)]
    if not hits:
        return False
    st.unknown_count = 0
    st.fast_misses = 0
    _shoot_loot(bot, hwnd, st)
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_rect(bot, hwnd, _rect_of(hits[0]), jitter=0.15)
    bot.log("Reward window (Congrats) closed with a click on its ribbon.")
    bot.sleep(random.uniform(0.6, 0.9))
    return True


# ----- Recent News and the title screen -----
def _read_area(bot, hwnd, area):
    """OCR of one small part of the game window. This is much quicker than reading the whole window."""
    return vision.ocr_words(bot, vision.region(winutil.get_rect(hwnd), *area), "both")


def _news_showing(words):
    return scene.has(words, "recent news") or any(vision.norm(w.text) in ("news", "recentnews") for w in words)


def _tap_showing(words):
    return any(vision.norm(w.text).startswith("tap") for w in words)


def _click_fraction(bot, hwnd, point):
    """Clicks a fixed point of the game window, exactly. Returns the screen position."""
    left, top, width, height = winutil.get_rect(hwnd)
    x, y = left + round(width * point[0]), top + round(height * point[1])
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, x, y)
    return x, y


def _tap_screen(bot, hwnd, st):
    x, y = _click_fraction(bot, hwnd, TAP_POINT)
    bot.log(f"Title screen: tapped the screen at x={x}, y={y}.")
    st.just_tapped = True
    bot.sleep(random.uniform(0.4, 0.6))


def _title_screens(bot, hwnd, st):
    """Closes the Recent News window and taps the title screen. Returns True when it did something."""
    if _news_showing(_read_area(bot, hwnd, NEWS_AREA)):
        x, y = _click_fraction(bot, hwnd, NEWS_CLOSE)
        bot.log(f"Recent News closed with its X button at x={x}, y={y}.")
        st.unknown_count = 0
        for _ in range(TAP_POLLS):
            bot.sleep(TAP_POLL)
            if _tap_showing(_read_area(bot, hwnd, TAP_AREA)):
                _tap_screen(bot, hwnd, st)
                break
        return True
    if _tap_showing(_read_area(bot, hwnd, TAP_AREA)):
        st.unknown_count = 0
        _tap_screen(bot, hwnd, st)
        return True
    return False


# ----- character select -----
def _select_first_character(bot, hwnd, st):
    """Selects the character the run is for: the first one by its "Lv." text, the others by their
    fixed place in the list. Finds the "Lv." and clicks once it has held still.
    It looks every few tenths of a second. The text must be found at the same place twice in a
    row, so a moving or animated screen never causes a click on the wrong spot. If it cannot be
    seen after two looks, the game window is probably not fitted (the game can switch itself to
    full screen while loading), so the window is fitted again and the search carries on."""
    winutil.activate(hwnd)
    slot = CHAR_SLOTS.get(st.character)          # None for the first character
    area = slot[0] if slot else LEVEL_AREA
    previous, missing, refitted = None, 0, False
    for _ in range(LEVEL_POLLS):
        word = _find_level(bot, hwnd, area)
        if word is None:
            previous = None
            missing += 1
            if missing == 2 and not refitted:
                refitted = True
                st.resizes += 1
                if st.resizes > MAX_RESIZES:
                    raise StepFailed("The character list is still not visible after fitting the window.")
                bot.log(f"Continue Adventure is visible but Lv. is not. Fitting the game window again "
                        f"({st.resizes}/{MAX_RESIZES})...", "WARN")
                game.arrange(bot)
        else:
            if previous is not None and _same_spot(_rect_of(word), _rect_of(previous)):
                if slot:
                    x, y = _click_fraction(bot, hwnd, slot[1])
                    bot.log(f"Character {st.character} selected: clicked at x={x}, y={y}.")
                else:
                    x, y = _level_center(word)
                    inputs.click_point(bot, hwnd, x, y)
                    bot.log(f"First character selected: Lv. at x={x}, y={y}.")
                st.character_selected = True
                st.resizes = 0
                return True
            previous = word
        bot.sleep(LEVEL_POLL)
    return False


def _offline_popup_showing(bot, hwnd):
    """True when the "Info" window of the Offline Battle notice is showing ("... Logging in with any
    character will stop it. Do you want to continue?")."""
    words = _read_area(bot, hwnd, OFFLINE_TITLE_AREA)
    return any(re.fullmatch(r"[il1]nfo\w?", vision.norm(w.text)) for w in words)


def _confirm_offline(bot, hwnd, st):
    x, y = _click_fraction(bot, hwnd, OFFLINE_CONFIRM)
    st.continue_clicked_at = time.monotonic()
    bot.log(f"Offline Battle notice: Confirm clicked at x={x}, y={y}.")


def _offline_check(bot, hwnd, st):
    """A quick look right after Continue Adventure, because the game may ask first whether the
    offline battle may be stopped. Confirms it when it does. Returns True when it did."""
    for _ in range(OFFLINE_LOOKS):
        bot.sleep(OFFLINE_LOOK_GAP)
        if _offline_popup_showing(bot, hwnd):
            _confirm_offline(bot, hwnd, st)
            return True
    return False


def _character_select(bot, hwnd, st):
    if st.continue_clicked_at is not None and time.monotonic() - st.continue_clicked_at < CONTINUE_RETRY_AFTER:
        bot.sleep(1.0)  # the button was just pressed, give the game time to react
        return

    if not st.character_selected:
        if not _select_first_character(bot, hwnd, st):
            st.select_misses += 1
            if st.character > 1 and st.select_misses >= MAX_SELECT_MISSES:
                raise StepFailed(f"Character {st.character} was not found in the character list "
                                 f"(the account may have fewer characters).")
            return  # not found this time, the next pass starts again
        bot.sleep(CONTINUE_DELAY)

    # Continue Adventure always sits at the same place, so it is clicked by position.
    left, top, width, height = winutil.get_rect(hwnd)
    x, y = left + round(width * CONTINUE_POINT[0]), top + round(height * CONTINUE_POINT[1])
    winutil.activate(hwnd)
    inputs.click_point(bot, hwnd, x, y, hover_ms=150)
    st.continue_clicked_at = time.monotonic()
    st.awaiting_world = True
    if getattr(bot, "login_only", None):
        bot.log(f"Continue Adventure clicked at x={x}, y={y}.")
        return                    # LOGIN ONLY ends here: no world check, no pop-ups, no Esc
    bot.log(f"Continue Adventure clicked at x={x}, y={y}. Waiting for the game world...")
    _offline_check(bot, hwnd, st)


# ----- waiting for the game world after Continue Adventure -----
def _claim_showing(bot, hwnd):
    """True when the daily reward screen of the monthly Kafra pass asks to be tapped."""
    joined = "".join(vision.norm(w.text) for w in _read_area(bot, hwnd, CLAIM_AREA))
    return "claim" in joined or "taptoc" in joined


def _claim_daily_reward(bot, hwnd, st):
    """Accounts with the VIP monthly Kafra pass get a "Tap to Claim Today's Reward" screen after
    Continue Adventure. It is tapped once at its fixed point. Returns True when it was showing."""
    if not _claim_showing(bot, hwnd):
        return False
    x, y = _click_fraction(bot, hwnd, CLAIM_POINT)
    bot.log(f"Tap to Claim Today's Reward: tapped at x={x}, y={y}.")
    st.unknown_count = 0
    bot.sleep(CLAIM_WAIT)
    return True


def _handle_login_screens(bot, hwnd, st):
    """What can be in the way while the world is expected. Returns True when one of them was
    dealt with, which means Esc must not be pressed this round."""
    if _offline_popup_showing(bot, hwnd):           # missed by the quick look after Continue Adventure
        _confirm_offline(bot, hwnd, st)
        bot.sleep(FIRST_WORLD_WAIT)
        return True
    if _revive(bot, hwnd, st):                      # the character is dead
        return True
    if _close_congrats_ribbon(bot, hwnd, st):       # the Congrats window, found by its ribbon
        return True
    rect, words = scene.read_strip(bot, hwnd)
    if _close_reward_popup(bot, hwnd, rect, words, st):   # the Congrats window
        return True
    if _continue_button(words):                     # still on the character screen
        _character_select(bot, hwnd, st)
        return True
    if _claim_daily_reward(bot, hwnd, st):          # last check: the monthly pass reward screen
        return True
    return False


def _await_world(bot, hwnd, st):
    """Waits FIRST_WORLD_WAIT seconds after Continue Adventure and looks for the world markers. When
    they are not there, the offline notice, the death screen and the reward window are checked, and
    Esc is pressed once when none of them is showing (it closes whatever may be covering the world).
    The same is repeated every second, WORLD_ROUNDS times. Raises WorldNotFound after that."""
    clicked_at = st.continue_clicked_at if st.continue_clicked_at is not None else time.monotonic()
    for number in range(WORLD_ROUNDS + 1):
        if number == 0:
            bot.sleep(max(FIRST_WORLD_WAIT - (time.monotonic() - clicked_at), 0.0))
        else:
            bot.sleep(ROUND_WAIT)
        if scene.world_visible(bot, hwnd):
            st.awaiting_world = False
            st.use_strip = True
            st.unknown_count = 0
            bot.log("The game world was detected.")
            return
        if number == WORLD_ROUNDS:
            break
        if not _handle_login_screens(bot, hwnd, st):
            bot.log(f"The game world is not detected yet. Esc pressed ({number + 1}/{WORLD_ROUNDS}).")
            _press_escape(bot, hwnd)
    raise WorldNotFound(f"The game world was not detected after Continue Adventure "
                        f"(waited {FIRST_WORLD_WAIT:g} seconds and looked {WORLD_ROUNDS} more times).")


# ----- game world -----
def _game_world(bot, hwnd, state, st):
    """Closes the welcome pop-ups, then makes sure the Game Menu is not left open.
    `state` is "menu" or "world", as read by scene.screen_state."""
    if state == "menu":
        if st.menu_close_tries >= MAX_MENU_CLOSE:
            raise StepFailed("The Game Menu would not close.")
        st.menu_close_tries += 1
        st.menu_seen = True
        _press_escape(bot, hwnd)
        bot.sleep(MENU_CLOSE_WAIT)    # the menu slides out before the next look
        return

    rect = winutil.get_rect(hwnd)
    popup = None
    if not st.popups_scanned and st.popups_closed < MAX_POPUPS:
        st.popups_scanned = True      # the search costs an OCR pass, so it runs once per round
        popup = _find_popup_x(bot, rect)
    if popup:
        winutil.activate(hwnd)
        bot.sleep(random.uniform(0.1, 0.2))
        inputs.click_rect(bot, hwnd, popup)
        st.popups_closed += 1
        bot.log(f"Pop-up closed with its X button (#{st.popups_closed}).")
        bot.sleep(random.uniform(0.5, 0.8))
        st.menu_seen = False
        st.world_stable = False
        st.popups_scanned = False     # another pop-up may follow, so search again
        return

    if not st.world_stable:
        # The world markers are showing and no X button is in sight. Look once more half a second
        # later before acting, in case a pop-up is still sliding in.
        st.world_stable = True
        bot.sleep(WORLD_RECHECK)
        # The reward window (Congrats) can sit over the world, and only a click closes it.
        strip_rect, strip_words = scene.read_strip(bot, hwnd)
        if _close_reward_popup(bot, hwnd, strip_rect, strip_words, st):
            st.popups_scanned = False
        elif ingame.close_notice_popup(bot, hwnd):     # the notice pop-up at the bottom centre
            st.popups_scanned = False
        return

    if st.menu_seen:
        # The menu was opened and closed again and nothing else is on screen: the world is clear.
        st.ready = True
        bot.log("The game world is ready.", "OK")
        # First detection after login: walk, turn the camera and zoom for 15 to 30 seconds, as a
        # player who has just arrived would. The Game Menu is closed and the world is clear here.
        winutil.activate(hwnd)
        if getattr(bot, "login_only", None):
            return                            # LOGIN ONLY hands the game over right away
        humanize.wander(bot, hwnd, died=lambda: ingame.revive_if_dead(bot, hwnd))
        ingame.revive_if_dead(bot, hwnd)      # it may have died in the last moments of the routine
        return

    # Escape closes whatever is on top. When nothing is left to close it opens the Game Menu,
    # which is the sign that the world is clear.
    st.menu_esc += 1
    if st.menu_esc > MAX_MENU_ESC:
        raise StepFailed("The Game Menu never opened. Something is blocking the game world.")
    _press_escape(bot, hwnd)
    bot.sleep(MENU_OPEN_WAIT)         # the menu slides in, it is checked on the next look


def _revive(bot, hwnd, st):
    """The character may be dead after logging in, and the Death screen hides the game world.
    Clicks Return to save point. Returns True when it did, so the world is looked for again."""
    if not scene.character_dead(bot, hwnd):
        return False
    st.revives += 1
    if st.revives > MAX_REVIVES:
        raise StepFailed("The character is dead and Return to save point did not work.")
    st.unknown_count = st.fast_misses = 0
    x, y = _click_fraction(bot, hwnd, REVIVE_POINT)
    bot.log(f"The character is dead. Return to save point clicked at x={x}, y={y}.", "WARN")
    bot.sleep(REVIVE_WAIT)
    return True


def _misfitted(bot, hwnd):
    """True when the game window is not inside the area reserved for it, for example after the
    game switched itself to full screen and now covers the console."""
    left, top, width, height = winutil.get_rect(hwnd)
    ax, ay, aw, ah = bot.area
    return (winutil.is_maximized(hwnd) or left < ax - 8 or top < ay - 8
            or left + width > ax + aw + 8 or top + height > ay + ah + 8)


def _refit_if_needed(bot, hwnd, st):
    """Fits the window again before anything is read or clicked. Returns True when it did."""
    if not _misfitted(bot, hwnd):
        st.misfits = 0
        return False
    st.misfits += 1
    if st.misfits > MAX_MISFITS:
        raise StepFailed("The game window cannot be fitted next to the console.")
    bot.log("The game window is out of place (full screen?). Fitting it again...", "WARN")
    game.arrange(bot)
    bot.sleep(0.5)
    return True


def _cancel_dialog(bot, hwnd, words):
    """Esc on the character screen opens "Return to login screen?" (the title screen has a similar
    exit dialog). Cancel keeps the game where it is. Returns True when a dialog was cancelled."""
    asking = scene.has(words, "return to login") or (scene.has(words, "cancel") and scene.has(words, "confirm"))
    if asking and _click_phrase(bot, hwnd, words, "cancel"):
        bot.log("A confirmation dialog was open. Cancel clicked.", "WARN")
        bot.sleep(random.uniform(0.5, 0.8))
        return True
    return False


def advance(bot, hwnd, st):
    """Looks at the screen once and performs the next step towards the game world."""
    if winutil.is_minimized(hwnd):
        winutil.restore(hwnd)
        bot.sleep(0.5)

    # The game can switch itself to full screen while loading. Fit it again before reading anything.
    if _refit_if_needed(bot, hwnd, st):
        return

    # An advertisement window can open over the game at any time. It is closed before anything is read.
    for text in winutil.close_popup_windows(hwnd):
        bot.log(f"Extra game window closed ({text}).", "WARN")
        bot.sleep(0.5)

    # Continue Adventure was pressed: wait for the game world in the fixed routine.
    if st.awaiting_world:
        _await_world(bot, hwnd, st)
        return

    # Right after the title screen was tapped, only the small "Lv." area is watched. No other
    # screen is read, so the first character is picked as soon as the list appears.
    if st.just_tapped and not st.use_strip:
        st.just_tapped = False
        if _select_first_character(bot, hwnd, st):
            st.use_strip = True
            st.unknown_count = 0
            bot.sleep(CONTINUE_DELAY)
            return _character_select(bot, hwnd, st)
        return   # not visible yet: the normal flow looks at the whole screen next

    # Recent News and the title screen come first, before the character screen has been reached.
    if not st.use_strip and _title_screens(bot, hwnd, st):
        return

    # Quick looks, used once the game has got past the title screen.
    if st.use_strip:
        state = scene.screen_state(bot, hwnd, assume_menu=st.menu_esc > 0)
        if state:
            st.unknown_count = 0
            return _game_world(bot, hwnd, state, st)
        if _revive(bot, hwnd, st):
            return
        if _close_congrats_ribbon(bot, hwnd, st):
            return
        rect, words = scene.read_strip(bot, hwnd)
        if _close_reward_popup(bot, hwnd, rect, words, st):
            return
        if _cancel_dialog(bot, hwnd, words):
            return
        if _continue_button(words):
            st.unknown_count = 0
            return _character_select(bot, hwnd, st)

    # Full read of the whole window.
    rect, words = scene.read(bot, hwnd)

    if _close_reward_popup(bot, hwnd, rect, words, st):
        return

    if _cancel_dialog(bot, hwnd, words):
        return

    if _continue_button(words):
        st.use_strip = True
        st.unknown_count = 0
        return _character_select(bot, hwnd, st)

    if scene.has(words, "tap the screen"):
        st.unknown_count = 0
        _click_phrase(bot, hwnd, words, "tap the screen")
        bot.log("Title screen: tapped the screen.")
        st.just_tapped = True
        bot.sleep(random.uniform(0.4, 0.6))
        return

    state = scene.screen_state(bot, hwnd, assume_menu=st.menu_esc > 0)
    if state:
        st.use_strip = True
        st.unknown_count = 0
        return _game_world(bot, hwnd, state, st)

    # The game world is not showing: the character may be dead.
    if _revive(bot, hwnd, st):
        return

    # Loading or unknown screen.
    loading = (st.continue_clicked_at is not None and
               time.monotonic() - st.continue_clicked_at < LOAD_TIMEOUT)
    if loading:
        bot.sleep(1.0)
        return
    st.unknown_count += 1
    if st.unknown_count > MAX_UNKNOWN:
        raise StepFailed("The game screen could not be recognised.")
    seen = " ".join(w.text for w in words)[:90]
    # Screens change and animate, so an unknown one is simply waited out. No key is pressed.
    bot.log(f"Screen not recognised yet ({st.unknown_count}). Waiting. Text read: {seen}", "WARN")
    bot.sleep(1.0)