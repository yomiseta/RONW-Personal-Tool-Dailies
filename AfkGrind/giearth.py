"""Giearth (Lv. 45). Its Kill Location list shows Abandoned Mine 2F, Ant Hell 1F and Ant Hell 2F;
MAP_POINT is the map that is clicked to walk to."""
import ingame
import inputs

NAME = "Giearth"

# ----- the monster-specific part of the Monster Index -----
SEARCH_ICON = (0.497, 0.240)             # the magnifier beside the search box
MONSTER_ICON = (0.103, 0.539)            # the Giearth entry in the result list
MONSTER_NAME_AREA = (0.701, 0.531, 0.760, 0.557)   # "Giearth" on its page
KILL_TAB = (0.733, 0.616)                # "Kill Location" tab
LOCATION_AREA = (0.606, 0.657, 0.680, 0.684)       # "Location" on that tab
MAP_POINT = (0.836, 0.703)               # the map to walk to

# Where the Idle Range slider of the auto battle settings is set for this monster.
IDLE_RANGE = (0.751, 0.908)

SEARCH_TEXT = "Gie"


def select(bot, hwnd):
    """Runs from the clicked search box: types the name, opens the monster page and its Kill
    Location, and clicks the map. The character then teleports and starts walking."""
    inputs.press_ctrl_a(bot)                  # clears an old search first
    bot.sleep(0.2)
    inputs.type_text(bot, SEARCH_TEXT)
    bot.sleep(0.5)
    ingame.click_fraction(bot, hwnd, SEARCH_ICON, "Search")
    bot.sleep(1.0)
    ingame.click_fraction(bot, hwnd, MONSTER_ICON, "Giearth entry")
    ingame.wait_word(bot, hwnd, MONSTER_NAME_AREA, "giearth", "Giearth page")
    ingame.click_fraction(bot, hwnd, KILL_TAB, "Kill Location tab")
    ingame.wait_word(bot, hwnd, LOCATION_AREA, "location", "Kill Location list")
    ingame.click_fraction(bot, hwnd, MAP_POINT, "Giearth map")
