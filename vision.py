"""Reads the screen: OCR (text) and icon search, using your two PowerShell scripts in /tools."""
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import fastocr
import fastvision
from errors import Stopped, StepFailed

BASE = Path(__file__).parent
OCR_SCRIPT = BASE / "tools" / "RONW_OCR.ps1"
IMAGE_SCRIPT = BASE / "tools" / "RONW_FindImage.ps1"
SCRIPT_TIMEOUT = 20  # seconds

# How icon searches are done:
#   "off"     - always the PowerShell script (the old way).
#   "compare" - runs both, uses the PowerShell answer and logs when the fast one disagrees, plus its
#               speed. Use it for a first run, to see that the fast search finds what the script finds.
#   "fast"    - the Python search only (about 5-20 ms). Falls back to the script when it is not available.
FAST_IMAGE = "fast"
FAST_OCR = "fast"           # text reading: "fast" = Windows OCR inside Python (fastocr.py), "off" = the PowerShell script
OCR_REPORT_EVERY = 50       # lookups between two speed reports of the fast text reading
OCR_MAX_FAILS = 5           # failures in a row after which the fast text reading is switched off
COMPARE_REPORT_EVERY = 25   # lookups between two speed reports in "compare" mode
POSITION_TOLERANCE = 3      # pixels two answers may differ by and still count as the same hit


@dataclass
class Word:
    text: str
    x: int
    y: int
    w: int
    h: int


def region(rect, fl, ft, fr, fb):
    """A part of a window rect (x, y, w, h) given as fractions -> (x, y, w, h) in screen pixels."""
    x, y, w, h = rect
    return (x + int(w * fl), y + int(h * ft), int(w * (fr - fl)), int(h * (fb - ft)))


def _run(script, args, bot):
    """Runs a PowerShell script hidden and returns its output. STOP kills it at once."""
    if not script.exists():
        raise StepFailed(f"{script.name} not found. Put it in the 'tools' folder: {script}")
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    cmd += [str(a) for a in args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    started = time.monotonic()
    while True:
        if bot.stopping():
            proc.kill()
            raise Stopped()
        try:
            out, _ = proc.communicate(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() - started > SCRIPT_TIMEOUT:
                proc.kill()
                proc.communicate()
                raise StepFailed(f"{script.name} took too long and was stopped.")
    if "OCRERROR:" in out:
        raise StepFailed(out.strip())
    return out


_ocr = {"n": 0, "s": 0.0, "fails": 0, "off": False, "warned": False}


def _fast_ocr(bot, area, mode):
    """The Python text reading, or None when it cannot be used for this call (then the script does it)."""
    if FAST_OCR == "off" or _ocr["off"]:
        return None
    if not fastocr.AVAILABLE:
        _ocr["off"] = True
        bot.log("Fast text reading is not available (see fastocr.py for the pip install line). "
                "Using the PowerShell script.", "WARN")
        return None
    started = time.perf_counter()
    try:
        words = fastocr.read(area, mode)
    except fastocr.TooLarge:
        return None          # a big area: the script reads it this once
    except Exception as err:
        _ocr["fails"] += 1
        if _ocr["fails"] >= OCR_MAX_FAILS:
            _ocr["off"] = True
            bot.log(f"Fast text reading failed {OCR_MAX_FAILS} times in a row ({type(err).__name__}: {err}). "
                    "Using the PowerShell script from now on.", "WARN")
        elif not _ocr["warned"]:
            _ocr["warned"] = True
            bot.log(f"Fast text reading failed ({type(err).__name__}: {err}). The script reads this one.", "WARN")
        return None
    _ocr["fails"] = 0
    _ocr["n"] += 1
    _ocr["s"] += time.perf_counter() - started
    if _ocr["n"] % OCR_REPORT_EVERY == 0:
        bot.log(f"Text reading: {_ocr['n']} reads, {1000 * _ocr['s'] / _ocr['n']:.0f} ms each.")
    return [Word(*w) for w in words]


def ocr_words(bot, area, mode="normal"):
    """OCR of a screen area (x, y, w, h). Returns a list of Word (screen pixels)."""
    fast = _fast_ocr(bot, area, mode)
    if fast is not None:
        return fast
    x, y, w, h = area
    out = _run(OCR_SCRIPT, [x, y, w, h, mode], bot)
    words = []
    for line in out.splitlines():
        p = line.strip().split("|")
        if len(p) >= 6 and p[0] == "W":
            try:
                words.append(Word("|".join(p[1:-4]), int(p[-4]), int(p[-3]), int(p[-2]), int(p[-1])))
            except ValueError:
                pass
    return words


def _find_image_ps(bot, area, template, threshold, scale_hint, mask, max_matches):
    """The PowerShell icon search. Returns (list of (l, t, r, b), best_score)."""
    x, y, w, h = area
    out = _run(IMAGE_SCRIPT, [x, y, w, h, template, threshold, f"{scale_hint:.3f}", mask, max_matches], bot)
    hits, best, answered = [], 0.0, False
    for line in out.splitlines():
        p = line.strip().split("|")
        try:
            if p[0] == "IMG" and len(p) >= 6:
                left, top = int(p[1]), int(p[2])
                hits.append((left, top, left + int(p[3]), top + int(p[4])))
                if len(hits) == 1:
                    best = float(p[5])
                answered = True
            elif p[0] == "IMGNONE" and len(p) >= 2:
                best = float(p[1])
                answered = True
        except ValueError:
            pass
    if not answered:
        raise StepFailed("Icon search gave no answer: " + out.strip()[:200])
    return hits, best


_stats = {"n": 0, "fast_s": 0.0, "ps_s": 0.0, "agree": 0, "differ": 0}
_fast_error_logged = False


def _same_hits(a, b):
    """True when two answers found the same icons (positions within a few pixels)."""
    if len(a) != len(b):
        return False
    return all(max(abs(p - q) for p, q in zip(h1, h2)) <= POSITION_TOLERANCE for h1, h2 in zip(a, b))


def _fast(bot, area, template, threshold, scale_hint, mask, max_matches):
    """The Python icon search, or None when it cannot be used (then the script does the job)."""
    global _fast_error_logged
    if not fastvision.AVAILABLE:
        if not _fast_error_logged:
            _fast_error_logged = True
            bot.log("Fast icon search is not available (pip install mss opencv-python numpy). "
                    "Using the PowerShell script.", "WARN")
        return None
    try:
        return fastvision.find_image(area, template, threshold, scale_hint, mask, max_matches)
    except Exception as err:
        if not _fast_error_logged:
            _fast_error_logged = True
            bot.log(f"Fast icon search failed ({type(err).__name__}: {err}). Using the PowerShell script.", "WARN")
        return None


def find_image(bot, area, template, threshold, scale_hint, mask="white", max_matches=1):
    """Looks for a small icon inside a screen area. Returns (list of (l, t, r, b), best_score)."""
    if FAST_IMAGE == "off":
        return _find_image_ps(bot, area, template, threshold, scale_hint, mask, max_matches)

    started = time.perf_counter()
    fast = _fast(bot, area, template, threshold, scale_hint, mask, max_matches)
    fast_s = time.perf_counter() - started
    if FAST_IMAGE == "fast" and fast is not None:
        return fast

    started = time.perf_counter()
    slow = _find_image_ps(bot, area, template, threshold, scale_hint, mask, max_matches)
    ps_s = time.perf_counter() - started
    if fast is None:
        return slow

    name = Path(template).name
    _stats["n"] += 1
    _stats["fast_s"] += fast_s
    _stats["ps_s"] += ps_s
    if _same_hits(fast[0], slow[0]):
        _stats["agree"] += 1
    else:
        _stats["differ"] += 1
        bot.log(f"Icon search differs for {name}: PowerShell found {len(slow[0])} (score {slow[1]:.2f}), "
                f"fast search found {len(fast[0])} (score {fast[1]:.2f}), threshold {threshold}.", "WARN")
    if _stats["n"] % COMPARE_REPORT_EVERY == 0:
        n = _stats["n"]
        bot.log(f"Icon search check: {n} lookups, fast {1000 * _stats['fast_s'] / n:.0f} ms each, "
                f"PowerShell {1000 * _stats['ps_s'] / n:.0f} ms each; "
                f"{_stats['agree']} agree, {_stats['differ']} differ.")
    return slow


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def find_phrases(words, phrase):
    """Finds a phrase (words in a row on one line; case/punctuation ignored; 'log in' also
    matches 'Login'). Returns a list of (left, top, right, bottom)."""
    tokens = [norm(t) for t in phrase.lower().split()]
    joined = norm(phrase)
    hits, n = [], len(words)
    for i in range(n):
        match, last = False, i
        if i + len(tokens) <= n:
            match = True
            for k, token in enumerate(tokens):
                if norm(words[i + k].text) != token:
                    match = False
                    break
                if k > 0:
                    diff = abs((words[i + k].y + words[i + k].h / 2) - (words[i].y + words[i].h / 2))
                    if diff > words[i].h:
                        match = False
                        break
            if match:
                last = i + len(tokens) - 1
        if not match and len(tokens) > 1 and norm(words[i].text) == joined:
            match = True
        if match:
            left, top = words[i].x, words[i].y
            right = words[last].x + words[last].w
            bottom = top + words[i].h
            for m in range(i, last + 1):
                top = min(top, words[m].y)
                bottom = max(bottom, words[m].y + words[m].h)
            hits.append((left, top, right, bottom))
    return hits