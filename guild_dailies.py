"""Guild Dailies: accepts the daily guild quests and waits for the character to finish them."""
import config
import math
import humanize
import ingame
from pathlib import Path

EVENT_LIST_AREA = (0.048, 0.281, 0.652, 0.765)   # the list of daily events
POPUP_AREA = (0.388, 0.206, 0.588, 0.315)        # title of the Guild Dailies info window
ATTEMPT_AREA = (0.19, 0.30, 0.45, 0.38)          # "Attempts:0/1" in the info window
TALK_KEY_AREA = (0.501, 0.517, 0.592, 0.591)     # where the "F" key hint appears next to Talk
TALK_KEY_ICON = Path(__file__).parent / "assets" / "talk_key.png"
ACCEPT_AREA = (0.689, 0.632, 0.899, 0.702)       # the Accept button
SHOP_AREA = (0.060, 0.051, 0.131, 0.100)         # title of the Shop window

GO = (0.499, 0.745)
TALK = (0.607, 0.556)
ACCEPT = (0.774, 0.674)
TELEPORT_WAIT = 10        # seconds for the character to arrive after pressing Go
LOOT_CHECK_EVERY = 10     # seconds between item pop-up checks while waiting
SETTLE_WAIT = 5           # seconds after the wait, for the game to finish returning the character
OPEN_ATTEMPTS = 3         # tries to open the info window (the game may close the Event window by itself)
INFO_LOOKS = 4            # looks for the info window after each click (about 0.5 s apart)
SHOP_LOOKS = 3            # looks for the Shop title (about 0.5 s apart) before deciding it is closed
SHOP_CLOSE_TRIES = 3      # Esc presses while the Shop is still showing
EXTRA_WAIT = 60           # seconds of extra waiting when the attempts still show 0/1
EXTRA_ROUNDS = 2          # extra checks before the bot stops
PUSH_ROUND = 2            # from this extra round on, the quest is pushed on from the Quest window
ACCEPT_SETTLE = 5         # seconds after Accept before the quest tracker is read
TRACKER_GUILD_AREA = (0.026, 0.208, 0.148, 0.229)    # "[Guild]Guild Daily(n/10)" in the quest tracker
GUILD_LOOKS = 3           # looks for "Guild" in the tracker (the first one and two more)
GUILD_LOOK_GAP = 2.0      # seconds between those looks
TALK_ROUNDS = 2           # times Talk and Accept are pressed before the Quest window is used
ENCOUNTER_LOOKS = 2       # tries to close a random Encounter pop-up before looking for the Talk prompt
QUEST_ICON = (0.042, 0.156)                          # quest icon in the tracker: opens the Quest window
QUEST_DAILY_TAB_AREA = (0.026, 0.383, 0.097, 0.429)  # "Daily" tab label of the Quest window
DAILY_TAB = (0.061, 0.407)
DAILY_TITLE_AREA = (0.475, 0.254, 0.530, 0.290)      # "Guild" of the quest title once the Daily tab is open
DAILY_PROGRESS_AREA = (0.474, 0.249, 0.641, 0.294)   # "Guild Daily(5/10)"
QUEST_GO = (0.717, 0.810)
QUEST_CLICKS = 3          # clicks on a Quest window control before the bot stops
QUEST_LOOKS = 6           # looks (0.5 s apart) after each click


def _shop_showing(bot, hwnd):
    for look in range(1, SHOP_LOOKS + 1):
        if ingame.find_word(ingame.read_words(bot, hwnd, SHOP_AREA), "shop"):
            return True
        if look < SHOP_LOOKS:
            bot.sleep(ingame.POLL)
    return False


def _close_shop(bot, hwnd):
    """The Shop window is sometimes left open after the quests. Closes it and checks that it is gone."""
    for attempt in range(1, SHOP_CLOSE_TRIES + 1):
        if not _shop_showing(bot, hwnd):
            return
        bot.log(f"The Shop window is open. Closing it ({attempt}/{SHOP_CLOSE_TRIES}).")
        ingame.press_esc(bot, hwnd)
        bot.sleep(0.8)
    if _shop_showing(bot, hwnd):
        raise ingame.Halt("Stopped: the Shop window could not be closed.")


def _info_window_showing(bot, hwnd):
    """True when the title of the Guild Dailies info window shows within INFO_LOOKS looks."""
    for look in range(1, INFO_LOOKS + 1):
        if ingame.find_word(ingame.read_words(bot, hwnd, POPUP_AREA), "guild"):
            return True
        if look < INFO_LOOKS:
            bot.sleep(ingame.POLL)
    return False


def _open_and_read(bot, hwnd):
    """Opens the Guild Dailies info window and returns its attempts as (done, total).
    The game can close the Event window by itself when the quests finish, so opening is retried."""
    for attempt in range(1, OPEN_ATTEMPTS + 1):
        if attempt == 1:
            ingame.begin(bot, hwnd, "Guild Dailies: opening the Event window.")
        else:
            ingame.begin(bot, hwnd, f"Guild Dailies: the info window did not open. Trying again ({attempt}/{OPEN_ATTEMPTS}).")
        _close_shop(bot, hwnd)

        # On a retry the Event list may still be open. The icon would close it, so look first. A
        # wrong activity's info window can be open over it (the list moved before the click): it is
        # closed, so the list can be read.
        word = None
        if attempt > 1:
            if ingame.info_popup_open(bot, hwnd):
                bot.log("Another info window is open. Closing it.", "WARN")
                ingame.press_esc(bot, hwnd)
                bot.sleep(0.8)
            word = ingame.find_word(ingame.read_words(bot, hwnd, EVENT_LIST_AREA), "guild")
        if word is None:
            word = ingame.open_event_item(bot, hwnd, EVENT_LIST_AREA, "guild",
                                          "Guild Dailies: looking for it in the Event list.")
        ingame.click_word(bot, hwnd, word, "Guild Dailies")

        ingame.begin(bot, hwnd, "Guild Dailies: checking the info window.")
        if _info_window_showing(bot, hwnd):
            break
    else:
        raise ingame.Halt(f"Stopped: the Guild Dailies info window did not open after {OPEN_ATTEMPTS} tries.")

    try:
        done, total = ingame.wait_ratio(bot, hwnd, ATTEMPT_AREA, "Guild Dailies attempts")
    except ingame.Halt:
        if not _shop_showing(bot, hwnd):
            raise
        bot.log("The Shop window is covering the info window. Closing it and reading again.", "WARN")
        _close_shop(bot, hwnd)
        done, total = ingame.wait_ratio(bot, hwnd, ATTEMPT_AREA, "Guild Dailies attempts")
    bot.log(f"Guild Dailies attempts: {done}/{total}.")
    return done, total


def _finish(bot, hwnd, daily):
    # The info window is closed and the Event window is kept open for the next activity.
    ingame.back_to_event(bot, hwnd, popup=(POPUP_AREA, "guild"))
    daily.guild = 1
    bot.log("Guild Dailies done.", "OK")


def _wait_for_quests(bot, hwnd, total=None):
    """Waits while the character plays the quests by itself, closing item pop-ups on the way
    and returning the character to the save point if it dies."""
    total = config.guild_dailies_wait_seconds() if total is None else total
    bot.log(f"Guild Dailies: waiting {total} seconds for the quests to finish.")
    waited = last_report = 0
    while waited < total:
        step = min(LOOT_CHECK_EVERY, total - waited)
        bot.sleep(step)
        waited += step
        if waited < total:
            ingame.clear_loot(bot, hwnd)
            ingame.revive_if_dead(bot, hwnd)
            if waited - last_report >= 60:
                last_report = waited
                bot.log(f"Guild Dailies: {total - waited} seconds left.")


def _click_and_verify(bot, hwnd, point, what, area, word):
    """Clicks a point of the Quest window and checks that `word` shows in `area`.
    Clicks again when it does not show, and stops the bot after QUEST_CLICKS clicks."""
    for attempt in range(1, QUEST_CLICKS + 1):
        ingame.click_fraction(bot, hwnd, point, what, hold_ms=ingame.GO_HOLD_MS)
        for _ in range(QUEST_LOOKS):
            bot.sleep(ingame.POLL)
            if ingame.find_word(ingame.read_words(bot, hwnd, area), word):
                return
            ingame.clear_loot(bot, hwnd)
        if attempt < QUEST_CLICKS:
            bot.log(f"{what}: '{word}' is not showing yet. Clicking again ({attempt}/{QUEST_CLICKS - 1}).", "WARN")
    raise ingame.Halt(f"Stopped: '{word}' was not detected after clicking {what}.")


def _resume_taken_quest(bot, hwnd):
    """The guild quest was already taken and is unfinished, so Accept did not start it. Opens the
    Quest window, reads the progress of the Guild Daily and presses Go to continue it.
    Returns the seconds still to wait, in proportion to the part of the quest that is left."""
    ingame.begin(bot, hwnd, "Guild Dailies: opening the Quest window.")
    _click_and_verify(bot, hwnd, QUEST_ICON, "Quest icon", QUEST_DAILY_TAB_AREA, "daily")
    _click_and_verify(bot, hwnd, DAILY_TAB, "Daily tab", DAILY_TITLE_AREA, "guild")
    done, total = ingame.wait_ratio(bot, hwnd, DAILY_PROGRESS_AREA, "Guild Daily progress",
                                    accept=lambda d, t: t > 0 and d <= t)
    full = config.guild_dailies_wait_seconds()
    left = math.ceil(full * (total - done) / total)
    bot.log(f"Guild Daily progress: {done}/{total}. Waiting {left} of {full} seconds.")
    if done >= total:
        ingame.leave_windows(bot, hwnd)
        return 0
    ingame.press_go(bot, hwnd, QUEST_GO, DAILY_TITLE_AREA, "guild", "Go (Quest window)")
    return left


def _guild_quest_showing(bot, hwnd):
    """True when the word "Guild" shows in the quest tracker within GUILD_LOOKS looks, which means the
    guild quest was started. The first look comes ACCEPT_SETTLE seconds after Accept, and the game
    may lag, so it is looked for again a couple of times."""
    for look in range(1, GUILD_LOOKS + 1):
        if ingame.find_word(ingame.read_words(bot, hwnd, TRACKER_GUILD_AREA), "guild"):
            return True
        if look < GUILD_LOOKS:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(GUILD_LOOK_GAP)
    return False


def _close_encounter_popup(bot, hwnd):
    """A random "Encounter" quest can pop up in the middle of the screen (for example "Express
    Delivery") and cover the Talk prompt. Its X is closed, so the guild NPC can be reached.
    Looks up to ENCOUNTER_LOOKS times, because a second pop-up may follow the first."""
    for _ in range(ENCOUNTER_LOOKS):
        if not ingame.close_stray_popup(bot, hwnd):
            return
        bot.log("Guild Dailies: a pop-up was covering the screen. Closed it.", "WARN")


def _talk_and_accept(bot, hwnd):
    """One round at the guild NPC: waits for the Talk prompt (one step forward with W when it is
    not showing), clicks Talk and then Accept."""
    ingame.begin(bot, hwnd, "Guild Dailies: looking for the Talk prompt.")
    _close_encounter_popup(bot, hwnd)
    if not ingame.look_image(bot, hwnd, TALK_KEY_AREA, TALK_KEY_ICON):
        # The character is not close enough to the NPC yet: one step forward, then look again.
        bot.log("Guild Dailies: the Talk prompt is not showing. Moving forward with W.")
        ingame.move_forward(bot, hwnd)
        bot.sleep(0.5)
        _close_encounter_popup(bot, hwnd)
    ingame.wait_image(bot, hwnd, TALK_KEY_AREA, TALK_KEY_ICON, "Talk key hint")
    # A random wait of 0 to 5 s, with camera and zoom but no walking (the Talk prompt would go away).
    humanize.pause_with_camera(bot, hwnd, "Guild Dailies")
    ingame.click_fraction(bot, hwnd, TALK, "Talk")

    ingame.begin(bot, hwnd, "Guild Dailies: looking for the Accept button.")
    ingame.wait_word(bot, hwnd, ACCEPT_AREA, "accept", "Accept button")
    ingame.press_go(bot, hwnd, ACCEPT, ACCEPT_AREA, "accept", "Accept")


def run(bot, hwnd, daily):
    ingame.require_assets(TALK_KEY_ICON)

    done, total = _open_and_read(bot, hwnd)
    if done >= total:
        _finish(bot, hwnd, daily)
        return

    ingame.begin(bot, hwnd, "Guild Dailies: pressing Go.")
    ingame.press_go(bot, hwnd, GO, POPUP_AREA, "guild", "Go")
    bot.sleep(TELEPORT_WAIT)

    # After Accept the quest shows in the tracker as "[Guild]Guild Daily". The Talk prompt cannot be
    # trusted for this: the game may lag, or the character may walk past another NPC.
    started = False
    for talk_round in range(1, TALK_ROUNDS + 1):
        if talk_round > 1 and not ingame.look_image(bot, hwnd, TALK_KEY_AREA, TALK_KEY_ICON):
            break   # nothing to talk to: the Quest window tells what is going on
        _talk_and_accept(bot, hwnd)
        bot.sleep(ACCEPT_SETTLE)
        if _guild_quest_showing(bot, hwnd):
            bot.log("Guild Dailies: the guild quest is in the tracker, so it has started.")
            started = True
            break
        bot.log(f"Guild Dailies: 'Guild' is not in the tracker after round {talk_round} of {TALK_ROUNDS}.", "WARN")

    wait = None
    if not started:
        bot.log("Guild Dailies: the quest is not in the tracker. Checking the Quest window for a running "
                "guild quest.", "WARN")
        wait = _resume_taken_quest(bot, hwnd)

    _wait_for_quests(bot, hwnd, wait)

    # Let the game finish returning the character, then clear anything it left on the screen.
    bot.sleep(SETTLE_WAIT)
    ingame.begin(bot, hwnd, "Guild Dailies: checking for a left-open Shop window.")
    _close_shop(bot, hwnd)
    ingame.ensure_world(bot, hwnd)

    done, total = _open_and_read(bot, hwnd)
    for extra in range(1, EXTRA_ROUNDS + 1):
        if done >= total:
            break
        bot.log(f"Guild Dailies: still {done}/{total}. Waiting {EXTRA_WAIT} more seconds "
                f"({extra}/{EXTRA_ROUNDS}).", "WARN")
        ingame.leave_windows(bot, hwnd)    # the Event window is still open and hides the Event icon
        if extra >= PUSH_ROUND:
            # The character may have stopped in the middle of the quest. Go in the Quest window
            # sends it on again, and the wait follows the progress that is left.
            bot.log("Guild Dailies: the character may have stopped. Pushing the quest on from the Quest window.", "WARN")
            _wait_for_quests(bot, hwnd, max(_resume_taken_quest(bot, hwnd), 0))
        else:
            _wait_for_quests(bot, hwnd, EXTRA_WAIT)
        _close_shop(bot, hwnd)
        done, total = _open_and_read(bot, hwnd)
    if done >= total:
        _finish(bot, hwnd, daily)
        return
    raise ingame.Halt("Stopped: the Guild Dailies still show "
                      f"{done}/{total} after waiting. The quests may need more time (see GUILD_DAILIES_WAIT_SECONDS in config.ini).")