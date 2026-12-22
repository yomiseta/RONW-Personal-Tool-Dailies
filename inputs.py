"""Real mouse and keyboard input through the Windows SendInput API.

The pointer glides to its target along a curved, randomly shaped path at a varying speed, and
every click lands on a slightly different point (within CLICK_RADIUS pixels) with a slightly
different timing. Camera and walking helpers (right-button drag, wheel, WASD) live here too.
"""
import math
import ctypes
import random
import time
from ctypes import wintypes

import winutil
from errors import StepFailed

user32 = ctypes.windll.user32
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x0001, 0x8000, 0x4000
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL = 0x0008, 0x0010, 0x0800
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
CLICK_RADIUS = 10        # pixels: a click lands anywhere within this distance of its point
GLIDE = True             # False brings back the old jump of the pointer (for testing)
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
VK_CONTROL, VK_A, VK_DELETE, VK_ESCAPE = 0x11, 0x41, 0x2E, 0x1B
VK_W, VK_MENU, VK_RETURN = 0x57, 0x12, 0x0D   # W, Alt, Enter
VK_A, VK_S, VK_D = 0x41, 0x53, 0x44            # the other walking keys


def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags):
    return INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, flags, 0, 0)))


def _key(vk, up=False):
    return INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)))


def cursor_pos():
    """The pointer's current screen position (x, y)."""
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _move_to(x, y):
    """Puts the pointer at a screen pixel as a real mouse-move event (so the game sees movement,
    not a teleport). Falls back to SetCursorPos if the event cannot be built."""
    try:
        left, top = user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        width, height = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        nx = round((int(x) - left) * 65535 / max(width - 1, 1))
        ny = round((int(y) - top) * 65535 / max(height - 1, 1))
        flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        _send([INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(nx, ny, 0, flags, 0, 0)))])
    except Exception:
        user32.SetCursorPos(int(x), int(y))


def _bezier(p0, p1, p2, p3, t):
    u = 1 - t
    return (u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
            u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1])


def _path(start, end):
    """A list of points from start to end along a randomly curved line. The two control points
    are thrown to either side of the straight line by a random amount, and the pointer sometimes
    overshoots the target a little and comes back, so no two movements look alike."""
    sx, sy = start
    ex, ey = end
    dist = math.hypot(ex - sx, ey - sy)
    if dist < 3:
        return [end]
    nx, ny = -(ey - sy) / dist, (ex - sx) / dist          # unit vector across the line
    def control(share):
        along = share + random.uniform(-0.12, 0.12)
        side = random.uniform(-0.30, 0.30) * dist
        return sx + (ex - sx) * along + nx * side, sy + (ey - sy) * along + ny * side
    legs = []
    target = end
    if dist > 250 and random.random() < 0.35:              # overshoot, then a short correction
        over = random.uniform(6, 22)
        target = (ex + (ex - sx) / dist * over, ey + (ey - sy) / dist * over)
    legs.append((start, control(random.uniform(0.2, 0.4)), control(random.uniform(0.6, 0.8)), target))
    if target != end:
        legs.append((target, target, end, end))
    points = []
    for leg in legs:
        leg_len = math.hypot(leg[3][0] - leg[0][0], leg[3][1] - leg[0][1])
        steps = max(6, int(leg_len / 3))      # a dense path; the time decides which point is reached
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)                                      # ease in and out
            x, y = _bezier(*leg, t)
            points.append((x + random.uniform(-0.8, 0.8), y + random.uniform(-0.8, 0.8)))
    points[-1] = end
    return points


def glide_to(bot, x, y, speed=1.0):
    """Moves the pointer to the screen point (x, y) along a random curve. The time depends on the
    distance and on a random pace, and is never the same twice. `speed` above 1 is faster."""
    bot.checkpoint()
    start = cursor_pos()
    if not GLIDE:
        _move_to(x, y)
        return
    points = _path(start, (x, y))
    dist = math.hypot(x - start[0], y - start[1])
    # A quick flick of the wrist: about 0.1 s for a short move and at most about 0.5 s across the screen.
    total = (0.07 + dist / random.uniform(2400, 4200)) * random.uniform(0.8, 1.25) / max(speed, 0.1)
    total = min(total, 0.6)
    _timed_path(points, total)


def _timed_path(points, seconds):
    """Walks along the points so that the whole path takes `seconds`. The position is worked out
    from the clock, not from a fixed sleep per point, so a slow timer cannot make it slower."""
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)    # sleeps of a few milliseconds are really that short
    except Exception:
        pass
    try:
        began = time.perf_counter()
        last = -1
        while True:
            progress = (time.perf_counter() - began) / seconds
            index = len(points) - 1 if progress >= 1 else int(progress * len(points))
            if index != last:
                _move_to(*points[index])
                last = index
            if index >= len(points) - 1:
                break
            time.sleep(0.004)
    finally:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


def random_offset(radius):
    """A random point inside a circle of `radius` pixels, as (dx, dy). Gives (0, 0) for radius 0."""
    if radius <= 0:
        return 0, 0
    while True:
        dx, dy = random.randint(-radius, radius), random.randint(-radius, radius)
        if dx * dx + dy * dy <= radius * radius:     # inside the circle, evenly spread
            return dx, dy


def jump_click(bot, hwnd, x, y):
    """Clicks at once: the pointer jumps to the exact point and clicks, with no gliding, no random
    offset and no waiting. For the rare moments when speed matters more than looking human."""
    bot.checkpoint()
    if winutil.root_window_at(int(x), int(y)) != hwnd:
        raise StepFailed("Another window covers the click spot. Move it away and press START again.")
    _move_to(int(x), int(y))
    time.sleep(random.uniform(0.012, 0.03))
    _send([_mouse(MOUSEEVENTF_LEFTDOWN)])
    time.sleep(random.uniform(0.03, 0.06))
    _send([_mouse(MOUSEEVENTF_LEFTUP)])


def press_drag(bot, hwnd, start, targets, seconds=0.35):
    """Presses the left button exactly at `start` (screen x, y), drags in straight lines through
    every point of `targets` and releases at the last one. No random offset anywhere: it is for a
    slider whose button must be taken at its centre. The button is always released, even on STOP."""
    bot.checkpoint()
    for x, y in (start, *targets):
        if winutil.root_window_at(int(x), int(y)) != hwnd:
            raise StepFailed("Another window covers the slider. Move it away and press START again.")
    glide_to(bot, start[0], start[1])
    time.sleep(random.uniform(0.08, 0.16))
    _send([_mouse(MOUSEEVENTF_LEFTDOWN)])
    try:
        time.sleep(random.uniform(0.08, 0.16))
        here = start
        for target in targets:
            began = time.perf_counter()
            span = seconds * random.uniform(0.8, 1.2)
            while True:
                t = min((time.perf_counter() - began) / span, 1.0)
                ease = t * t * (3 - 2 * t)
                _move_to(here[0] + (target[0] - here[0]) * ease, here[1] + (target[1] - here[1]) * ease)
                if t >= 1.0:
                    break
                time.sleep(0.005)
            here = target
            time.sleep(random.uniform(0.08, 0.18))
    finally:
        _send([_mouse(MOUSEEVENTF_LEFTUP)])
    time.sleep(random.uniform(0.1, 0.2))


def click_point(bot, hwnd, x, y, clicks=1, hover_ms=0, hold_ms=None, radius=None):
    """Glides the pointer to (x, y) and clicks.
    `radius` is how far from (x, y) the click may land, in pixels (CLICK_RADIUS by default). Use
    radius=0 for a very small button, such as the X of an item pop-up.
    `hold_ms` is how long the button stays down before it is released (a random short hold by default).
    Raises StepFailed if another window is on top of that spot, so we never click the wrong program."""
    bot.checkpoint()
    dx, dy = random_offset(CLICK_RADIUS if radius is None else radius)
    x, y = int(x) + dx, int(y) + dy
    if winutil.root_window_at(x, y) != hwnd:
        raise StepFailed("Another window covers the click spot. Move it away and press START again.")
    glide_to(bot, x, y)
    if hover_ms > 0:
        bot.sleep(random.uniform(hover_ms, hover_ms + 80) / 1000)
    else:
        bot.sleep(random.uniform(40, 120) / 1000)
    for i in range(clicks):
        _send([_mouse(MOUSEEVENTF_LEFTDOWN)])
        # A plain sleep on purpose: pausing here must never leave the button held down.
        if hold_ms is None:
            time.sleep(random.uniform(55, 130) / 1000)
        else:
            time.sleep(random.uniform(hold_ms, hold_ms + 30) / 1000)
        _send([_mouse(MOUSEEVENTF_LEFTUP)])
        if i < clicks - 1:
            time.sleep(random.uniform(40, 80) / 1000)


def click_rect(bot, hwnd, rect, clicks=1, jitter=0.2, hover_ms=0):
    """Clicks near the middle of rect = (left, top, right, bottom).
    `jitter` is the random offset as a share of the rectangle size."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    x = (left + right) / 2 + random.uniform(-w * jitter, w * jitter)
    y = (top + bottom) / 2 + random.uniform(-h * jitter, h * jitter)
    click_point(bot, hwnd, int(x), int(y), clicks, hover_ms, radius=0)   # the jitter above is the offset


# ----- camera and walking -----
def right_down():
    _send([_mouse(MOUSEEVENTF_RIGHTDOWN)])


def right_up():
    _send([_mouse(MOUSEEVENTF_RIGHTUP)])


def wheel(notches):
    """Turns the mouse wheel. Positive notches zoom in (wheel up), negative zoom out (wheel down)."""
    _send([INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(0, 0, int(notches) * 120 & 0xFFFFFFFF,
                                                         MOUSEEVENTF_WHEEL, 0, 0)))])


def key_down(vk):
    _send([_key(vk)])


def key_up(vk):
    _send([_key(vk, True)])


def press_ctrl_a(bot):
    _send([_key(VK_CONTROL), _key(VK_A), _key(VK_A, True), _key(VK_CONTROL, True)])


def press_delete(bot):
    _send([_key(VK_DELETE), _key(VK_DELETE, True)])
    

def press_escape(bot):
    """Taps the Escape key, with a short random hold like a real key press."""
    bot.checkpoint()
    _send([_key(VK_ESCAPE)])
    time.sleep(random.uniform(45, 110) / 1000)
    _send([_key(VK_ESCAPE, True)])


def press_key(bot, vk, hold_ms=(45, 110)):
    """Taps a key once, with a short random hold like a real key press."""
    bot.checkpoint()
    _send([_key(vk)])
    time.sleep(random.uniform(*hold_ms) / 1000)
    _send([_key(vk, True)])


def press_alt_enter(bot):
    """Alt+Enter, which switches the game between full screen and windowed mode."""
    bot.checkpoint()
    _send([_key(VK_MENU)])
    time.sleep(random.uniform(60, 120) / 1000)
    _send([_key(VK_RETURN)])
    time.sleep(random.uniform(60, 120) / 1000)
    _send([_key(VK_RETURN, True)])
    time.sleep(random.uniform(40, 90) / 1000)
    _send([_key(VK_MENU, True)])
    

def type_text(bot, text):
    """Types the whole text into the focused field in a single SendInput call.
    Unicode key events are used, so the clipboard is never touched."""
    bot.checkpoint()
    data = text.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    events = []
    for unit in units:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            events.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(0, unit, flags, 0, 0))))
    if events:
        _send(events)
    bot.sleep(random.uniform(150, 280) / 1000)