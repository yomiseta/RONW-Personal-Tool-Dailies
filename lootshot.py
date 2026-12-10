"""Saves a picture of the game window when the Congrats reward window shows right after logging in.

The pictures go to the Loots folder, which sits next to the Logs folder. The file is named
yyyy_mm_dd_ACCOUNT_loot.png, for example 2026_12_10_OB6MALIGAYA_loot.png. A second Congrats window
on the same login gets _2 at the end of the name, a third _3, and so on.
"""
import re
from datetime import datetime
from pathlib import Path

from PIL import ImageGrab

import winutil

LOOT_DIR = Path(__file__).parent / "Loots"


def _free_path(stem):
    """LOOT_DIR/<stem>.png, or <stem>_2.png, <stem>_3.png... when the name is already taken."""
    path = LOOT_DIR / f"{stem}.png"
    number = 2
    while path.exists():
        path = LOOT_DIR / f"{stem}_{number}.png"
        number += 1
    return path


def save(bot, hwnd):
    """Takes a picture of the whole game window (the same view as the error screenshot) and saves it
    in the Loots folder. Returns the file name, or None when it could not be saved. A failed
    picture never stops the bot."""
    try:
        left, top, width, height = winutil.get_rect(hwnd)
        shot = ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True).convert("RGB")
        account = re.sub(r"[^\w.-]+", "_", getattr(bot, "account", "") or "") or "UNKNOWN"
        LOOT_DIR.mkdir(exist_ok=True)
        path = _free_path(f"{datetime.now():%Y_%m_%d}_{account}_loot")
        shot.save(path)
    except Exception as err:
        bot.log(f"The Congrats screenshot could not be saved ({type(err).__name__}: {err}).", "WARN")
        return None
    bot.log(f"Congrats screenshot saved: Loots/{path.name}", "OK")
    return path.name