"""Reading the game screen: which screen is showing right now."""
from pathlib import Path

from PIL import Image, ImageGrab

import vision
import winutil
from errors import StepFailed

BASE = Path(__file__).parent

STRIP = (0.0, 0.72, 1.0, 1.0)   # the bottom of the window: reward windows, dialogs, Continue Adventure

# The game world is recognised by three things that are always on screen: the green HP bar and the
# blue SP bar at the top left (read by colour, no OCR needed) and the inventory icon at the bottom right.
HP_POINT = (0.064, 0.093)       # fractions of the game window
HP_COLOR = (164, 229, 71)
SP_POINT = (0.063, 0.106)
SP_COLOR = (66, 233, 246)
COLOR_TOLERANCE = 45            # largest colour distance still accepted
COLOR_RADIUS = 2                # the colour is the average of (2 * radius + 1) squared pixels

BAG_AREA = (0.937, 0.941, 0.966, 0.983)
BAG_ICON = BASE / "assets" / "inventory.png"
BAG_REF_WIDTH = 1440            # game window width when the inventory picture was captured
BAG_THRESHOLD = 0.6

# The Game Menu is recognised by the word "Settings" or "Casual", either one is enough.
MENU_SETTINGS_AREA = (0.917, 0.822, 0.976, 0.891)
MENU_CASUAL_AREA = (0.921, 0.820, 0.971, 0.890)

# A dead character shows "Death" with the buttons "Return to save point" and "Revive in place".
REVIVE_AREA = (0.892, 0.914, 0.944, 0.947)


def read_strip(bot, hwnd):
    """Reads only the bottom strip of the game window. This is much quicker than reading the whole
    window, and everything needed to follow the loading and the pop-ups is inside it."""
    rect = winutil.get_rect(hwnd)
    return rect, vision.ocr_words(bot, vision.region(rect, *STRIP), "both")


def read(bot, hwnd):
    """Reads all text in the game window. Returns (window rectangle, words).
    Both OCR passes are used because the in-game text is white with a dark outline."""
    rect = winutil.get_rect(hwnd)
    return rect, vision.ocr_words(bot, rect, "both")


def has(words, phrase):
    return bool(vision.find_phrases(words, phrase))


def _text_in(bot, hwnd, area):
    """The text of one small part of the game window, lower-cased and without spaces or punctuation."""
    words = vision.ocr_words(bot, vision.region(winutil.get_rect(hwnd), *area), "both")
    return vision.norm(" ".join(w.text for w in words))


def menu_visible(bot, hwnd):
    """True when the Game Menu is open: "Settings" or "Casual" is read in its spot."""
    if "settings" in _text_in(bot, hwnd, MENU_SETTINGS_AREA):
        return True
    return "casual" in _text_in(bot, hwnd, MENU_CASUAL_AREA)


def character_dead(bot, hwnd):
    """True when the Death screen is showing: "Revive" is read on its button."""
    return "reviv" in _text_in(bot, hwnd, REVIVE_AREA)


def _distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def _average_color(shot, width, height, point):
    px, py = round(width * point[0]), round(height * point[1])
    box = (max(px - COLOR_RADIUS, 0), max(py - COLOR_RADIUS, 0),
           min(px + COLOR_RADIUS + 1, width), min(py + COLOR_RADIUS + 1, height))
    return shot.crop(box).resize((1, 1), Image.BOX).getpixel((0, 0))


def _bars_visible(hwnd):
    """True when the HP bar is green and the SP bar is blue, read from one capture of the window."""
    left, top, width, height = winutil.get_rect(hwnd)
    try:
        shot = ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True).convert("RGB")
    except Exception:
        return False
    return (_distance(_average_color(shot, width, height, HP_POINT), HP_COLOR) <= COLOR_TOLERANCE and
            _distance(_average_color(shot, width, height, SP_POINT), SP_COLOR) <= COLOR_TOLERANCE)


def world_visible(bot, hwnd):
    """True when the HP colour, the SP colour and the inventory icon are all found. The colours are
    checked first because they cost no OCR; the icon is only searched when both colours matched."""
    if not _bars_visible(hwnd):
        return False
    if not BAG_ICON.exists():
        raise StepFailed(f"inventory.png not found in the 'assets' folder: {BAG_ICON}")
    rect = winutil.get_rect(hwnd)
    hits, _ = vision.find_image(bot, vision.region(rect, *BAG_AREA), BAG_ICON,
                                BAG_THRESHOLD, rect[2] / BAG_REF_WIDTH)
    return bool(hits)


def screen_state(bot, hwnd, assume_menu=False):
    """"world" when the game world is showing, "menu" when the Game Menu is open, otherwise None.
    The world is checked first because it costs no OCR. The Game Menu covers the inventory icon, so
    the two can never be mistaken for each other. With assume_menu, a screen that is not the world
    counts as the menu without reading it: used right after the bot pressed Esc itself."""
    if world_visible(bot, hwnd):
        return "world"
    if assume_menu or menu_visible(bot, hwnd):
        return "menu"
    return None