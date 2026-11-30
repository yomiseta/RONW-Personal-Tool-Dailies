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


def _switch_on(bot, hwnd, area, point, what):
    """Clicks the button when it still says Unlock, and returns True when a click was made."""
    if _button_state(bot, hwnd, area, what) == "active":
        bot.log(f"Monster Extermination: {what} is already unlocked.")
        return False
    ingame.click_fraction(bot, hwnd, point, f"Unlock {what}")
    return True


def _confirm_on(bot, hwnd, area, what):
    """After a click, waits until the button no longer says Unlock."""
    for attempt in range(1, ingame.TRIES + 1):
        if not steps.has_text(bot, hwnd, area, "unlock"):
            bot.log(f"Monster Extermination: {what} is unlocked.")
            return
        if attempt < ingame.TRIES:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    raise ingame.Halt(f"Stopped: the {what} button still says 'Unlock' after {ingame.TRIES} tries.")


def run(bot, hwnd, daily):
    ingame.begin(bot, hwnd, "Monster Extermination: opening Field Combat.")
    ingame.click_fraction(bot, hwnd, ICON_POINT, "Monster Extermination icon")
    steps.wait_text(bot, hwnd, TITLE_AREA, "fieldcombat", "Field Combat window")

    ingame.begin(bot, hwnd, "Monster Extermination: checking the boosts.")
    clicked_monster = _switch_on(bot, hwnd, MONSTER_BUTTON_AREA, MONSTER_UNLOCK, "Monster Extermination")
    clicked_healthy = _switch_on(bot, hwnd, HEALTHY_BUTTON_AREA, HEALTHY_UNLOCK, "Healthy Combat")

    # Both buttons are read again, so the window is only closed once the boosts are really on.
    if clicked_monster:
        _confirm_on(bot, hwnd, MONSTER_BUTTON_AREA, "Monster Extermination")
    if clicked_healthy:
        _confirm_on(bot, hwnd, HEALTHY_BUTTON_AREA, "Healthy Combat")

    ingame.begin(bot, hwnd, "Monster Extermination: closing Field Combat.")
    ingame.click_fraction(bot, hwnd, CLOSE_POINT, "Close Field Combat")
    bot.sleep(CLOSE_WAIT)
    ingame.ensure_world(bot, hwnd)

    daily.monster = 1
    bot.log("Monster Extermination boosts are on. Choosing the monster is left to you.", "OK")