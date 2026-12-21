"""Quest Board: refreshes the commissions towards the best reward level, starts them and follows
the quests until the Quest Board is done."""
import random
import re
import time
from difflib import SequenceMatcher

from PIL import Image, ImageGrab

import humanize
import ingame
import vision
import winutil
from errors import Halt

# ----- areas, as fractions of the game window: (left, top, right, bottom) -----
EVENT_LIST_AREA = (0.048, 0.281, 0.652, 0.765)   # the list of daily events
POPUP_AREA = (0.438, 0.240, 0.501, 0.271)        # the word "Quest" of the info window's title. The area is kept
POPUP_WORD = "quest"                             # small on purpose: the board's own big title would match a wider one
ATTEMPT_AREA = (0.181, 0.311, 0.344, 0.368)      # "Attempts:0/1" in the info window
MAIN_AREA = (0.416, 0.757, 0.592, 0.835)         # the "Start Commission" button of the board
REFRESH_AREA = (0.659, 0.287, 0.797, 0.326)      # "attempts: 5", or "cost:" when none are left
CONFIRM_AREA = (0.378, 0.285, 0.604, 0.344)      # title of the "Start Commission" confirmation
TRACKER_AREA = (0.022, 0.173, 0.158, 0.429)      # the quest widget in the game world
QUESTS_TITLE_AREA = (0.04, 0.04, 0.18, 0.11)     # title of the Quests window
GO_AREA = (0.681, 0.785, 0.752, 0.831)           # the Go button of the Quests window
LIMIT_AREA = (0.200, 0.725, 0.800, 0.790)        # "You've reached today's participation limit..." line
COORD_AREA = (0.885, 0.155, 0.945, 0.187)        # the map coordinates "293, 364" under the minimap
MISSION_AREA = (0.203, 0.237, 0.333, 0.274)      # the running commission in the Daily list of the Quests window

# The five quest cards. They are not used yet: they are for spotting rare rewards later.
QUEST_AREAS = ((0.104, 0.267, 0.242, 0.511), (0.297, 0.275, 0.447, 0.498), (0.518, 0.282, 0.654, 0.511),
               (0.194, 0.516, 0.333, 0.736), (0.390, 0.510, 0.516, 0.740))

# ----- points, as fractions of the game window -----
GO = (0.499, 0.745)            # Go in the Quest Board info window
START = (0.504, 0.796)         # Start Commission on the board
CONFIRM = (0.621, 0.688)       # Start Commission in the confirmation window
QUEST_ICON = (0.040, 0.153)    # Quest tab icon above the quest widget; opens the Quests window
DAILY_TAB = (0.062, 0.407)     # Daily tab of the Quests window
QUEST_GO = (0.714, 0.809)      # Go button of the Quests window
LIMIT_CLOSE = (0.500, 0.930)   # empty space below "Tap blank space to close"

REFRESH_POINTS = ((0.222, 0.286), (0.432, 0.300), (0.638, 0.299), (0.318, 0.533), (0.494, 0.519))
COLOR_POINTS = ((0.167, 0.336), (0.370, 0.329), (0.581, 0.343), (0.258, 0.575), (0.439, 0.570))

# ----- reward levels, told apart by colour -----
LEVELS = {"LOW": (132, 182, 235), "MID": (194, 140, 198), "HIGH": (239, 160, 99)}
COLOR_TOLERANCE = 45           # largest colour distance still accepted as one of the levels
COLOR_RADIUS = 2               # the colour is the average of (2 * radius + 1) squared pixels

# ----- timing and limits -----
BOARD_WAITS = (15, 11, 5, 5)   # seconds waited before each look for the opened board
REFRESH_SETTLE = 0.5           # seconds for the card animation after a refresh
REFRESH_POLL = 0.25            # seconds between looks at the attempts counter after clicking Refresh
COLOR_RECHECK = 0.2            # seconds between two colour reads that must agree
MAX_REFRESH = 30               # refreshes allowed in one run, as a safety limit
LIMIT_AFTER = 60               # seconds after Start Commission before "You've reached" is looked for
START_SETTLE = 3.0             # seconds after starting before the first look at the quest widget
FIRST_LOOK_TRIES = 8           # the quest takes a moment to show in the widget: looks before giving up
FIRST_LOOK_EVERY = 2.5         # seconds between those looks
FUZZY_MIN = 7                  # markers with at least this many letters also match with a small OCR mistake
FUZZY_RATIO = 0.86             # how alike the text must be for such a match
CHECK_EVERY = 10               # seconds between looks at the quest widget and the map coordinates
STILL_CHECKS = 3               # looks in a row with the same coordinates before the character counts as stopped
CLICKS_PER_MARKER = 3          # clicks on a marker for a stopped character before the bot gives up
MISSING_TRIES = 3              # looks in a row without any marker before the Quest Board counts as finished
BOARD_CYCLES = 3               # times the board is waited for, checked in the Quests window and Event window, and started again
MAX_RECOVERY = 3               # times the Quests window is used before the bot stops
MAX_CHECKS = 90                # looks at the quest widget before the bot gives up (15 minutes)

# What the quest widget shows while a commission is running. A name ending with * is a stem: it
# matches when the text only starts with it, because OCR misreads the rest of long names.
MARKERS = ("Defeat", "Eliminate", "Repel", "Chase away", "Capture Hydras", "Exorcise", "Catch", "Pummel",
           "Provide spa", "Head to", "Commemorative Photo", "Order Member", "Wealthy Merchant", "Sorrowful",
           "Gang of Thieves", "Boastful Blacksmith", "Girl Group Audience", "Mage Couple",
           "Assass*", "Prontera Soldier", "Fishmonger", "Monster Enthusiast",
           "Little Bear Squad", "Gravekeeper", "Graveyard Notice", "Church Acolyte")


# ----- the Event window: steps 1 to 5 -----
def _open_and_read(bot, hwnd):
    """Opens the Quest Board info window from the Event list and returns its attempts as (done, total)."""
    ingame.begin(bot, hwnd, "Quest Board: opening the Event window.")
    ingame.open_event_window(bot, hwnd)

    ingame.begin(bot, hwnd, "Quest Board: looking for it in the Event list.")
    word = ingame.wait_word(bot, hwnd, EVENT_LIST_AREA, "board", "Event list", confirm=0.3)
    ingame.click_word(bot, hwnd, word, "Quest Board")

    ingame.begin(bot, hwnd, "Quest Board: checking the info window.")
    ingame.wait_word(bot, hwnd, POPUP_AREA, POPUP_WORD, "Quest Board info window")
    done, total = ingame.wait_ratio(bot, hwnd, ATTEMPT_AREA, "Quest Board attempts")
    bot.log(f"Quest Board attempts: {done}/{total}.")
    return done, total


def _finish(bot, hwnd, daily):
    # The info window is closed and the Event window is kept open for the next activity.
    ingame.back_to_event(bot, hwnd, popup=(POPUP_AREA, POPUP_WORD))
    daily.quest_board = 1
    bot.log("Quest Board done.", "OK")


# ----- the board: steps 6 to 8 -----
def _wait_for_board(bot, hwnd):
    """After Go, the character walks to the board. Looks for the Start Commission button at set times."""
    for number, wait in enumerate(BOARD_WAITS, 1):
        bot.log(f"Quest Board: waiting {wait} seconds for the board (look {number} of {len(BOARD_WAITS)}).")
        humanize.pointer_wait(bot, hwnd, wait)    # only the mouse moves while waiting: no camera, no zoom
        ingame.clear_loot(bot, hwnd)
        if ingame.find_word(ingame.read_words(bot, hwnd, MAIN_AREA), "commission"):
            bot.log("Quest Board: the board is open.")
            return
    raise Halt("Stopped: the Quest Board did not open (the word 'Commission' was not detected "
               f"after {len(BOARD_WAITS)} looks).")


def _distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def _level(color):
    """The reward level a colour belongs to (LOW, MID or HIGH), or None when it matches none."""
    name, gap = min(((n, _distance(color, ref)) for n, ref in LEVELS.items()), key=lambda item: item[1])
    return name if gap <= COLOR_TOLERANCE else None


def _sample_colors(hwnd):
    """Average colour around each of the five level points, from one capture of the game window."""
    left, top, width, height = winutil.get_rect(hwnd)
    try:
        shot = ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True).convert("RGB")
    except Exception as err:
        raise Halt(f"Stopped: the screen could not be captured ({type(err).__name__}).")
    colors = []
    for fx, fy in COLOR_POINTS:
        px, py = round(width * fx), round(height * fy)
        box = (max(px - COLOR_RADIUS, 0), max(py - COLOR_RADIUS, 0),
               min(px + COLOR_RADIUS + 1, width), min(py + COLOR_RADIUS + 1, height))
        colors.append(shot.crop(box).resize((1, 1), Image.BOX).getpixel((0, 0)))
    return colors


def _read_levels(bot, hwnd):
    """Reward levels of the five quests. The cards animate after a refresh, so the colours are read
    again until two reads in a row agree. Returns (levels, colors)."""
    previous = None
    for _ in range(6):
        colors = _sample_colors(hwnd)
        levels = [_level(c) for c in colors]
        if levels == previous:
            break
        previous = levels
        bot.sleep(COLOR_RECHECK)
    text = ", ".join(f"{i + 1}={level or '?'}" for i, level in enumerate(levels))
    bot.log(f"Quest Board: reward levels {text}.")
    for i, level in enumerate(levels):
        if level is None:
            bot.log(f"Quest Board: quest {i + 1} has an unknown colour RGB {colors[i]}. It will not be refreshed.", "WARN")
    return levels, colors


def _next_target(levels):
    """The quest to refresh next: the first LOW one, and when none is left, the first MID one."""
    for wanted in ("LOW", "MID"):
        for i, level in enumerate(levels):
            if level == wanted:
                return i
    return None


_last_refresh_text = [""]   # what the last look at the refresh label read, for the error message


def _peek_refresh(bot, hwnd):
    """One look at the refresh label. Returns the free attempts left, 0 when it shows the cost
    instead, or None when it could not be read."""
    words = ingame.read_words(bot, hwnd, REFRESH_AREA)
    text = vision.norm(" ".join(w.text for w in words))
    _last_refresh_text[0] = text
    found = re.search(r"attempts(\d+)", text)
    if found:
        return int(found.group(1))
    # "cost" is also accepted when OCR drops or changes its last letters (kcos, cos1, c0st...)
    if re.search(r"c[o0e]s", text) and "attempts" not in text:
        return 0
    return None


def _read_refresh(bot, hwnd):
    """Free refresh attempts left, read every half second, up to 10 times."""
    for attempt in range(1, ingame.TRIES + 1):
        left = _peek_refresh(bot, hwnd)
        if left is not None:
            return left
        if attempt < ingame.TRIES:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    raise Halt(f"Stopped: the refresh attempts ('attempts:' or 'cost:') could not be read after {ingame.TRIES} tries. "
               f"Text read: '{_last_refresh_text[0][:60]}'")


def _wait_refresh_used(bot, hwnd, before):
    """After clicking Refresh, waits until the free attempts drop below `before`."""
    for attempt in range(1, ingame.TRIES + 1):
        bot.sleep(REFRESH_POLL)
        left = _peek_refresh(bot, hwnd)
        if left is not None and left < before:
            return left
        ingame.clear_loot(bot, hwnd)
    raise Halt(f"Stopped: the refresh attempts did not drop after clicking Refresh ({ingame.TRIES} tries).")


def _refresh_quests(bot, hwnd):
    """Refreshes blue quests until none is left, then purple ones, while free attempts remain."""
    known_left = None   # the counter was already read while waiting for the last refresh to register
    for _ in range(MAX_REFRESH):
        ingame.begin(bot, hwnd, "Quest Board: checking the quests.")
        levels, _ = _read_levels(bot, hwnd)
        target = _next_target(levels)
        if target is None:
            bot.log("Quest Board: no quest is left to improve.")
            return
        left = known_left if known_left is not None else _read_refresh(bot, hwnd)
        if left == 0:
            bot.log("Quest Board: no free refresh attempts left.")
            return
        bot.log(f"Quest Board: refreshing quest {target + 1} ({levels[target]}). Free attempts left: {left}.")
        ingame.click_fraction(bot, hwnd, REFRESH_POINTS[target], f"Refresh {target + 1}")
        known_left = _wait_refresh_used(bot, hwnd, left)
        bot.sleep(REFRESH_SETTLE)
    raise Halt(f"Stopped: {MAX_REFRESH} refreshes were made and the quests are still not settled.")


def _start_commission(bot, hwnd):
    """Clicks Start Commission. When a quest is not top level, the game asks to confirm."""
    ingame.begin(bot, hwnd, "Quest Board: checking the quests before starting.")
    levels, _ = _read_levels(bot, hwnd)
    expect_confirm = any(level != "HIGH" for level in levels)

    ingame.click_fraction(bot, hwnd, START, "Start Commission")
    if expect_confirm:
        ingame.begin(bot, hwnd, "Quest Board: waiting for the confirmation window.")
        ingame.wait_word(bot, hwnd, CONFIRM_AREA, "start", "Start Commission confirmation")
        bot.sleep(0.3)
        ingame.click_fraction(bot, hwnd, CONFIRM, "Start Commission (confirm)")
    else:
        # All five are top level, so no window is expected. A quick look in case the colours misled.
        bot.sleep(1.0)
        if ingame.find_word(ingame.read_words(bot, hwnd, CONFIRM_AREA), "start"):
            bot.log("The confirmation window appeared anyway. Confirming.")
            bot.sleep(0.3)
            ingame.click_fraction(bot, hwnd, CONFIRM, "Start Commission (confirm)")
    bot.log("Quest Board: commission started.")


# ----- following the quests: steps 9 to 11 -----
def _lines(words):
    """Groups OCR words into text lines, each sorted from left to right."""
    lines = []
    for w in sorted(words, key=lambda word: word.y + word.h / 2):
        centre = w.y + w.h / 2
        if lines and abs(centre - lines[-1]["centre"]) <= max(lines[-1]["height"], w.h) * 0.6:
            lines[-1]["words"].append(w)
        else:
            lines.append({"centre": centre, "height": w.h, "words": [w]})
    return [sorted(line["words"], key=lambda word: word.x) for line in lines]


def _fuzzy_find(text, key):
    """(start, length) of a piece of `text` nearly equal to `key`, or None. Allows a letter or two to be misread."""
    best, found = 0.0, None
    for size in (len(key) - 1, len(key), len(key) + 1):
        for at in range(len(text) - size + 1):
            ratio = SequenceMatcher(None, text[at:at + size], key).ratio()
            if ratio > best:
                best, found = ratio, (at, size)
    return found if best >= FUZZY_RATIO else None


def _whole_words(texts, owner, start, size, open_end=False):
    """True when the match is not just part of a longer word. 'Catch' inside 'catching' is refused.
    A match may start in the middle of a word only right after the tag 'Commission' (with up to two
    stray characters between), because the widget prints '[Commission]Eliminate ...' and OCR often
    glues the two together. With `open_end`, letters may follow the match (a stem such as 'Assass')."""
    first, last = owner[start], owner[start + size - 1]
    before = texts[first][:start - owner.index(first)]
    after = texts[last][start + size - owner.index(last):]
    if before:
        tag = before.rfind("commission")
        if tag < 0 or len(before) - tag - len("commission") > 2:
            return False
    return open_end or not after[:1].isalpha()


def _marker_rect(words, marker):
    """Rectangle (left, top, right, bottom) where the marker's text is, or None.
    The widget wraps long quest names onto a second line, so the text of all lines is read as one
    flow, ignoring spaces and punctuation. The rectangle is that of the part on the first line."""
    key = vision.norm(marker)
    open_end = marker.endswith("*")          # a stem such as "Assass*" may be followed by more letters
    ordered, line_of = [], []
    for number, line in enumerate(_lines(words)):
        ordered += line
        line_of += [number] * len(line)
    texts = [vision.norm(w.text) for w in ordered]
    joined = "".join(texts)
    owner = []
    for index, text in enumerate(texts):
        owner += [index] * len(text)

    match = None
    at = joined.find(key)
    while at >= 0:
        if _whole_words(texts, owner, at, len(key), open_end):
            match = (at, len(key))
            break
        at = joined.find(key, at + 1)
    if match is None and len(key) >= FUZZY_MIN and not open_end:
        fuzzy = _fuzzy_find(joined, key)
        if fuzzy and _whole_words(texts, owner, *fuzzy):
            match = fuzzy
    if match is None:
        return None
    start, size = match
    used = sorted(set(owner[start:start + size]))
    first_line = line_of[used[0]]
    part = [ordered[i] for i in used if line_of[i] == first_line]
    return (min(w.x for w in part), min(w.y for w in part),
            max(w.x + w.w for w in part), max(w.y + w.h for w in part))


def _look(bot, hwnd):
    """Looks for a marker in the quest widget. Returns (hit, text): `hit` is (marker, rectangle) for the
    topmost marker or None, and `text` is what was read, for the log. The widget is read twice, as a plain
    picture and as white text only, and each reading is searched on its own, because the two readings
    of the same words would mix together if they were joined."""
    seen = []
    for mode in ("white", "normal"):
        words = ingame.read_words(bot, hwnd, TRACKER_AREA, mode)
        seen.append(" ".join(w.text for w in words))
        found = []
        for marker in MARKERS:
            rect = _marker_rect(words, marker)
            if rect:
                found.append((marker, rect))
        if found:
            return min(found, key=lambda item: item[1][1]), " | ".join(seen)
    return None, " | ".join(seen)


def _open_board(bot, hwnd, daily):
    """Waits for the board after Go, and starts the commission on it. When the board never shows
    (the character can get stuck on the way), the cycle is:
      a. look in the Quests window (Daily tab) for the running commission;
      b. when it is not there, look in the Event window: if the Quest Board is already taken, it is
         done; if not, press Go in its info window again;
      c. wait for the board again, and repeat from a.
    Returns "started" (the board was used), "running" (the commission was found running in the
    Quests window and Go was pressed there) or "done" (the Event window shows it taken)."""
    for cycle in range(1, BOARD_CYCLES + 1):
        try:
            _wait_for_board(bot, hwnd)
        except Halt as err:
            bot.log(f"Quest Board: {err} Checking the Quests window (cycle {cycle} of {BOARD_CYCLES}).", "WARN")
        else:
            _refresh_quests(bot, hwnd)
            _start_commission(bot, hwnd)
            return "started"

        try:
            running = _resume_started(bot, hwnd)           # step a
        except Halt as err:                                # the Quests window itself did not open
            bot.log(f"Quest Board: the Quests window could not be checked. {err}", "WARN")
            running = False
        if running:
            bot.log("Quest Board: the running commission was found in the Quests window.", "OK")
            return "running"

        bot.log("Quest Board: no running commission. Checking the Event window.", "WARN")   # step b
        taken, total = _open_and_read(bot, hwnd)
        if taken >= total:
            _finish(bot, hwnd, daily)
            return "done"
        if cycle < BOARD_CYCLES:
            bot.log(f"Quest Board: not taken yet ({taken}/{total}). Pressing Go again.", "WARN")
            ingame.begin(bot, hwnd, "Quest Board: pressing Go.")
            ingame.press_go(bot, hwnd, GO, POPUP_AREA, POPUP_WORD, "Go")   # step c: wait again
    raise Halt(f"Stopped: the Quest Board did not open after {BOARD_CYCLES} tries "
               "(the Quests window and the Event window were checked each time).")


def _verify_done(bot, hwnd, daily):
    """Looks at the Quest Board attempts again. Returns True when it is done (1/1)."""
    bot.log("Quest Board: checking whether it is finished.")
    done, total = _open_and_read(bot, hwnd)
    if done >= total:
        _finish(bot, hwnd, daily)
        return True
    bot.log(f"Quest Board is not finished yet ({done}/{total}).")
    ingame.leave_windows(bot, hwnd)
    return False


def _recover(bot, hwnd):
    """The marker may have scrolled out of the quest widget. Resumes the commission from the Quests window."""
    bot.log("Quest Board: the quest may be hidden in the widget. Opening the Quests window.")
    ingame.ensure_world(bot, hwnd)
    ingame.begin(bot, hwnd, "Quest Board: clicking the quest icon.")
    ingame.click_fraction(bot, hwnd, QUEST_ICON, "Quest icon")
    ingame.wait_word(bot, hwnd, QUESTS_TITLE_AREA, "quests", "Quests window")
    ingame.click_fraction(bot, hwnd, DAILY_TAB, "Daily tab")
    ingame.begin(bot, hwnd, "Quest Board: looking for the Go button.")
    ingame.wait_word(bot, hwnd, GO_AREA, "go", "Go button of the Daily quest")
    ingame.press_go(bot, hwnd, QUEST_GO, GO_AREA, "go", "Go")


def _resume_started(bot, hwnd):
    """Go in the info window does nothing when the commission was started earlier (the run before
    was interrupted). The Quests window is then used: its Daily tab shows the running commission,
    and its Go button sends the character on with it. The text "Commission" slides to the left in
    that list, so only "mission" is looked for. This is not the "Guild" marker, which belongs to the
    Guild quest. Returns True when the commission was found and Go was pressed."""
    bot.log("Quest Board: Go does not work. Checking the Quests window for a commission "
            "that has already started.", "WARN")
    ingame.leave_windows(bot, hwnd)
    ingame.begin(bot, hwnd, "Quest Board: clicking the quest icon.")
    ingame.click_fraction(bot, hwnd, QUEST_ICON, "Quest icon")
    ingame.wait_word(bot, hwnd, QUESTS_TITLE_AREA, "quests", "Quests window")
    ingame.click_fraction(bot, hwnd, DAILY_TAB, "Daily tab")
    bot.sleep(1.0)
    for look in range(1, ingame.TRIES + 1):
        words = ingame.read_words(bot, hwnd, MISSION_AREA)
        # The sliding text is read glued to its neighbours (for example ")mmissionlEliT"), so the
        # word is looked for inside the text of the whole area, not as a word of its own.
        if "mission" in vision.norm(" ".join(w.text for w in words)):
            bot.log("Quest Board: the commission has already started. Pressing Go in the Quests window.", "OK")
            ingame.wait_word(bot, hwnd, GO_AREA, "go", "Go button of the Daily quest")
            ingame.press_go(bot, hwnd, QUEST_GO, GO_AREA, "go", "Go (Quests window)")
            return True
        if look < ingame.TRIES:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    seen = " ".join(w.text for w in words)
    bot.log(f"Quest Board: no running commission in the Daily tab. Text read: {seen[:80]}", "WARN")
    return False


def _limit_reached(bot, hwnd, daily, board_started):
    """From LIMIT_AFTER seconds after Start Commission on, looks for the "All commissions are completed"
    screen ("You've reached today's participation limit"). When it shows, the Quest Board is done:
    the screen is closed with a click on empty space. Returns True when it was found."""
    if time.monotonic() - board_started < LIMIT_AFTER:
        return False
    text = vision.norm(" ".join(w.text for w in ingame.read_words(bot, hwnd, LIMIT_AREA)))
    if "reached" not in text and "participation" not in text:
        return False
    bot.log("Quest Board: \"You've reached\" is showing, so all commissions are completed.")
    ingame.click_fraction(bot, hwnd, LIMIT_CLOSE, "Close the rewards screen")
    bot.sleep(1.0)
    _finish(bot, hwnd, daily)
    return True


def _first_look(bot, hwnd):
    """The quest takes a moment to appear in the widget after starting. Looks every few seconds
    and returns the first marker found, or None when none appears."""
    for attempt in range(1, FIRST_LOOK_TRIES + 1):
        ingame.clear_loot(bot, hwnd)
        hit, seen = _look(bot, hwnd)
        if hit:
            return hit
        bot.log(f"Quest Board: no quest marker yet ({attempt}/{FIRST_LOOK_TRIES}). Text read: {seen[:110]}", "WARN")
        if attempt < FIRST_LOOK_TRIES:
            bot.sleep(FIRST_LOOK_EVERY)
    return None


def _read_coords(bot, hwnd):
    """The map coordinates under the minimap as (x, y), or None when they could not be read."""
    text = " ".join(w.text for w in ingame.read_words(bot, hwnd, COORD_AREA))
    found = re.search(r"(\d+)\D{1,3}(\d+)", text)
    return (int(found.group(1)), int(found.group(2))) if found else None


def _watch(bot, hwnd, daily, can_restart, board_started):
    """Follows the running commission. Returns "done", or "restart" when the quest never began.

    Every CHECK_EVERY seconds the map coordinates are read. While they change, the character is
    doing the quest and the quest widget is not looked at. When they stay the same, the widget is read:
      - a marker is clicked once the coordinates stayed the same for STILL_CHECKS looks; after
        CLICKS_PER_MARKER clicks on the same marker without any movement the bot stops;
      - when no marker shows for MISSING_TRIES looks in a row, the Quest Board is checked and, when it
        is finished, ended."""
    bot.sleep(START_SETTLE)
    ingame.ensure_world(bot, hwnd)
    bot.log("Quest Board: following the quests.")
    first = _first_look(bot, hwnd)
    if first is None:
        if can_restart:
            bot.log("Quest Board: no quest marker appeared. Repeating the flow once.", "WARN")
            return "restart"
        raise Halt("Stopped: no quest marker was detected, even after repeating the Quest Board flow.")
    bot.log("Quest Board: the quests have started.", "OK")

    recoveries = 0
    missing = 0          # looks in a row without any marker
    current = None       # the marker that is showing
    last_coords = None
    still = 0            # looks in a row with the same coordinates
    was_moving = False
    next_human = 0.0     # the time after which the next look-around may happen while moving
    clicks = {}          # clicks made on each marker because the character stood still
    resume = False       # set after a revive: the next marker is clicked without waiting for stillness
    for check in range(1, MAX_CHECKS + 1):
        started = time.monotonic()
        ingame.clear_loot(bot, hwnd)
        if _limit_reached(bot, hwnd, daily, board_started):
            return "done"   # "You've reached" is one small read, so it is looked for even while moving

        coords = _read_coords(bot, hwnd)
        moving = coords is not None and last_coords is not None and coords != last_coords
        if coords is None:
            bot.log("Quest Board: the map coordinates could not be read.", "WARN")
        else:
            still = 0 if (moving or last_coords is None) else still + 1
            last_coords = coords

        if moving:
            # The character is doing the quest. The quest widget is not looked at.
            if not was_moving:
                bot.log(f"Quest Board: the character is moving ({coords[0]}, {coords[1]}).")
            if time.monotonic() >= next_human:
                humanize.moving_activity(bot, hwnd)       # 2 to 5 s of mouse, camera and zoom
                next_human = time.monotonic() + random.uniform(20, 60)
            was_moving, missing = True, 0
            clicks.clear()   # it is moving again, so any earlier click worked
        else:
            was_moving = False
            if ingame.revive_if_dead(bot, hwnd):
                # Back at the save point: the quest must be resumed by clicking its marker again.
                resume, last_coords, still, current = True, None, 0, None
                clicks.clear()
                bot.sleep(2.0)
                continue
            if check == 1:
                hit, seen = first, ""
            else:
                hit, seen = _look(bot, hwnd)

            if hit is None:
                missing += 1
                current = None
                bot.log(f"Quest Board: no quest marker ({missing}/{MISSING_TRIES}). Text read: {seen[:90]}")
                if missing >= MISSING_TRIES:
                    if _verify_done(bot, hwnd, daily):
                        return "done"
                    missing = 0
                    recoveries += 1
                    if recoveries > MAX_RECOVERY:
                        raise Halt("Stopped: the quest could not be resumed from the Quests window.")
                    _recover(bot, hwnd)
            else:
                missing = 0
                marker, rect = hit
                if marker != current:
                    current = marker
                    bot.log(f"Quest Board: the quest is '{marker}'.")
                if still >= STILL_CHECKS or resume:
                    made = clicks.get(marker, 0)
                    if made >= CLICKS_PER_MARKER:
                        raise Halt(f"Stopped: the character is not moving after {CLICKS_PER_MARKER} clicks "
                                   f"on the marker '{marker}' (coordinates {coords[0]}, {coords[1]}).")
                    clicks[marker] = made + 1
                    why = ("The character was revived" if resume
                           else f"The character has not moved for {STILL_CHECKS * CHECK_EVERY} seconds")
                    bot.log(f"Quest Board: {why} (at {coords[0]}, {coords[1]}). Clicking the marker "
                            f"({made + 1}/{CLICKS_PER_MARKER}).", "WARN")
                    ingame.click_word(bot, hwnd, rect, f"Quest marker '{marker}'")
                    still, resume = 0, False
        bot.sleep(max(CHECK_EVERY - (time.monotonic() - started), 1.0))
    raise Halt(f"Stopped: the Quest Board is still not finished after {MAX_CHECKS} looks.")


def run(bot, hwnd, daily):
    ingame.require_assets()

    for round_number in (1, 2):
        done, total = _open_and_read(bot, hwnd)
        if done >= total:
            _finish(bot, hwnd, daily)
            return

        ingame.begin(bot, hwnd, "Quest Board: pressing Go.")
        resumed = ingame.press_go(bot, hwnd, GO, POPUP_AREA, POPUP_WORD, "Go",
                                   stuck=lambda: _resume_started(bot, hwnd))
        if resumed:
            # The commission was already running: no board to open, refresh or start.
            bot.log("Quest Board: the running commission was resumed.", "OK")
        elif _open_board(bot, hwnd, daily) == "done":
            return
        board_started = time.monotonic()

        if _watch(bot, hwnd, daily, (round_number == 1), board_started) == "done":
            return
        ingame.ensure_world(bot, hwnd)   # back to the game world before the flow is repeated