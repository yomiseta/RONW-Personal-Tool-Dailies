"""The Congrats screenshots of the Loots folder, for the Loots page of the phone remote (remote.py).

This module only reads the folder and makes small pictures; remote.py does the serving, behind its
password. Names are never used as paths: a picture is only handed out when its name is in the
folder listing.
"""
import io
import re
import threading
from datetime import datetime

from lootshot import LOOT_DIR

THUMB_WIDTH = 480            # pixels: small pictures keep the phone page quick
THUMB_QUALITY = 78
THUMB_CACHE = 300            # thumbnails kept in memory

# yyyy_mm_dd_ACCOUNT_loot.png, or ..._loot_2.png for a second Congrats window of the same login
NAME = re.compile(r"^(\d{4})_(\d{2})_(\d{2})_(.+)_loot(?:_(\d+))?\.png$")

_thumbs = {}                 # file name -> (modified time, JPEG bytes)
_lock = threading.Lock()


def list_shots():
    """The screenshots, newest first, as dicts the phone page can show."""
    found = []
    if LOOT_DIR.is_dir():
        for path in LOOT_DIR.iterdir():
            match = NAME.match(path.name)
            if match and path.is_file():
                year, month, day, account, extra = match.groups()
                stamp = path.stat().st_mtime
                found.append((stamp, {"name": path.name, "date": f"{year}_{month}_{day}",
                                      "account": account, "extra": extra or "",
                                      "time": datetime.fromtimestamp(stamp).strftime("%H:%M")}))
    found.sort(key=lambda item: item[0], reverse=True)
    return [shot for _, shot in found]


def _thumbnail(path):
    """A small JPEG of a screenshot, made once and kept in memory."""
    stamp = path.stat().st_mtime
    with _lock:
        cached = _thumbs.get(path.name)
        if cached and cached[0] == stamp:
            return cached[1]
    try:
        from PIL import Image
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 10))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=THUMB_QUALITY)
            data = out.getvalue()
    except Exception:
        data = path.read_bytes()     # the full picture is better than none
    with _lock:
        if len(_thumbs) >= THUMB_CACHE:
            _thumbs.pop(next(iter(_thumbs)))
        _thumbs[path.name] = (stamp, data)
    return data


def read_picture(name, thumb=False):
    """The bytes of a screenshot (a small JPEG when `thumb`), or None when there is no such screenshot."""
    if not any(shot["name"] == name for shot in list_shots()):
        return None
    path = LOOT_DIR / name
    try:
        return _thumbnail(path) if thumb else path.read_bytes()
    except OSError:
        return None