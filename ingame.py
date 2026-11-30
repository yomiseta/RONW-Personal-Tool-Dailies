"""Building blocks shared by the in-game daily activities.

Positions and areas are fractions of the game window, so they keep working at any window size.
Every step starts by closing item pop-ups, because loot windows can appear at any moment and
would cover whatever the step is about to read or click.
"""
import random
import re
from pathlib import Path

import inputs
import scene
import vision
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
        inputs.click_point(bot, hwnd, (left + right) // 2, (top + bottom) // 2)
        closed += 1
        bot.log(f"Item pop-up closed (#{closed}).")
        bot.sleep(0.5)
    return closed


def close_ads(bot, hwnd):
    """Closes advertisement windows the game may open over itself."""
    for text in winutil.close_popup_windows(hwnd):
        bot.log(f"Extra game window closed ({text}).", "WARN")
        bot.sleep(0.5)


def begin(bot, hwnd, text):
    """Start of a step: closes extra windows and item pop-ups first, then logs what the step does."""
    close_ads(bot, hwnd)
    clear_loot(bot, hwnd)
    bot.log(text)


# ----- clicking -----
def click_fraction(bot, hwnd, point, what, hold_ms=None):
    """Clicks a fixed point of the game window, exactly, with no random offset."""
    x, y = screen_point(hwnd, *point)
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, x, y, hold_ms=hold_ms)
    bot.log(f"{what}: clicked at x={x}, y={y}.")


def click_word(bot, hwnd, rect, what):
    """Clicks the exact centre of a word found on screen."""
    x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    winutil.activate(hwnd)
    bot.sleep(random.uniform(0.1, 0.2))
    inputs.click_point(bot, hwnd, x, y)
    bot.log(f"{what}: clicked at x={x}, y={y}.")


def press_go(bot, hwnd, point, area, word, what="Go", then=None):
    """Clicks Go, then watches whether it worked. The click worked when the window's title word is
    gone, or when the window that Go opens is showing (`then` = (area, word)). The old window can stay
    on screen for a moment while the next one loads, so it is looked at a few times before Go is
    clicked again."""
    for attempt in range(1, GO_TRIES + 1):
        click_fraction(bot, hwnd, point, what, hold_ms=GO_HOLD_MS)
        for _ in range(GO_LOOKS):
            bot.sleep(GO_POLL)
            if then and find_word(read_words(bot, hwnd, then[0]), then[1]) is not None:
                return
            if find_word(read_words(bot, hwnd, area), word) is None:
                return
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
    """Presses Esc until the game world is on screen. The screen is read before each press, so Esc is
    never pressed once the world is showing.
    The world is recognised by the HP colour, the SP colour and the inventory icon, the Game Menu by
    "Settings" or "Casual". When the world's markers are hidden, Esc is the test: it closes whatever is
    on top, and when nothing is left it opens the Game Menu. A menu that opened and closed means the
    world is clear."""
    menu_seen = False
    for _ in range(MAX_ESC):
        state = scene.screen_state(bot, hwnd)
        if state == "world":
            return
        if state == "menu":
            menu_seen = True
            press_esc(bot, hwnd)       # the Game Menu is open: close it
            bot.sleep(0.4)
            continue
        if menu_seen:
            # The menu has just closed and nothing else is on screen, so the world is clear.
            bot.log("The game world is clear (the Game Menu opened and closed again).")
            return
        press_esc(bot, hwnd)
        bot.sleep(0.6)
    raise Halt("Stopped: the game world could not be reached with Esc.")


def leave_windows(bot, hwnd):
    """Closes the open game windows with two Esc presses, then makes sure the world is showing."""
    bot.sleep(1.0)
    press_esc(bot, hwnd)
    bot.sleep(0.5)
    press_esc(bot, hwnd)
    ensure_world(bot, hwnd)