"""The steps every AFK Grind has in common. Starting from the game world it opens the Monster Index,
lets the monster's own file choose the map, waits for the character to arrive, sets the auto
battle (idle range, the monster to hunt) and switches the offline idle on.

All points and areas are fractions of the game window (1440 x 1032 with its title bar)."""
import time
from pathlib import Path

import humanize
import ingame
import inputs
import monster_extermination
import quest_board
import scene
import steps
import vision
import winutil
from errors import Halt

# ----- before the AFK Grind of a normal run: are the boosts on, and clearing the windows -----
FIELD_COMBAT_CLOSE = (0.900, 0.264)               # X of the Field Combat window


def boosts_active(bot, hwnd):
    """True when at least one of the two Field Combat boosts (Monster Extermination, Healthy Combat)
    is switched on ("Active"). AFK Grind uses up the boost points, so with both boosts on Unlock
    (no points left) it would earn nothing. Opens Field Combat when it is not showing."""
    if not steps.has_text(bot, hwnd, monster_extermination.TITLE_AREA, "fieldcombat"):
        monster_extermination._open_field_combat(bot, hwnd)
    ingame.begin(bot, hwnd, "AFK Grind: checking the boosts.")
    monster = monster_extermination._button_state(bot, hwnd, monster_extermination.MONSTER_BUTTON_AREA,
                                                  "Monster Extermination")
    healthy = monster_extermination._button_state(bot, hwnd, monster_extermination.HEALTHY_BUTTON_AREA,
                                                  "Healthy Combat")
    bot.log(f"AFK Grind: Monster Extermination is {monster}, Healthy Combat is {healthy}.")
    return "active" in (monster, healthy)


def close_event_windows(bot, hwnd):
    """Closes Field Combat with its X, then the Monster Extermination Go window and the Event window,
    and checks that the game world is showing."""
    ingame.click_fraction(bot, hwnd, FIELD_COMBAT_CLOSE, "Close Field Combat")
    bot.sleep(1.0)
    ingame.leave_windows(bot, hwnd)      # the Go window and then the Event window; never Esc in the world
    if not scene.world_visible(bot, hwnd):
        raise Halt("Stopped: the game world is not showing after closing the Event windows (AFK Grind).")


# ----- game menu and Index -----
INDEX_POINT = (0.656, 0.755)                      # Index button of the Game Menu
INDEX_AREA = (0.058, 0.053, 0.122, 0.097)         # "Index" title
MONSTER_TAB = (0.231, 0.679)                      # Monster Index tab
MONSTER_AREA = (0.061, 0.053, 0.142, 0.095)       # "Monster" title
SEARCH_BOX = (0.426, 0.240)                       # search box of the Monster Index

# ----- walking to the monster -----
ARRIVE_WAIT = 20          # seconds after the map is clicked before the walking is watched
MOVE_CHECK = 5            # seconds between two readings of the map coordinates
COORD_TRIES = 6           # readings in a row that may fail (a loading screen) before stopping
STILL_CHECKS = 2          # readings with the same coordinates that mean "arrived"
MAX_MOVE_CHECKS = 120     # about ten minutes of walking at most

# ----- auto battle settings -----
AUTO_POINT = (0.665, 0.956)                       # the auto battle icon
OFFLINE_AREA = (0.681, 0.925, 0.715, 0.944)       # "Offline" in the settings
SLIDER_AREA = (0.708, 0.893, 0.786, 0.919)        # where the Idle Range diamond is
SLIDER_LEFT = (0.710, 0.908)                      # the left end of the Idle Range
SLIDER_ICON = Path(__file__).parent.parent / "assets" / "idle_slider.png"
SLIDER_REF_WIDTH = 1440                           # window width when the picture was taken
SLIDER_THRESHOLD = 0.55
LIST_AREA = (0.681, 0.592, 0.832, 0.730)          # the monster list of the settings
CANCEL_AREA = (0.651, 0.965, 0.681, 0.981)        # "Cancel" shows once the auto battle runs
MAX_LIST_WAIT = 600       # seconds to wait for the monster to show in the list (it may be dead)
START_ATTEMPTS = 10       # times the monster is clicked before the auto battle must have started
OFFLINE_TOGGLE = (0.799, 0.941)                   # Offline Idle switch
COUNT_AREA = (0.725, 0.950, 0.751, 0.968)         # "count" of "Set battle count"
GO_NOW = (0.756, 0.989)                           # Go Now button
CONFIRM_TITLE_AREA = (0.420, 0.280, 0.580, 0.345)  # "Offline Mode" title of the confirmation pop-up
CONFIRM_POINT = (0.621, 0.689)                    # its Confirm button (measured from a screenshot)
CONFIRM_LOOKS = 6         # looks (0.5 s apart) for that pop-up after Go Now: it does not always appear
LOGOUT_WAIT = 10          # seconds after Go Now: the account logs out


def _open_monster_index(bot, hwnd):
    """Game world -> Esc -> Game Menu -> Index -> Monster Index, each window verified."""
    if not scene.world_visible(bot, hwnd):
        raise Halt("Stopped: AFK Grind must start in the game world, and it is not showing.")
    bot.log("AFK Grind: opening the Game Menu.")
    for attempt in range(1, 4):
        ingame.press_esc(bot, hwnd)
        for _ in range(6):                      # the menu slides in; look for it before pressing again
            bot.sleep(0.5)
            if scene.screen_state(bot, hwnd) == "menu":
                break
        else:
            continue
        break
    else:
        raise Halt("Stopped: the Game Menu did not open after pressing Esc.")
    ingame.click_fraction(bot, hwnd, INDEX_POINT, "Index")
    ingame.wait_word(bot, hwnd, INDEX_AREA, "index", "Index window")
    ingame.click_fraction(bot, hwnd, MONSTER_TAB, "Monster Index tab")
    ingame.wait_word(bot, hwnd, MONSTER_AREA, "monster", "Monster Index window")
    ingame.click_fraction(bot, hwnd, SEARCH_BOX, "Search box")
    bot.sleep(0.5)


def _digits_match(a, b):
    """True when two numbers read by OCR are the same number. A reading that lost a digit or two (62 for
    162, 3 for 365) counts as the same when its digits are all in the other, in order."""
    a, b = str(a), str(b)
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    if len(long) - len(short) not in (1, 2):
        return False
    chars = iter(long)
    return all(c in chars for c in short)       # `in` on an iterator walks forward: a subsequence test


def _same_coords(a, b):
    return a is not None and b is not None and all(_digits_match(p, q) for p, q in zip(a, b))


def _read_map_coords(bot, hwnd):
    """The map coordinates, read three times a moment apart. The most common reading wins, so one
    misread digit (365, 62 for 365, 162) does not decide anything. None when none could be read."""
    readings = []
    for look in range(3):
        coords = quest_board._read_coords(bot, hwnd)
        if coords is not None:
            readings.append(coords)
        if look < 2:
            bot.sleep(0.25)
    if not readings:
        return None
    best = max(set(readings), key=lambda c: (readings.count(c), len(str(c))))   # a longer one wins a tie
    return best


def _wait_until_arrived(bot, hwnd):
    """Waits ARRIVE_WAIT seconds (only the mouse moves), then reads the map coordinates every
    MOVE_CHECK seconds. The character has arrived when they stayed the same for STILL_CHECKS
    readings in a row. A reading that fails is a loading screen: it is tried again, up to
    COORD_TRIES times in a row."""
    bot.log(f"AFK Grind: walking to the monster. Waiting {ARRIVE_WAIT} s first.")
    humanize.pointer_wait(bot, hwnd, ARRIVE_WAIT)
    last, same, failed = None, 0, 0
    for _ in range(MAX_MOVE_CHECKS):
        coords = _read_map_coords(bot, hwnd)
        if coords is None:
            failed += 1
            bot.log(f"AFK Grind: the map coordinates could not be read ({failed}/{COORD_TRIES}).", "WARN")
            if failed >= COORD_TRIES:
                raise Halt("Stopped: the map coordinates could not be read (AFK Grind).")
        else:
            failed = 0
            same = same + 1 if _same_coords(coords, last) else 0
            if same == 0 and last is not None:
                bot.log(f"AFK Grind: the character is still walking ({coords[0]}, {coords[1]}).")
            last = coords
            if same >= STILL_CHECKS:
                bot.log(f"AFK Grind: the character stopped at ({coords[0]}, {coords[1]}).", "OK")
                return
        humanize.pointer_wait(bot, hwnd, MOVE_CHECK)
    raise Halt("Stopped: the character kept moving for too long (AFK Grind).")


def _slider_center(bot, hwnd):
    """Screen position of the middle of the Idle Range diamond, or None. The search compares the
    white panel around the diamond, so it is the same for the grey and for the blue diamond."""
    rect = winutil.get_rect(hwnd)
    hits, _ = vision.find_image(bot, vision.region(rect, *SLIDER_AREA), SLIDER_ICON,
                                SLIDER_THRESHOLD, rect[2] / SLIDER_REF_WIDTH)
    if not hits:
        return None
    left, top, right, bottom = hits[0]
    return (left + right) / 2, (top + bottom) / 2


def _set_idle_range(bot, hwnd, target):
    """Takes the diamond by its exact centre, drags it to the left end and then to the monster's
    range point in one hold, and lets go there."""
    center = None
    for _ in range(ingame.TRIES):
        center = _slider_center(bot, hwnd)
        if center:
            break
        bot.sleep(ingame.POLL)
    if center is None:
        raise Halt("Stopped: the Idle Range slider was not found (AFK Grind).")
    left = ingame.screen_point(hwnd, *SLIDER_LEFT)
    right = ingame.screen_point(hwnd, *target)
    bot.log(f"AFK Grind: setting the Idle Range (slider at x={center[0]:.0f}, y={center[1]:.0f}).")
    winutil.activate(hwnd)
    inputs.press_drag(bot, hwnd, center, (left, right))


def _monster_in_list(bot, hwnd, name):
    """One very quick look at the list: the rectangle of the monster's name, or None."""
    return ingame.find_word(ingame.read_words(bot, hwnd, LIST_AREA), name.lower())


def _select_monster(bot, hwnd, name):
    """Waits for the monster's name in the list and clicks it at once (no gliding), because the
    name goes away when the monster dies and comes back when it respawns. The auto battle has
    started when "Cancel" shows; when "Auto" shows instead, the click missed and it is repeated."""
    for attempt in range(1, START_ATTEMPTS + 1):
        began = time.monotonic()
        rect = None
        while rect is None:
            bot.checkpoint()
            rect = _monster_in_list(bot, hwnd, name)        # no sleep: read again right away
            if rect is None and time.monotonic() - began > MAX_LIST_WAIT:
                raise Halt(f"Stopped: {name} did not show in the monster list for {MAX_LIST_WAIT} s.")
        inputs.jump_click(bot, hwnd, (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
        bot.log(f"AFK Grind: {name} clicked in the list ({attempt}/{START_ATTEMPTS}).")
        for _ in range(4):                                   # the label changes a moment after the click
            bot.sleep(0.4)
            words = ingame.read_words(bot, hwnd, CANCEL_AREA)
            if ingame.find_word(words, "cancel"):
                bot.log("AFK Grind: the auto battle has started.", "OK")
                return
            if ingame.find_word(words, "auto"):
                break
        bot.log("AFK Grind: the auto battle did not start. Selecting the monster again.", "WARN")
    raise Halt(f"Stopped: the auto battle did not start after {START_ATTEMPTS} clicks on {name}.")


def _confirm_offline_mode(bot, hwnd):
    """Go Now may open "Offline Mode - Entering Offline Mode will return you to the login screen.
    Confirm?". When its title shows, Confirm is pressed. When nothing shows, the account is already
    logging out."""
    for look in range(1, CONFIRM_LOOKS + 1):
        bot.sleep(0.5)
        if ingame.find_word(ingame.read_words(bot, hwnd, CONFIRM_TITLE_AREA), "offline"):
            bot.log("AFK Grind: the Offline Mode pop-up is showing. Pressing Confirm.")
            ingame.click_fraction(bot, hwnd, CONFIRM_POINT, "Confirm")
            return
    bot.log("AFK Grind: no Offline Mode pop-up appeared.")


def run(bot, hwnd, monster):
    """The whole AFK Grind for one character. `monster` is the module of AfkGrind/<monster>.py."""
    ingame.require_assets(SLIDER_ICON)
    bot.log(f"AFK Grind: {monster.NAME}.")
    _open_monster_index(bot, hwnd)
    monster.select(bot, hwnd)

    _wait_until_arrived(bot, hwnd)

    ingame.click_fraction(bot, hwnd, AUTO_POINT, "Auto battle")
    ingame.wait_word(bot, hwnd, OFFLINE_AREA, "offline", "Auto battle settings")
    _set_idle_range(bot, hwnd, monster.IDLE_RANGE)
    _select_monster(bot, hwnd, monster.NAME)

    ingame.click_fraction(bot, hwnd, OFFLINE_TOGGLE, "Offline Idle")
    ingame.wait_word(bot, hwnd, COUNT_AREA, "count", "Offline Idle settings")
    ingame.click_fraction(bot, hwnd, GO_NOW, "Go Now")
    _confirm_offline_mode(bot, hwnd)
    bot.log(f"AFK Grind: Go Now clicked. The account logs out in {LOGOUT_WAIT} s.", "OK")
    bot.sleep(LOGOUT_WAIT)