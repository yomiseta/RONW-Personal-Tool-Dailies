"""Reading and writing Accounts.ini, and the saved choice of which accounts are automated.

File layout, one numbered section per account, the first section being the first in line:

    [1]
    Account=NAME
    Password=SECRET

The file keeps the encoding it already has (UTF-16 with a BOM or UTF-8). Passwords are only
ever held in memory and written back to this file, never logged or shown.
"""
import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

from errors import StepFailed

ACCOUNTS_FILE = Path(__file__).parent / "Accounts.ini"
DISABLED_KEY = "disabled_accounts"   # settings.json: names of the accounts that are unchecked
AFK_KEY = "account_afk_monster"         # settings.json: {account name: {"1": monster name, ...}}
CHARS_KEY = "account_characters"     # settings.json: {account name: [character numbers to run]}
CHAR_COUNT = 4                       # characters an account can have


class AccountsError(StepFailed):
    """Accounts.ini is missing, unreadable or incomplete."""


@dataclass
class Account:
    name: str
    password: str
    extra: dict = field(default_factory=dict)   # any other keys of the section, kept as they were


def _decode(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    return raw.decode("utf-8"), "utf-8"


def _current_encoding():
    try:
        return _decode(ACCOUNTS_FILE.read_bytes())[1]
    except (OSError, UnicodeDecodeError):
        return "utf-8"


def load_all():
    """All accounts in file order. An empty list when the file does not exist yet."""
    if not ACCOUNTS_FILE.exists():
        return []
    try:
        text, _ = _decode(ACCOUNTS_FILE.read_bytes())
    except (OSError, UnicodeDecodeError):
        raise AccountsError("Accounts.ini could not be read. Save it as UTF-8 or UTF-16.")
    cfg = configparser.ConfigParser(interpolation=None)   # passwords may contain '%'
    cfg.optionxform = str                                  # keep the key spelling
    try:
        cfg.read_string(text)
    except configparser.Error:
        raise AccountsError("Accounts.ini has a layout problem. Each account needs its own [number] section.")
    result = []
    for section in cfg.sections():
        values = dict(cfg[section])
        name = values.pop("Account", "").strip()
        password = values.pop("Password", "")
        if name and password:
            result.append(Account(name, password, values))
    return result


def save_all(accounts):
    """Writes the accounts back in the given order, numbering the sections 1, 2, 3...
    The file is replaced in one step, so a crash cannot leave it half written."""
    lines = []
    for number, acc in enumerate(accounts, 1):
        lines.append(f"[{number}]")
        lines.append(f"Account={acc.name}")
        lines.append(f"Password={acc.password}")
        lines.extend(f"{key}={value}" for key, value in acc.extra.items())
        lines.append("")
    data = "\r\n".join(lines).encode(_current_encoding() if ACCOUNTS_FILE.exists() else "utf-8")
    temp = ACCOUNTS_FILE.with_suffix(".tmp")
    temp.write_bytes(data)
    os.replace(temp, ACCOUNTS_FILE)


def disabled_names(settings):
    return set(settings.get(DISABLED_KEY, []))


def set_enabled(settings, name, enabled):
    """Checks or unchecks an account. The choice is stored by name in settings.json."""
    names = [n for n in settings.get(DISABLED_KEY, []) if n != name]
    if not enabled:
        names.append(name)
    settings[DISABLED_KEY] = names


def chars_of(settings, name):
    """The character numbers (1 to 4) the bot runs for an account, in order. The first character
    when nothing is chosen, which is also what every account did before this choice existed."""
    chosen = settings.get(CHARS_KEY, {}).get(name, [])
    valid = sorted({n for n in chosen if isinstance(n, int) and 1 <= n <= CHAR_COUNT})
    return valid or [1]


def set_chars(settings, name, numbers):
    """Stores the characters to run for an account. Choosing only the first one (or none) removes
    the entry, because that is the default."""
    stored = dict(settings.get(CHARS_KEY, {}))
    valid = sorted({n for n in numbers if isinstance(n, int) and 1 <= n <= CHAR_COUNT})
    if valid and valid != [1]:
        stored[name] = valid
    else:
        stored.pop(name, None)
    settings[CHARS_KEY] = stored


def char_label(name, number):
    """How a character of an account is named in the log, the ACTION bar and the file names.
    The first character keeps the plain account name, as before."""
    return name if number == 1 else f"{name}-C{number}"


def afk_monster(settings, name, number):
    """The monster the character hunts in AFK Grind, or "None" when AFK Grind is off for it."""
    value = settings.get(AFK_KEY, {}).get(name, {}).get(str(number), "None")
    return value if isinstance(value, str) and value else "None"


def set_afk_monster(settings, name, number, monster):
    """Stores the AFK Grind monster of a character. "None" removes the entry (the default)."""
    stored = {k: dict(v) for k, v in settings.get(AFK_KEY, {}).items()}
    mine = stored.setdefault(name, {})
    if monster and monster != "None":
        mine[str(number)] = monster
    else:
        mine.pop(str(number), None)
    if not mine:
        stored.pop(name, None)
    settings[AFK_KEY] = stored


def rename_in_settings(settings, old, new):
    """Keeps the checked state, the character choice and the AFK monsters when an account is renamed."""
    for number in range(1, CHAR_COUNT + 1):
        monster = afk_monster(settings, old, number)
        if monster != "None":
            set_afk_monster(settings, new, number, monster)
            set_afk_monster(settings, old, number, "None")
    if old in settings.get(CHARS_KEY, {}):
        set_chars(settings, new, chars_of(settings, old))
        set_chars(settings, old, [1])
    if old in settings.get(DISABLED_KEY, []):
        set_enabled(settings, old, True)
        set_enabled(settings, new, False)


def enabled(settings):
    """The checked accounts, in file order. These are the ones the bot works through."""
    skipped = disabled_names(settings)
    return [acc for acc in load_all() if acc.name not in skipped]