"""Monster Extermination: opens Field Combat from the Event window and switches on the Monster
Extermination and Healthy Combat boosts. Choosing the monster to hunt is not automated yet."""
import ingame
import steps

# ----- areas, as fractions of the game window: (left, top, right, bottom) -----
EVENT_LIST_AREA = (0.048, 0.281, 0.652, 0.765)     # the list of daily events
POPUP_AREA = (0.388, 0.235, 0.474, 0.276)          # "Monster" in the title of the Go window
TITLE_AREA = (0.422, 0.207, 0.577, 0.246)          # "Field Combat"
MONSTER_BUTTON_AREA = (0.267, 0.708, 0.369, 0.753) # Monster Extermination button: "Unlock" or "Active"
HEALTHY_BUTTON_AREA = (0.640, 0.709, 0.724, 0.750) # Healthy Combat button: "Unlock" or "Active"
MONSTER_POINTS_AREA = (0.212, 0.540, 0.467, 0.570) # points bar right of "Left:", for example 600/600
HEALTHY_POINTS_AREA = (0.576, 0.540, 0.831, 0.570) # points bar right of "Left:", for example 3000/3000

# ----- points, as fractions of the game window -----
GO = (0.499, 0.744)                # Go in the Monster Extermination window
MONSTER_UNLOCK = (0.320, 0.732)
HEALTHY_UNLOCK = (0.684, 0.732)

CLICK_HOLD_MS = 100    # how long a button is held down on each click
UNLOCK_TRIES = 3       # clicks on an Unlock button before giving up
UNLOCK_LOOKS = 4       # looks at the button after each click (about 0.5 s apart)


def _wait_field_combat(bot, hwnd):
    """Waits for the "Field Combat" title, read every half second, up to 10 times. The title is two
    words, so it is read the same way as before: with the spaces ignored."""
    for attempt in range(1, ingame.TRIES + 1):
        if steps.has_text(bot, hwnd, TITLE_AREA, "fieldcombat"):
            return
        if attempt < ingame.TRIES:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    raise ingame.Halt("Stopped: the word 'fieldcombat' was not detected (Field Combat window) "
                      f"after {ingame.TRIES} tries.")


def _open_field_combat(bot, hwnd):
    """From the Event window: clicks "Monster Extermination" in the Event list, checks its Go window
    and presses Go, which opens Field Combat. The "Points Left" of that window is a game bug and is
    ignored; the points that count are read in Field Combat itself."""
    word = ingame.open_event_item(bot, hwnd, EVENT_LIST_AREA, "monster",
                                  "Monster Extermination: looking for it in the Event list.")
    ingame.click_word(bot, hwnd, word, "Monster Extermination")

    ingame.begin(bot, hwnd, "Monster Extermination: checking the Go window.")
    ingame.wait_word(bot, hwnd, POPUP_AREA, "monster", "Monster Extermination Go window")
    ingame.press_go(bot, hwnd, GO, POPUP_AREA, "monster", "Go")
    _wait_field_combat(bot, hwnd)


def _button_state(bot, hwnd, area, what):
    """Reads one button every half second, up to 10 times: "unlock" when it can still be unlocked,
    "active" when it is already on. Stops the bot when neither word is ever read."""
    for attempt in range(1, ingame.TRIES + 1):
        if steps.has_text(bot, hwnd, area, "unlock"):
            return "unlock"
        if steps.has_text(bot, hwnd, area, "active"):
            return "active"
        if attempt < ingame.TRIES:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    raise ingame.Halt(f"Stopped: neither 'Unlock' nor 'Active' was detected on the {what} button "
                      f"after {ingame.TRIES} tries.")


def _turn_on(bot, hwnd, area, point, points_area, what):
    """Switches one boost on. The button is clicked while it says Unlock and then watched for a
    few looks. When it still says Unlock, the game ignored the click (for example while the other
    boost was still switching on), so it is clicked again.
    Before the first click the points bar is read (for example 600/600). With no points left
    (0/600) the boost cannot be switched on any more, so Unlock is not clicked."""
    if _button_state(bot, hwnd, area, what) == "active":
        bot.log(f"Monster Extermination: {what} is already unlocked.")
        return
    left, total = ingame.wait_ratio(bot, hwnd, points_area, f"{what} points")
    if left < 1:
        bot.log(f"Monster Extermination: {what} has no points left ({left}/{total}). Unlock is not clicked.", "WARN")
        return
    bot.log(f"Monster Extermination: {what} has {left}/{total} points left.")
    for attempt in range(1, UNLOCK_TRIES + 1):
        ingame.click_fraction(bot, hwnd, point, f"Unlock {what}", hold_ms=CLICK_HOLD_MS)
        for look in range(1, UNLOCK_LOOKS + 1):
            bot.sleep(ingame.POLL)
            if not steps.has_text(bot, hwnd, area, "unlock"):
                bot.log(f"Monster Extermination: {what} is unlocked.")
                return
            ingame.clear_loot(bot, hwnd)
        bot.log(f"Monster Extermination: {what} still says Unlock after click {attempt} of {UNLOCK_TRIES}.", "WARN")
    raise ingame.Halt(f"Stopped: the {what} button still says 'Unlock' after {UNLOCK_TRIES} clicks.")


def run(bot, hwnd, daily):
    _open_field_combat(bot, hwnd)

    ingame.begin(bot, hwnd, "Monster Extermination: checking the boosts.")
    _turn_on(bot, hwnd, MONSTER_BUTTON_AREA, MONSTER_UNLOCK, MONSTER_POINTS_AREA, "Monster Extermination")
    _turn_on(bot, hwnd, HEALTHY_BUTTON_AREA, HEALTHY_UNLOCK, HEALTHY_POINTS_AREA, "Healthy Combat")

    # Nothing is closed: this is the last activity, and the game is closed for the next account.
    daily.monster = 1
    bot.log("Monster Extermination boosts checked. Choosing the monster is left to you.", "OK")