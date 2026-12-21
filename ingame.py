"""Building blocks shared by the in-game daily activities.

Positions and areas are fractions of the game window, so they keep working at any window size.
Every step starts by closing item pop-ups, because loot windows can appear at any moment and
would cover whatever the step is about to read or click.
"""
import random
import re
from pathlib import Path

import humanize
import inputs
import vision
import scene
import winutil
from errors import Halt

BASE = Path(__file__).parent
LOOT_ICON = BASE / "assets" / "loot_close.png"
LOOT_AREA = (0.359, 0.596, 0.880, 0.828)   # where the item pop-up appears
LOOT_PAD = 0.04                            # extra margin: the red X sits on the pop-up's top corner
LOOT_REF_WIDTH = 1440                      # game window width when the X picture was captured
LOOT_THRESHOLD = 0.6
LOOT_MAX = 8                               # pop-ups closed in a row before giving up

EVENT_ICON = (0.790, 0.079)                # the Event icon in the top bar of the game world

POLL = 0.5                                 # seconds between looks for a word
TRIES = 10                                 # looks before the bot stops and reports
MAX_ESC = 8                                # Esc presses allowed while returning to the game world

GO_TRIES = 5                               # Go clicks before the bot stops
GO_HOLD_MS = 100                           # how long the mouse button is held down on Go
GO_LOOKS = 3                               # looks after each click for the window to change
GO_POLL = 0.5                              # seconds between those looks
GO_SETTLE = 0.5                            # seconds after a Go click before anything is looked at (the window fades out)

_RATIO = re.compile(r"(\d+)\s*/\s*(\d+)")
# OCR sometimes reads digits as look-alike letters, for example 0/1 as O/l.
_LOOKALIKE = str.maketrans({"O": "0", "o": "0", "D": "0", "I": "1", "l": "1", "|": "1", "S": "5", "B": "8"})
_RATIO_LOOSE = re.compile(r"([0-9OoDIl|SB]{1,3})\s*[/\\]\s*([0-9OoDIl|SB]{1,3})")


def require_assets(*extra):
    """Stops the bot with a clear message when a needed picture is missing from the assets folder."""
    for path in (LOOT_ICON, *extra):
        if not path.exists():
            raise Halt(f"Stopped: {path.name} not found in the 'assets' folder: {path}")


# ----- positions -----
def screen_point(hwnd, fx, fy):
    """Screen pixel of a point given as fractions of the game window."""
    left, top, width, height = winutil.get_rect(hwnd)
    return left + round(width * fx), top + round(height * fy)


def read_words(bot, hwnd, area, mode="both"):
    """OCR of a part of the game window. `area` is (left, top, right, bottom) as fractions."""
    return vision.ocr_words(bot, vision.region(winutil.get_rect(hwnd), *area), mode)


def find_word(words, target):
    """Rectangle (left, top, right, bottom) of the target word among OCR words, or None.
    A longer word that contains the target also counts, since OCR often glues neighbouring marks on."""
    hits = vision.find_phrases(words, target)
    if hits:
        return hits[0]
    key = vision.norm(target)
    if len(key) >= 4:
        for w in words:
            text = vision.norm(w.text)
            if key in text and len(text) <= len(key) + 2:
                return w.x, w.y, w.x + w.w, w.y + w.h
    return None


# ----- item pop-ups -----
def clear_loot(bot, hwnd):
    """Closes item pop-ups by clicking the red X exactly at its centre. Looks again after each
    one, because another pop-up may follow. Returns how many were closed."""
    closed = 0
    for _ in range(LOOT_MAX):
        rect = winutil.get_rect(hwnd)
        fl, ft, fr, fb = LOOT_AREA
        area = (max(fl - LOOT_PAD, 0.0), max(ft - LOOT_PAD, 0.0), min(fr + LOOT_PAD, 1.0), min(fb + LOOT_PAD, 1.0))
        hits, _ = vision.find_image(bot, vision.region(rect, *area), LOOT_ICON,
                                    LOOT_THRESHOLD, rect[2] / LOOT_REF_WIDTH)
        if not hits:
            return closed
        left, top, right, bottom = hits[0]
        winutil.activate(hwnd)
        # The X of an item pop-up is very small, so this click has no random offset.
        inputs.click_point(bot, hwnd, (left + right) // 2, (top + bottom) // 2, radius=0)
        closed += 1
        bot.log(f"Item pop-up closed (#{closed}).")
        bot.sleep(0.5)
    return closed


NOTICE_ICON = BASE / "assets" / "close_x.png"   # the round X of a pop-up (the same picture the login uses)
NOTICE_REF_WIDTH = 1225                       # game window width when that picture was captured
NOTICE_THRESHOLD = 0.65
NOTICE_AREA = (0.30, 0.62, 0.72, 0.92)        # bottom centre: where the "War of Kings" notice and its like appear


def close_notice_popup(bot, hwnd):
    """A small notice (for example "War of Kings Registration") slides in at the bottom centre at the
    start and at random times later. It does not block the game, but it stays until it is closed.
    Looks for the round X picture in that area and clicks its exact centre. Returns True when closed."""
    if not NOTICE_ICON.exists():
        return False
    rect = winutil.get_rect(hwnd)
    hits, _ = vision.find_image(bot, vision.region(rect, *NOTICE_AREA), NOTICE_ICON,
                                NOTICE_THRESHOLD, rect[2] / NOTICE_REF_WIDTH)
    if not hits:
        return False
    left, top, right, bottom = hits[0]
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, (left + right) // 2, (top + bottom) // 2, radius=2)   # a small X
    bot.log("Notice pop-up closed with its X.")
    bot.sleep(0.5)
    return True


def close_ads(bot, hwnd):
    """Closes advertisement windows the game may open over itself."""
    for text in winutil.close_popup_windows(hwnd):
        bot.log(f"Extra game window closed ({text}).", "WARN")
        bot.sleep(0.5)


def begin(bot, hwnd, text):
    """Start of a step: closes extra windows and item pop-ups first, then logs what the step does."""
    close_ads(bot, hwnd)
    revive_if_dead(bot, hwnd)     # the Death screen hides every icon, so the step would not find anything
    clear_loot(bot, hwnd)
    close_notice_popup(bot, hwnd)
    # Now and then the camera is turned a little, like a player would. Only in the plain game world.
    humanize.maybe_fidget(bot, hwnd, lambda: scene.world_visible(bot, hwnd))
    bot.log(text)


# ----- clicking -----
def click_fraction(bot, hwnd, point, what, hold_ms=None, radius=None):
    """Clicks a fixed point of the game window. The click lands within inputs.CLICK_RADIUS pixels of
    it (or within `radius` when that is given), and the pointer glides there."""
    x, y = screen_point(hwnd, *point)
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, x, y, hold_ms=hold_ms, radius=radius)
    bot.log(f"{what}: clicked at x={x}, y={y}.")


def click_word(bot, hwnd, rect, what):
    """Clicks a word found on screen, near its centre. The random offset is kept inside the word,
    so a small word is still hit."""
    x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    reach = min(inputs.CLICK_RADIUS, max(0, min(rect[2] - rect[0], rect[3] - rect[1]) // 2 - 2))
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, x, y, radius=reach)
    bot.log(f"{what}: clicked at x={x}, y={y}.")


STRAY_X_AREA = (0.597, 0.186, 0.900, 0.503)   # where the X of a random pop-up sits
_X_MARKS = {"x", "\u00d7", "\u2715", "\u2716", "\u2573"}   # X, x-sign and the cross symbols OCR may return


def close_stray_popup(bot, hwnd):
    """A random pop-up can cover the game and stop an activity. Looks for the text "X" of its close
    button and clicks it. Returns True when an X was found and clicked."""
    for mode in ("both", "white"):
        words = read_words(bot, hwnd, STRAY_X_AREA, mode)
        marks = [w for w in words if w.text.strip().lower() in _X_MARKS]
        if marks:
            mark = max(marks, key=lambda w: w.x)   # the X sits at the right end of the pop-up's title bar
            click_word(bot, hwnd, (mark.x, mark.y, mark.x + mark.w, mark.y + mark.h), "Pop-up X")
            bot.sleep(0.8)
            return True
    return False


EVENT_TITLE_AREA = (0.04, 0.04, 0.20, 0.11)   # title "Event" of the Event window
POPUP_X_POINT = (0.6875, 0.300)               # X of the full-screen story pop-ups (Express Delivery...)
BACK_TO_EVENT_STEPS = 6                       # most actions while returning to the Event window
INFO_GO_AREA = (0.400, 0.710, 0.600, 0.780)   # the Go button of an activity's info window
EVENT_LIST_SETTLE = 2.0                       # seconds the Event list gets after the icon was clicked: finished activities move down when it loads
STABLE_PX = 8                                 # pixels an Event list entry may move between two looks and still count as standing still
RECOVER_AT = (3, 6, 9)                        # looks (of TRIES) after which a missing Event window is dealt with


def _reopen_event_window(bot, hwnd):
    """Called when the Event list has not shown. Clears whatever covers the game, then clicks the
    Event icon again. Returns True when it clicked, False when the Event window is already open."""
    if find_word(read_words(bot, hwnd, EVENT_TITLE_AREA), "event"):
        return False   # the window is open and its list is only being read slowly
    if not close_stray_popup(bot, hwnd) and not scene.world_visible(bot, hwnd):
        # The X of these pop-ups is not read by OCR, so it is clicked at its fixed position.
        click_fraction(bot, hwnd, POPUP_X_POINT, "Pop-up X (fixed position)")
        bot.sleep(0.8)
    bot.log("The Event window is not open. Clicking the Event icon again.", "WARN")
    click_fraction(bot, hwnd, EVENT_ICON, "Event icon")
    return True


def event_open(bot, hwnd):
    """True when the Event window is open: its title "Event" is read at the top left."""
    return find_word(read_words(bot, hwnd, EVENT_TITLE_AREA), "event") is not None


def open_event_window(bot, hwnd):
    """Makes sure the Event window is open. The activities that start in the Event window leave it
    open for the next one, so the Event icon is only clicked when the window is not showing (the
    first activity of an account starts in the game world). Clicking the icon while the window is
    open would close it. Returns True when the icon was clicked."""
    if event_open(bot, hwnd):
        bot.log("The Event window is already open.")
        return False
    click_fraction(bot, hwnd, EVENT_ICON, "Event icon")
    return True


def back_to_event(bot, hwnd, popup=None):
    """Ends an activity on the Event window instead of the game world, so the next one can carry on
    without opening it again. `popup` is (area, word) of the activity's info window, which is
    closed with one Esc when it is showing. Every press is decided from the screen: the Event window
    is the goal, the game world gets the Event icon, and anything else is closed with Esc. Esc is
    never pressed in the plain game world, so it cannot open the Game Menu."""
    bot.sleep(1.0)
    for _ in range(BACK_TO_EVENT_STEPS):
        if popup and find_word(read_words(bot, hwnd, popup[0]), popup[1]):
            press_esc(bot, hwnd)
            bot.sleep(0.6)
            continue
        if event_open(bot, hwnd):
            return True
        if scene.world_visible(bot, hwnd):
            click_fraction(bot, hwnd, EVENT_ICON, "Event icon")
            bot.sleep(1.0)
            continue
        if close_stray_popup(bot, hwnd):
            continue
        press_esc(bot, hwnd)
        bot.sleep(0.6)
    bot.log("The Event window is not showing after closing the activity window.", "WARN")
    return False


def info_popup_open(bot, hwnd):
    """True when an activity's info window (the one with a Go button) is open. Its Go button sits
    where the Event window has nothing, so the word "Go" there means a pop-up covers the list."""
    return find_word(read_words(bot, hwnd, INFO_GO_AREA), "go") is not None


def _moved(first, second):
    """True when two rectangles (left, top, right, bottom) are not at the same place."""
    return any(abs(a - b) > STABLE_PX for a, b in zip(first, second))


def open_event_item(bot, hwnd, area, target, text, confirm=0.3):
    """Opens the Event window (the icon is only clicked when it is not open already) and waits for
    `target` in the Event list, looking every half second. A pop-up can cover the game and swallow
    the icon click, so at a few looks the Event window is checked and the icon clicked again when
    it is not open. Stops the bot after TRIES looks."""
    just_opened = open_event_window(bot, hwnd)
    begin(bot, hwnd, text)
    if just_opened:
        # The list is re-sorted a moment after the window opens (finished activities move to the
        # bottom). A click made before that lands on whatever moved into the place.
        bot.sleep(EVENT_LIST_SETTLE)
    for attempt in range(1, TRIES + 1):
        rect = find_word(read_words(bot, hwnd, area), target)
        if rect and confirm:
            # Look again: the entry must be standing still, or the list is still moving.
            bot.sleep(max(confirm, 0.5))
            again = find_word(read_words(bot, hwnd, area), target)
            rect = again if again is not None and not _moved(rect, again) else None
        if rect:
            return rect
        if attempt < TRIES:
            clear_loot(bot, hwnd)
            if attempt >= 2 and info_popup_open(bot, hwnd):
                # An info window of another activity is open over the list (a click went astray).
                bot.log("An info window is covering the Event list. Closing it.", "WARN")
                press_esc(bot, hwnd)
                bot.sleep(0.8)
            elif attempt >= 2 and scene.world_visible(bot, hwnd):
                # The game world is still on screen, so the Event window is not open: the icon click
                # was lost (for example after an ad window was closed). The icon is clicked again.
                bot.log("The game world is still showing, so the Event window did not open. "
                        "Clicking the Event icon again.", "WARN")
                click_fraction(bot, hwnd, EVENT_ICON, "Event icon")
                bot.sleep(1.0)
            elif not (attempt in RECOVER_AT and _reopen_event_window(bot, hwnd)):
                bot.sleep(POLL)
    raise Halt(f"Stopped: the word '{target}' was not detected (Event list) after {TRIES} tries.")


def press_go(bot, hwnd, point, area, word, what="Go", then=None, stuck=None, stuck_after=4):
    """Clicks Go, then watches whether it worked. The click worked when the window's title word is
    gone, or when the window that Go opens is showing (`then` = (area, word)). The old window can stay
    on screen for a moment while the next one loads, so it is looked at a few times before Go is
    clicked again.

    `stuck` is an optional rescue that is called once, after `stuck_after` clicks without any effect.
    When it returns True the job is done another way and press_go returns True; when it returns
    False the bot stops, because the window it was working with has been closed by the rescue."""
    for attempt in range(1, GO_TRIES + 1):
        click_fraction(bot, hwnd, point, what, hold_ms=GO_HOLD_MS)
        # The window takes a moment to fade out. The fast text reading would still catch it and
        # take the click for a failed one, so nothing is looked at for GO_SETTLE seconds.
        bot.sleep(GO_SETTLE)
        for _ in range(GO_LOOKS):
            bot.sleep(GO_POLL)
            if then and find_word(read_words(bot, hwnd, then[0]), then[1]) is not None:
                bot.sleep(GO_SETTLE)
                return False
            if find_word(read_words(bot, hwnd, area), word) is None:
                bot.sleep(GO_SETTLE)   # the next step starts after the window is fully gone
                return False
        if stuck and attempt == stuck_after:
            bot.log(f"{what}: {attempt} clicks had no effect. Trying another way.", "WARN")
            if stuck():
                return True
            raise Halt(f"Stopped: the window ('{word}') stayed open after {attempt} clicks on {what}.")
        if attempt < GO_TRIES:
            bot.log(f"{what}: the window is still open, so the click did not register. "
                    f"Clicking again ({attempt}/{GO_TRIES - 1}).", "WARN")
    raise Halt(f"Stopped: the window ('{word}') stayed open after {GO_TRIES} clicks on {what}.")


def press_esc(bot, hwnd):
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.press_escape(bot)


# ----- waiting for something on screen -----
def press_key(bot, hwnd, vk):
    """Taps a key once, like a quick key press."""
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.press_key(bot, vk)


def move_forward(bot, hwnd):
    """One tap of W: the character takes a step forward."""
    press_key(bot, hwnd, inputs.VK_W)


def look_image(bot, hwnd, area, icon, threshold=0.7, ref_width=LOOT_REF_WIDTH):
    """One look for a picture in an area. Returns its rectangle, or None."""
    rect = winutil.get_rect(hwnd)
    hits, _ = vision.find_image(bot, vision.region(rect, *area), icon, threshold, rect[2] / ref_width)
    return hits[0] if hits else None


def wait_word(bot, hwnd, area, target, what, confirm=None):
    """Looks for a word every half second, up to 10 times, and returns its rectangle.
    With `confirm`, a found word is looked for once more after that many seconds, and the
    position of the second sighting is returned, so a moving screen cannot cause a misplaced click.
    Stops the bot when the word never shows up."""
    for attempt in range(1, TRIES + 1):
        rect = find_word(read_words(bot, hwnd, area), target)
        if rect and confirm:
            bot.sleep(confirm)
            rect = find_word(read_words(bot, hwnd, area), target)
        if rect:
            return rect
        if attempt < TRIES:
            clear_loot(bot, hwnd)   # a pop-up may be covering the word
            bot.sleep(POLL)
    raise Halt(f"Stopped: the word '{target}' was not detected ({what}) after {TRIES} tries.")


def wait_image(bot, hwnd, area, icon, what, threshold=0.7, ref_width=LOOT_REF_WIDTH):
    """Looks for a picture every half second, up to 10 times, and returns its rectangle.
    Used for marks that text recognition cannot read, such as a single key letter.
    Stops the bot when the picture never shows up."""
    for attempt in range(1, TRIES + 1):
        rect = winutil.get_rect(hwnd)
        hits, _ = vision.find_image(bot, vision.region(rect, *area), icon, threshold, rect[2] / ref_width)
        if hits:
            return hits[0]
        if attempt < TRIES:
            clear_loot(bot, hwnd)   # a pop-up may be covering it
            bot.sleep(POLL)
    raise Halt(f"Stopped: the picture '{icon.name}' was not detected ({what}) after {TRIES} tries.")


def _parse_ratio(text):
    """A number pair such as 0/1 from OCR text, as (first, second), or None. Look-alike letters count."""
    found = _RATIO.search(text)
    if found:
        return int(found.group(1)), int(found.group(2))
    for found in _RATIO_LOOSE.finditer(text):
        first, second = found.group(1), found.group(2)
        if not any(ch.isdigit() for ch in first + second):
            continue
        first, second = first.translate(_LOOKALIKE), second.translate(_LOOKALIKE)
        if first.isdigit() and second.isdigit():
            return int(first), int(second)
    return None


def wait_ratio(bot, hwnd, area, what, accept=None, poll=POLL):
    """Reads a number pair such as 5/5 from an area, every half second, up to 10 times.
    Returns (first, second). `accept(first, second)` can reject a reading that is not the expected one yet."""
    text = ""
    for attempt in range(1, TRIES + 1):
        text = " ".join(w.text for w in read_words(bot, hwnd, area))
        found = _parse_ratio(text)
        if found and (accept is None or accept(*found)):
            return found
        if attempt < TRIES:
            clear_loot(bot, hwnd)
            bot.sleep(poll)
    raise Halt(f"Stopped: the numbers ({what}) could not be read after {TRIES} tries. "
               f"Text read: '{text[:60]}'")


# ----- back to the game world -----
def ensure_world(bot, hwnd):
    """Kept so the activities can still call it, but it no longer looks at the screen. The Game Menu
    check with Esc is only done once, after logging in (see character.py), to save time."""
    return


LEAVE_ESC_MAX = 3      # most Esc presses when closing windows
def leave_windows(bot, hwnd):
    """Closes the windows a step left open. The game world is checked before every press, so Esc
    is never pressed in the plain game world and cannot open the Game Menu."""
    bot.sleep(1.0)
    for press in range(LEAVE_ESC_MAX):
        if scene.world_visible(bot, hwnd):
            return
        if close_stray_popup(bot, hwnd):
            continue
        press_esc(bot, hwnd)
        bot.sleep(0.6)
    if not scene.world_visible(bot, hwnd):
        bot.log("The game world is not showing after closing the windows.", "WARN")


REVIVE_POINT = (0.786, 0.90)   # "Return to save point" button on the Death screen (estimate, verify live)
REVIVE_TRIES = 3
REVIVE_WAIT = 6                # seconds for the character to reappear after the click


def revive_if_dead(bot, hwnd):
    """If the Death screen is showing, returns the character to the save point.
    Returns True when a revive was needed."""
    if not scene.character_dead(bot, hwnd):
        return False
    bot.log("The character is dead. Returning to the save point.", "WARN")
    for attempt in range(1, REVIVE_TRIES + 1):
        click_fraction(bot, hwnd, REVIVE_POINT, "Return to save point", hold_ms=100)
        bot.sleep(REVIVE_WAIT)
        if not scene.character_dead(bot, hwnd):
            bot.log("The character is alive again.", "OK")
            return True
        bot.log(f"The Death screen is still showing ({attempt}/{REVIVE_TRIES}).", "WARN")
    raise Halt("Stopped: the character could not be revived from the Death screen.")