"""Check and Read Mails: claims the System and Guild mails and frees mail space when it runs low."""
import ingame
import steps

# ----- areas, as fractions of the game window: (left, top, right, bottom) -----
MAIL_TITLE_AREA = (0.175, 0.163, 0.234, 0.207)     # "Mail"
FRIENDS_AREA = (0.172, 0.110, 0.234, 0.142)        # "Friends" of the Friends window
CHAT_BACK_AREA = (0.052, 0.049, 0.102, 0.084)      # "Back" of the Chat window
SYSTEM_BADGE_AREA = (0.204, 0.252, 0.231, 0.285)   # red "!" on the System tab
GUILD_BADGE_AREA = (0.299, 0.261, 0.327, 0.288)    # red "!" on the Guild tab
COUNTER_AREA = (0.205, 0.721, 0.274, 0.749)        # "158/200"
CLAIM_ALL_AREA = (0.240, 0.752, 0.350, 0.805)      # "Claim All" button, only the Mail window has it
SYSTEM_TAB_AREA = (0.125, 0.258, 0.200, 0.305)     # "System" tab of the Mail window

# ----- points, as fractions of the game window -----
CHAT_MAIL_ICON = (0.019, 0.876)    # Chat and Mail icon, first of the icons at the bottom left
GUILD_TAB = (0.287, 0.284)
CLAIM_ALL = (0.295, 0.777)
DELETE_READ = (0.183, 0.775)
MAIL_CLOSE = (0.907, 0.185)
HIDE_FRIENDS = (0.462, 0.515)
HIDE_CHAT = (0.461, 0.516)

MAIL_BADGE = steps.ASSETS / "mail_badge.png"
MIN_SPACE = 10         # mails are deleted when this many places or fewer are free
CLAIM_WAIT = 1.0       # seconds after Claim All for the reward pop-up
DELETE_WAIT = 1.0      # seconds after Delete Read
FRIENDS_LOOKS = 3      # looks for the Friends window after the Mail window is closed
OPEN_TRIES = 5         # clicks on the Chat and Mail icon before giving up
OPEN_HOLD_MS = 100     # how long the icon is held down on each click
OPEN_LOOKS = 3         # looks for the window after each click (about 0.5 s apart)
CLAIM_ROUNDS = 3       # Claim All presses for one tab before its marker must be gone
CLOSE_ROUNDS = 4       # tries to close the Mail, Friends, Chat or social window before the check fails

RECENT_AREA = (0.055, 0.040, 0.140, 0.080)         # "Recent" tab of the social window
SOCIAL_MAIL_BUTTON = (0.026, 0.938)                # envelope at the bottom left of the social window


def _window_showing(bot, hwnd, looks):
    """The window the Chat and Mail icon opened: "mail", "friends", "chat" or "recent", or None
    when none shows within the given number of looks. The Mail window is checked first, because
    the Friends window can be seen dimmed behind it."""
    # The Mail window is also recognised by its Claim All button and its System tab. A scrolling
    # announcement can cover the "Mail" title, and the window would be taken for the Friends window
    # behind it. Its buttons are not covered by it.
    checks = (("mail", MAIL_TITLE_AREA, "mail"), ("mail", CLAIM_ALL_AREA, "claim"),
              ("mail", SYSTEM_TAB_AREA, "system"), ("friends", FRIENDS_AREA, "friends"),
              ("chat", CHAT_BACK_AREA, "back"), ("recent", RECENT_AREA, "recent"))
    for look in range(1, looks + 1):
        for name, area, target in checks:
            if steps.has_text(bot, hwnd, area, target):
                return name
        if look < looks:
            ingame.clear_loot(bot, hwnd)
            bot.sleep(ingame.POLL)
    return None


def _open_window(bot, hwnd):
    """Presses the Chat and Mail icon until one of its windows opens. The game sometimes ignores
    a quick click, so the icon is held a little longer and pressed again when nothing opened."""
    for attempt in range(1, OPEN_TRIES + 1):
        if attempt == 1:
            ingame.begin(bot, hwnd, "Mail: clicking the Chat and Mail icon.")
        else:
            ingame.clear_loot(bot, hwnd)
        ingame.click_fraction(bot, hwnd, CHAT_MAIL_ICON, "Chat and Mail icon", hold_ms=OPEN_HOLD_MS)
        window = _window_showing(bot, hwnd, OPEN_LOOKS)
        if window:
            return window
        bot.log(f"Mail: no window opened after click {attempt} of {OPEN_TRIES}.", "WARN")
    raise ingame.Halt("Stopped: no Mail, Friends, Chat or Recent window was detected after the Chat and Mail icon was clicked.")


def _check_space(bot, hwnd, name):
    """Reads the mail counter and presses Delete Read when MIN_SPACE places or fewer are free."""
    counter = steps.try_ratio(bot, hwnd, COUNTER_AREA)
    if counter is None:
        bot.log(f"Mail ({name}): the mail counter could not be read.", "WARN")
        return
    count, total = counter
    bot.log(f"Mail ({name}): {count}/{total} mails.")
    if total - count > MIN_SPACE:
        return
    bot.log(f"Mail ({name}): the mailbox is almost full. Deleting the read mails.", "WARN")
    ingame.click_fraction(bot, hwnd, DELETE_READ, "Delete Read")
    bot.sleep(DELETE_WAIT)
    ingame.clear_loot(bot, hwnd)
    counter = steps.try_ratio(bot, hwnd, COUNTER_AREA)
    if counter is None:
        bot.log(f"Mail ({name}): the counter could not be read after deleting.", "WARN")
    elif counter[1] - counter[0] > MIN_SPACE:
        bot.log(f"Mail ({name}): now {counter[0]}/{counter[1]} mails.")
    else:
        bot.log(f"Mail ({name}): still {counter[0]}/{counter[1]} mails after deleting.", "WARN")


def _claim(bot, hwnd, name, badge_area, tab_point):
    """Claims the mails of one tab while its red marker shows. The tab counts as done only when the
    marker is gone, so a click that was too quick is pressed again."""
    ingame.begin(bot, hwnd, f"Mail: checking the {name} mails.")
    for round_number in range(1, CLAIM_ROUNDS + 1):
        found, score = steps.look(bot, hwnd, badge_area, MAIL_BADGE)
        if not found:
            if round_number == 1:
                bot.log(f"Mail ({name}): no unread mails (best score {score:.2f}).")
            else:
                bot.log(f"Mail ({name}): the unread marker is gone.")
            break
        bot.log(f"Mail ({name}): unread mails (marker score {score:.2f}). Claiming"
                + ("." if round_number == 1 else f" again ({round_number}/{CLAIM_ROUNDS})."))
        if tab_point:
            ingame.click_fraction(bot, hwnd, tab_point, f"{name} tab")
            bot.sleep(0.5)
        ingame.click_fraction(bot, hwnd, CLAIM_ALL, "Claim All")
        bot.sleep(CLAIM_WAIT)
        ingame.clear_loot(bot, hwnd)    # a reward pop-up may appear
        bot.sleep(0.5)
    else:
        found, score = steps.look(bot, hwnd, badge_area, MAIL_BADGE)
        if found:
            raise ingame.Halt(f"Stopped: the unread marker of the {name} mails is still showing "
                              f"after {CLAIM_ROUNDS} presses of Claim All.")
    _check_space(bot, hwnd, name)


def _close_mail(bot, hwnd):
    """Closes the Mail window. The Friends or social window behind it may show next."""
    ingame.begin(bot, hwnd, "Mail: closing the window.")
    ingame.click_fraction(bot, hwnd, MAIL_CLOSE, "Close the mail window")
    bot.sleep(0.8)
    for look in range(1, FRIENDS_LOOKS + 1):
        if steps.has_text(bot, hwnd, FRIENDS_AREA, "friends") or steps.has_text(bot, hwnd, RECENT_AREA, "recent"):
            ingame.click_fraction(bot, hwnd, HIDE_FRIENDS, "Hide the Friends window")
            bot.sleep(1.0)
            break
        if look < FRIENDS_LOOKS:
            bot.sleep(ingame.POLL)
    ingame.ensure_world(bot, hwnd)


def _mail_windows_open(bot, hwnd):
    """The name of a mail-related window that is still showing ("mail", "friends", "chat" or
    "recent"), or None when the game world is clear of them."""
    return _window_showing(bot, hwnd, 2)


def _verify_closed(bot, hwnd):
    """Check and read mails counts as done only when none of its windows is left on screen. Each
    window that is still there is closed again with its own button. The check fails when one will
    not close, so the activity is not marked as done."""
    for attempt in range(1, CLOSE_ROUNDS + 1):
        window = _mail_windows_open(bot, hwnd)
        if window is None:
            return
        bot.log(f"Mail: the {window} window is still open. Closing it ({attempt}/{CLOSE_ROUNDS}).", "WARN")
        ingame.clear_loot(bot, hwnd)
        if window == "mail":
            ingame.click_fraction(bot, hwnd, MAIL_CLOSE, "Close the mail window")
        elif window == "chat":
            ingame.click_fraction(bot, hwnd, HIDE_CHAT, "Hide the Chat window")
        else:
            ingame.click_fraction(bot, hwnd, HIDE_FRIENDS, "Hide the Friends window")
        bot.sleep(1.0)
    raise ingame.Halt("Stopped: a Mail, Friends, Chat or social window would not close.")


def _mail_from_social(bot, hwnd):
    """The social window (Recent / Contacts) opened instead of Mail. Its envelope button leads to
    the Mail window. Returns "mail" when the Mail window opened, otherwise "recent"."""
    ingame.begin(bot, hwnd, "Mail: the social window opened. Pressing its mail button.")
    ingame.click_fraction(bot, hwnd, SOCIAL_MAIL_BUTTON, "Mail button", hold_ms=OPEN_HOLD_MS)
    bot.sleep(0.8)
    if _window_showing(bot, hwnd, 3) == "mail":
        return "mail"
    bot.log("Mail: the mail button did not open the Mail window.", "WARN")
    return "recent"


def run(bot, hwnd, daily):
    steps.need_assets(MAIL_BADGE.name)

    window = _open_window(bot, hwnd)
    bot.log(f"Mail: the {window} window opened.")

    if window == "recent":
        window = _mail_from_social(bot, hwnd)    # "mail" when its envelope opened the Mail window

    if window == "mail":
        _claim(bot, hwnd, "System", SYSTEM_BADGE_AREA, None)
        _claim(bot, hwnd, "Guild", GUILD_BADGE_AREA, GUILD_TAB)
        _close_mail(bot, hwnd)
    elif window in ("friends", "recent"):
        # No new mails: the Friends or social window stays open.
        ingame.click_fraction(bot, hwnd, HIDE_FRIENDS, "Hide the Friends window")
        bot.sleep(1.0)
        ingame.ensure_world(bot, hwnd)
    else:
        # The Chat window opens when the mails were already read.
        ingame.click_fraction(bot, hwnd, HIDE_CHAT, "Hide the Chat window")
        bot.sleep(1.0)
        ingame.ensure_world(bot, hwnd)

    _verify_closed(bot, hwnd)
    daily.mail = 1
    bot.log("Check and read mails done.", "OK")