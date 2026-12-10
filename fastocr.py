"""Text recognition inside Python, with the same Windows OCR that RONW_OCR.ps1 uses.

The script starts PowerShell, compiles a helper and loads the OCR engine on every single read, which
costs a few seconds each time. Here the engine is created once and every read takes a fraction of a
second. The picture is prepared exactly as the script does it:
  normal: the picture enlarged 2x
  white : only the white-ish pixels, as black text on white, enlarged 3x
  both  : both of them, the words of "normal" first

Needs (Windows):
  pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections ^
      winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Media.Ocr ^
      winrt-Windows.Storage.Streams
"""
import asyncio
import threading

from PIL import Image

import fastvision

try:
    try:
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
    except ImportError:
        from winsdk.windows.media.ocr import OcrEngine
        from winsdk.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winsdk.windows.storage.streams import DataWriter
    AVAILABLE = fastvision.AVAILABLE
except ImportError:
    OcrEngine = BitmapPixelFormat = SoftwareBitmap = DataWriter = None
    AVAILABLE = False

NORMAL_FACTOR = 2            # enlarging of the "normal" read, like the script
WHITE_FACTOR = 3             # enlarging of the "white" read, like the script
WHITE_MIN = 205              # a pixel is white-ish when all colours are at least this ...
WHITE_SPREAD = 45            # ... and they differ by at most this much

_local = threading.local()   # one event loop and one engine per thread
_engine = None
_engine_lock = threading.Lock()


class TooLarge(Exception):
    """The enlarged picture is bigger than the OCR engine accepts. The script has to read it."""


def _get_engine():
    global _engine
    with _engine_lock:
        if _engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                raise RuntimeError("No Windows OCR language is installed (Settings > Time & language > Language).")
            _engine = engine
        return _engine


def _loop():
    loop = getattr(_local, "loop", None)
    if loop is None or loop.is_closed():
        loop = _local.loop = asyncio.new_event_loop()
    return loop


def _white_picture(bgr):
    """Black where the picture is white-ish, white everywhere else (as a 3-channel picture)."""
    cv2, np = fastvision.cv2, fastvision.np
    p = bgr.astype(np.int16)
    mx, mn = p.max(axis=2), p.min(axis=2)
    gray = np.where((mn >= WHITE_MIN) & ((mx - mn) <= WHITE_SPREAD), 0, 255).astype(np.uint8)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def _recognise(bgr, factor, x, y):
    """Enlarges the picture, runs the OCR and returns [(text, x, y, w, h)] in screen pixels."""
    cv2, np = fastvision.cv2, fastvision.np
    engine = _get_engine()
    h, w = bgr.shape[:2]
    if max(w, h) * factor > OcrEngine.max_image_dimension:
        raise TooLarge()
    # Pillow's bicubic is the soft kind that the script's HighQualityBicubic also is. OpenCV's cubic is
    # sharper, and small text then reads worse.
    big = np.asarray(Image.fromarray(bgr[:, :, ::-1]).resize((w * factor, h * factor), Image.BICUBIC))[:, :, ::-1]
    bgra = np.ascontiguousarray(cv2.cvtColor(np.ascontiguousarray(big), cv2.COLOR_BGR2BGRA))
    writer = DataWriter()
    writer.write_bytes(bytearray(bgra.tobytes()))
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, big.shape[1], big.shape[0])
    result = _loop().run_until_complete(engine.recognize_async(bitmap))
    words = []
    for line in result.lines:
        for word in line.words:
            r = word.bounding_rect
            words.append((word.text, x + round(r.x / factor), y + round(r.y / factor),
                          round(r.width / factor), round(r.height / factor)))
    return words


def read(area, mode="normal"):
    """The words of a screen area (x, y, w, h) as [(text, x, y, w, h)], like RONW_OCR.ps1 prints them."""
    x, y, w, h = area
    mode = str(mode).lower()
    shot = fastvision.grab(x, y, w, h)
    words = []
    if mode in ("normal", "both"):
        words += _recognise(shot, NORMAL_FACTOR, x, y)
    if mode in ("white", "both"):
        words += _recognise(_white_picture(shot), WHITE_FACTOR, x, y)
    return words