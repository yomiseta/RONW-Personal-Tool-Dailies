"""Fast icon search that runs inside Python: a small screen capture and the same matching as
RONW_FindImage.ps1, done with OpenCV so that one lookup takes a few milliseconds instead of the
several hundred a new PowerShell process needs.

How the script matches, and so how this does:
  1. Only one colour class is compared: white pixels ("white", the default) or blue pixels ("blue").
  2. The icon is tried at five sizes around the scale hint (x0.85, x0.92, x1, x1.08, x1.18).
  3. The score of a position is the overlap of the icon's masked pixels with the screen's masked
     pixels, as intersection over union. 1.0 is a perfect match.
  4. Matches at or above the threshold are returned best first, and a match closer than 60% of the
     icon's size to a better one is dropped.

Needs:  pip install mss opencv-python numpy
(mss is optional: without it the capture falls back to Pillow, which is slower but still fast.)
"""
import math
import threading
from pathlib import Path

try:
    import cv2
    import numpy as np
    AVAILABLE = True
except ImportError:          # the bot keeps working with the PowerShell script
    cv2 = np = None
    AVAILABLE = False

try:
    import mss
except ImportError:
    mss = None

SCALE_STEPS = (0.85, 0.92, 1.0, 1.08, 1.18)   # the sizes tried around the scale hint
MIN_SIDE = 6                                   # smallest icon size (pixels) that is tried
MIN_POINTS = 12                                # an icon needs at least this many masked pixels
NEAR = 0.6                                     # matches closer than this part of the icon size are one match
MAX_CANDIDATES = 5000                          # positions kept per lookup before the best are picked

_local = threading.local()   # one capture object per thread (mss objects must not be shared)
_templates = {}              # (path, modified time, mask) -> template mask


# ----- capture -----
def grab(x, y, w, h):
    """A part of the screen as a BGR array. (x, y, w, h) are screen pixels, like in the scripts."""
    if mss is not None:
        sct = getattr(_local, "sct", None)
        if sct is None:
            sct = _local.sct = mss.mss()
        shot = sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
    from PIL import ImageGrab
    shot = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).convert("RGB")
    return cv2.cvtColor(np.asarray(shot), cv2.COLOR_RGB2BGR)


# ----- masks -----
def color_mask(bgr, kind):
    """True where a pixel belongs to the colour class (same rules as the script)."""
    p = bgr.astype(np.int16)
    b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
    if kind == "blue":
        return (b >= 150) & ((b - r) >= 60) & ((b - g) >= 15)
    mx, mn = p.max(axis=2), p.min(axis=2)
    return (mn >= 190) & ((mx - mn) <= 45)


def _template_mask(path, kind):
    """The mask of the icon file, read once and kept in memory."""
    path = Path(path)
    key = (str(path), path.stat().st_mtime_ns, kind)
    cached = _templates.get(key)
    if cached is None:
        # np.fromfile so that paths with unusual characters also work on Windows
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise ValueError(f"{path.name} could not be read as a picture")
        if raw.ndim == 2:
            raw = cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
        cached = _templates[key] = color_mask(raw[:, :, :3], kind)   # the alpha channel is not used
    return cached


def _scaled(mask, scale):
    """The icon mask at `scale`, sampled the way the script does (nearest pixel). None when that size is not usable."""
    th, tw = mask.shape
    w, h = round(tw * scale), round(th * scale)
    ys = np.minimum(th - 1, (np.arange(h) / scale).astype(int))
    xs = np.minimum(tw - 1, (np.arange(w) / scale).astype(int))
    return mask[np.ix_(ys, xs)]


# ----- matching -----
def find_in_mask(screen, tpl_mask, threshold, scale_hint, max_matches=1):
    """The search itself, on a screen mask and an icon mask (both boolean). Returns
    ([(left, top, right, bottom)...], best score), positions relative to the screen mask."""
    sh, sw = screen.shape
    th, tw = tpl_mask.shape
    scale_hint = scale_hint if scale_hint and scale_hint > 0 else 1.0
    s_float = screen.astype(np.float32)
    integral = cv2.integral(screen.astype(np.uint8), sdepth=cv2.CV_32S)
    diag = threshold * 0.6

    best = 0.0
    cands = []   # (score, x, y, w, h)
    for step in SCALE_STEPS:
        scale = scale_hint * step
        w, h = round(tw * scale), round(th * scale)
        if w < MIN_SIDE or h < MIN_SIDE or w > sw or h > sh:
            continue
        t = _scaled(tpl_mask, scale)
        cnt = int(t.sum())
        if cnt < MIN_POINTS:
            continue
        # inter: how many icon pixels land on a masked screen pixel, for every position at once
        inter = cv2.matchTemplate(s_float, t.astype(np.float32), cv2.TM_CCORR)
        inter = np.rint(inter)
        s_box = (integral[h:, w:] - integral[:sh - h + 1, w:]
                 - integral[h:, :sw - w + 1] + integral[:sh - h + 1, :sw - w + 1])
        s_box = s_box[:inter.shape[0], :inter.shape[1]]
        union = cnt + s_box - inter
        score = np.where(union > 0, inter / np.maximum(union, 1), 0.0)
        # the script skips positions that cannot reach 60% of the threshold: they do not count as "best"
        need = math.ceil(diag * cnt / (1 + diag))
        valid = (cnt - inter) <= (cnt - need)
        if valid.any():
            best = max(best, float(score[valid].max()))
        ok = valid & (score >= threshold)
        if ok.any():
            ys, xs = np.nonzero(ok)
            for y, x in zip(ys.tolist(), xs.tolist()):
                cands.append((float(score[y, x]), x, y, w, h))

    cands.sort(key=lambda c: c[0], reverse=True)
    kept = []
    for c in cands[:MAX_CANDIDATES]:
        if len(kept) >= max_matches:
            break
        if all(not (abs(c[1] - k[1]) < NEAR * c[3] and abs(c[2] - k[2]) < NEAR * c[4]) for k in kept):
            kept.append(c)
    return [(x, y, x + w, y + h) for _, x, y, w, h in kept], best


def find_image(area, template, threshold, scale_hint, mask="white", max_matches=1):
    """Same answer as the PowerShell script: ([(left, top, right, bottom) in screen pixels], best score)."""
    x, y, w, h = area
    kind = "blue" if str(mask).lower() == "blue" else "white"
    tpl_mask = _template_mask(template, kind)
    screen = color_mask(grab(x, y, w, h), kind)
    hits, best = find_in_mask(screen, tpl_mask, threshold, scale_hint, max(1, int(max_matches)))
    return [(l + x, t + y, r + x, b + y) for l, t, r, b in hits], best