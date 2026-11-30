"""Activity Reward: claims the final Activity gift in the Event window once the Activity bar is full."""
import ingame
import reward_retrieval
import steps

# ----- areas, as fractions of the game window: (left, top, right, bottom) -----
ACTIVITY_AREA = (0.070, 0.852, 0.111, 0.879)      # the Activity total, "100" when everything is done
CLAIMED_AREA = (0.835, 0.797, 0.881, 0.859)       # the last gift, which shows a check mark once claimed

# ----- points, as fractions of the game window -----
CLAIM_POINT = (0.858, 0.827)       # the last (100) gift

CLAIMED_ICON = steps.ASSETS / "activity_claimed.png"
LOOKS = 3              # looks before a marker or the "100" counts as missing
LOOT_WAIT = 1.0        # seconds for a reward pop-up to appear after the Congrats window closes


def _claimed(bot, hwnd):
    """Looks for the check mark on the last gift, a few times. Returns (found, best score)."""
    score = 0.0
    for look in range(1, LOOKS + 1):
        found, score = steps.look(bot, hwnd, CLAIMED_AREA, CLAIMED_ICON)
        if found:
            return True, score
        if look < LOOKS:
            bot.sleep(ingame.POLL)
    return False, score


def run(bot, hwnd, daily):
    """Returns True when the Activity reward is claimed (now or earlier), False when it cannot be
    claimed yet because the Activity total is below 100."""
    steps.need_assets(CLAIMED_ICON.name)

    ingame.begin(bot, hwnd, "Activity: opening the Event window.")
    ingame.click_fraction(bot, hwnd, ingame.EVENT_ICON, "Event icon")
    steps.wait_text(bot, hwnd, reward_retrieval.EVENT_TITLE_AREA, "event", "Event window")

    ingame.begin(bot, hwnd, "Activity: checking the Activity total.")
    full = False
    for look in range(1, LOOKS + 1):
        if steps.has_text(bot, hwnd, ACTIVITY_AREA, "100"):
            full = True
            break
        if look < LOOKS:
            bot.sleep(ingame.POLL)
    if not full:
        bot.log("Activity: the total is not 100 yet, so the reward cannot be claimed.", "WARN")
        ingame.leave_windows(bot, hwnd)
        return False

    claimed, score = _claimed(bot, hwnd)
    if claimed:
        bot.log(f"Activity: the reward was already claimed (marker score {score:.2f}).")
    else:
        bot.log(f"Activity: the reward is waiting (marker score {score:.2f}). Claiming.")
        ingame.begin(bot, hwnd, "Activity: claiming the reward.")
        ingame.click_fraction(bot, hwnd, CLAIM_POINT, "Activity reward")
        steps.wait_text(bot, hwnd, reward_retrieval.CONGRATS_AREA, "congrats", "Congrats window")
        ingame.click_fraction(bot, hwnd, reward_retrieval.CONGRATS_CLOSE, "Close the Congrats window")
        bot.sleep(LOOT_WAIT)
        ingame.clear_loot(bot, hwnd)       # a reward pop-up may follow

        # The marker must show now, otherwise the claim did not go through.
        ingame.begin(bot, hwnd, "Activity: checking that the reward is claimed.")
        steps.wait_icon(bot, hwnd, CLAIMED_AREA, CLAIMED_ICON, "claimed Activity reward")

    ingame.leave_windows(bot, hwnd)
    daily.activity = 1
    bot.log("Activity reward claimed.", "OK")
    return True