"""Monster Extermination: opens Field Combat and switches on the Monster Extermination and
Healthy Combat boosts. Choosing the monster to hunt is not automated yet."""
import ingame
import steps

# ----- areas, as fractions of the game window: (left, top, right, bottom) -----
TITLE_AREA = (0.422, 0.207, 0.577, 0.246)          # "Field Combat"
MONSTER_BUTTON_AREA = (0.267, 0.708, 0.369, 0.753) # Monster Extermination button: "Unlock" or "Active"
HEALTHY_BUTTON_AREA = (0.640, 0.709, 0.724, 0.750) # Healthy Combat button: "Unlock" or "Active"

# ----- points, as fractions of the game window -----
ICON_POINT = (0.153, 0.073)        # Monster Extermination icon in the game world
MONSTER_UNLOCK = (0.320, 0.732)
HEALTHY_UNLOCK = (0.684, 0.732)
CLOSE_POINT = (0.900, 0.265)       # close button of the Field Combat window

CLOSE_WAIT = 1.0       # seconds after closing before the game world is checked
CLICK_HOLD_MS = 100    # how long a button is held down on each click
OPEN_TRIES = 3         # clicks on the icon before giving up
OPEN_LOOKS = 3         # looks for the Field Combat title after each click (about 0.5 s apart)
UNLOCK_TRIES = 3       # clicks on an Unlock button before giving up
UNLOCK_LOOKS = 4       # looks at the button after each click (about 0.5 s apart)


def _open_field_combat(bot, hwnd):
    """Clicks the Monster Extermination icon until the Field Combat window shows. The click is
    held a little longer, because the game sometimes ignores a quick one."""
    for attempt in range(1, OPEN_TRIES + 1):
        ingame.click_fraction(bot, hwnd, ICON_POINT, "Monster Extermination icon", hold_ms=CLICK_HOLD_MS)
        for look in range(1, OPEN_LOOKS + 1):
            if steps.has_text(bot, hwnd, TITLE_AREA, "fieldcombat"):
                return
            if look < OPEN_LOOKS:
                bot.sleep(ingame.POLL)
        bot.log(f"Monster Extermination: Field Combat did not open after click {attempt} of {OPEN_TRIES}.", "WARN")
    raise ingame.Halt("Stopped: the word 'fieldcombat' was not detected (Field Combat window) "
                      f"after {OPEN_TRIES} clicks on the icon.")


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


def _turn_on(bot, hwnd, area, point, what):
    """Switches one boost on. The button is clicked while it says Unlock and then watched for a
    few looks. When it still says Unlock, the game ignored the click (for example while the other
    boost was still switching on), so it is clicked again."""
    if _button_state(bot, hwnd, area, what) == "active":
        bot.log(f"Monster Extermination: {what} is already unlocked.")
        return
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
    ingame.begin(bot, hwnd, "Monster Extermination: opening Field Combat.")
    _open_field_combat(bot, hwnd)

    ingame.begin(bot, hwnd, "Monster Extermination: checking the boosts.")
    _turn_on(bot, hwnd, MONSTER_BUTTON_AREA, MONSTER_UNLOCK, "Monster Extermination")
    _turn_on(bot, hwnd, HEALTHY_BUTTON_AREA, HEALTHY_UNLOCK, "Healthy Combat")

    ingame.begin(bot, hwnd, "Monster Extermination: closing Field Combat.")
    ingame.click_fraction(bot, hwnd, CLOSE_POINT, "Close Field Combat")
    bot.sleep(CLOSE_WAIT)
    ingame.ensure_world(bot, hwnd)

    daily.monster = 1
    bot.log("Monster Extermination boosts are on. Choosing the monster is left to you.", "OK")