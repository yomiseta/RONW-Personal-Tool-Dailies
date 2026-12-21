"""Human-like extras: camera turns, zoom, walking and small pauses.

Nothing here is a fixed routine. Every call chooses its action, direction, length and timing at
random, so the daily movements of a character never repeat the same pattern.

 - wander()        the longer first routine after the game world is first detected (15 to 30 s):
                   walking (W A S D), camera turns (right-button drag) and zoom (wheel), where
                   walking may go together with a camera turn or a zoom, but a camera turn and a
                   zoom never go together.
 - fidget()        a short camera turn or zoom, without walking, used now and then later on.
 - pause_with_camera()  a random wait of 0 to 5 s that may be filled with camera and zoom, never
                   with walking (used when a Talk prompt is showing and must not disappear).
 - between_activities() a short random pause, a wandering pointer and, sometimes, a camera
                   fidget or one of the EXTRA_ACTIONS below.

To add more things the bot can do now and then (open the stats, the skills, the guild window...),
write a function f(bot, hwnd) that opens the window, waits a little and closes it again, and add it
to EXTRA_ACTIONS. One of them is picked at random now and then, only when the game world is clear.
"""
import math
import random
import time

import inputs
import winutil

# ----- settings -----
WANDER_SECONDS = (15, 30)      # length of the routine at the first game world detection
FIDGET_CHANCE = 0.18           # chance that a step start also turns the camera a little
EXTRA_CHANCE = 0.10            # chance, between activities, of one of the EXTRA_ACTIONS
WALK_ENABLED = True            # False keeps the first routine to camera, zoom and the mouse only
WALK_HOLD = (0.4, 2.2)         # seconds one walking key press lasts
DRAG_PIXELS = (50, 320)        # how far the camera drag goes
DRAG_SECONDS = (0.12, 0.45)
ZOOM_NOTCHES = (1, 4)          # wheel notches in one zoom
WORLD_REGION = (0.30, 0.22, 0.70, 0.62)   # where the pointer rests for camera and zoom (away from the buttons)

# Functions f(bot, hwnd) that do something harmless in the game now and then.
EXTRA_ACTIONS = []


def _rect(hwnd):
    return winutil.get_rect(hwnd)      # (left, top, width, height)


def _world_point(hwnd):
    left, top, width, height = _rect(hwnd)
    fl, ft, fr, fb = WORLD_REGION
    return (left + width * random.uniform(fl, fr), top + height * random.uniform(ft, fb))


def _inside(hwnd, x, y, margin=0.05):
    """Keeps a point inside the game window, so a drag never ends on another program."""
    left, top, width, height = _rect(hwnd)
    return (min(max(x, left + width * margin), left + width * (1 - margin)),
            min(max(y, top + height * margin), top + height * (1 - margin)))


# ----- single actions -----
def camera_turn(bot, hwnd):
    """Drags with the right mouse button in a random direction: sideways, up and down, or at any
    angle. The path is slightly curved and the speed changes while dragging."""
    winutil.activate(hwnd)
    sx, sy = _world_point(hwnd)
    inputs.glide_to(bot, sx, sy)
    angle = random.uniform(0, 2 * math.pi)          # any direction
    if random.random() < 0.4:                       # often purely sideways or purely up and down
        angle = random.choice((0, math.pi, math.pi / 2, 3 * math.pi / 2)) + random.uniform(-0.15, 0.15)
    length = random.uniform(*DRAG_PIXELS)
    ex, ey = _inside(hwnd, sx + math.cos(angle) * length, sy + math.sin(angle) * length)
    bend = random.uniform(-0.25, 0.25) * length
    nx, ny = -math.sin(angle), math.cos(angle)
    seconds = random.uniform(*DRAG_SECONDS)
    time.sleep(random.uniform(0.03, 0.1))
    inputs.right_down()
    try:
        time.sleep(random.uniform(0.03, 0.07))
        began = time.perf_counter()
        while True:                                  # the position follows the clock, so it is quick
            t = min((time.perf_counter() - began) / seconds, 1.0)
            ease = t * t * (3 - 2 * t)
            inputs._move_to(sx + (ex - sx) * ease + nx * bend * math.sin(math.pi * t),
                            sy + (ey - sy) * ease + ny * bend * math.sin(math.pi * t))
            if t >= 1.0:
                break
            time.sleep(0.005)
    finally:
        inputs.right_up()
    time.sleep(random.uniform(0.05, 0.15))


def zoom(bot, hwnd):
    """Turns the mouse wheel a few notches, up (zoom in) or down (zoom out), with small gaps."""
    winutil.activate(hwnd)
    x, y = _world_point(hwnd)
    inputs.glide_to(bot, x, y, speed=1.3)
    direction = random.choice((1, -1))
    for _ in range(random.randint(*ZOOM_NOTCHES)):
        inputs.wheel(direction)
        time.sleep(random.uniform(0.05, 0.22))


def _pick_keys():
    """One or two walking keys; never two that cancel each other (W with S, A with D)."""
    keys = [random.choice((inputs.VK_W, inputs.VK_A, inputs.VK_S, inputs.VK_D))]
    if random.random() < 0.45:
        opposite = {inputs.VK_W: inputs.VK_S, inputs.VK_S: inputs.VK_W,
                    inputs.VK_A: inputs.VK_D, inputs.VK_D: inputs.VK_A}[keys[0]]
        second = random.choice([k for k in (inputs.VK_W, inputs.VK_A, inputs.VK_S, inputs.VK_D)
                                if k not in (keys[0], opposite)])
        keys.append(second)
    return keys


def walk(bot, hwnd, also=None):
    """Holds one or two walking keys for a random time. `also` is "zoom", "camera" or None: that
    action is done while the keys are held, like a player walking and looking around. The keys are
    always released, even when the bot is stopped."""
    winutil.activate(hwnd)
    keys = _pick_keys()
    hold = random.uniform(*WALK_HOLD)
    started = time.monotonic()
    pressed = []
    try:
        for key in keys:
            inputs.key_down(key)
            pressed.append(key)
            time.sleep(random.uniform(0.02, 0.09))
        if also == "zoom":
            time.sleep(random.uniform(0.1, 0.4))
            zoom(bot, hwnd)
        elif also == "camera":
            time.sleep(random.uniform(0.1, 0.4))
            camera_turn(bot, hwnd)
        rest = hold - (time.monotonic() - started)
        if rest > 0:
            time.sleep(rest)
    finally:
        for key in reversed(pressed):
            inputs.key_up(key)
            time.sleep(random.uniform(0.01, 0.05))


# ----- routines -----
def wander(bot, hwnd, seconds=None, died=None):
    """The first routine after the game world is detected: for 15 to 30 seconds (random) walks,
    turns the camera and zooms, in random order and combinations. A walk may be combined with a
    zoom or a camera turn, but a camera turn and a zoom are never combined.
    `died` is a function that returns True when the character has died (and has been revived):
    the routine is checked with it after every action and ends at once, because walking around can
    run into monsters."""
    total = seconds if seconds is not None else random.uniform(*WANDER_SECONDS)
    bot.log(f"Moving around a little for {total:.0f} s (walk, camera, zoom).")
    end = time.monotonic() + total
    while time.monotonic() < end:
        bot.checkpoint()
        choice = random.choices(("walk", "walk+zoom", "walk+camera", "camera", "zoom", "swirl", "rest"),
                                weights=(3, 2, 2, 3, 2, 1, 1) if WALK_ENABLED else (0, 0, 0, 3, 2, 1, 1))[0]
        if choice == "walk":
            walk(bot, hwnd)
        elif choice == "walk+zoom":
            walk(bot, hwnd, also="zoom")
        elif choice == "walk+camera":
            walk(bot, hwnd, also="camera")
        elif choice == "camera":
            camera_turn(bot, hwnd)
        elif choice == "zoom":
            zoom(bot, hwnd)
        elif choice == "swirl":
            circle_scribble(bot, hwnd)
        if died is not None and choice.startswith("walk") and died():
            bot.log("The character died while moving around. The routine ends.", "WARN")
            return
        bot.sleep(random.uniform(0.2, 1.6))


def fidget(bot, hwnd):
    """A short camera turn or zoom with no walking. Only for when the character must stay put."""
    if random.random() < 0.6:
        camera_turn(bot, hwnd)
    else:
        zoom(bot, hwnd)


def pause_with_camera(bot, hwnd, label="Waiting"):
    """A random wait of 0 to 5 seconds, filled with camera turns and zoom but never walking.
    Often the wait is short or none at all, so the pace changes every time."""
    seconds = random.uniform(0, 5)
    if seconds < 0.4:
        return
    bot.log(f"{label}: looking around for {seconds:.1f} s.")
    end = time.monotonic() + seconds
    while True:
        bot.checkpoint()
        left = end - time.monotonic()
        if left <= 0.3:
            break
        if left > 1.6 and random.random() < 0.7:
            fidget(bot, hwnd)
        else:
            bot.sleep(min(left, random.uniform(0.3, 1.2)))


def circle_scribble(bot, hwnd):
    """Swirls the pointer in a spiral for 2 to 4 seconds: wide, curving turns whose radius grows or
    shrinks as it goes, with an uneven speed and a squashed, tilted shape. The centre drifts a
    little, so no two swirls are alike. The pointer only moves, nothing is clicked."""
    left, top, width, height = _rect(hwnd)
    cx = left + width * random.uniform(0.3, 0.7)
    cy = top + height * random.uniform(0.3, 0.7)
    seconds = random.uniform(2.0, 4.0)
    turns = random.uniform(2.5, 6.0)
    outward = random.random() < 0.5
    small, big = random.uniform(25, 60), random.uniform(90, 190)
    r_start, r_end = (small, big) if outward else (big, small)
    direction = random.choice((1, -1))
    squash, tilt = random.uniform(0.65, 1.0), random.uniform(0, math.pi)
    drift_x, drift_y = random.uniform(-70, 70), random.uniform(-50, 50)
    phase = random.uniform(0, 2 * math.pi)
    wobble = random.uniform(0.05, 0.14)

    def spot(t):
        # t goes from 0 to 1. The turning speeds up and slows down a little (the sine term).
        angle = phase + direction * 2 * math.pi * turns * (t + 0.06 * math.sin(2 * math.pi * t * 1.5))
        radius = (r_start + (r_end - r_start) * t) * (1 + wobble * math.sin(angle * 0.5))
        dx, dy = math.cos(angle) * radius, math.sin(angle) * radius * squash
        x = cx + dx * math.cos(tilt) - dy * math.sin(tilt) + drift_x * t
        y = cy + dx * math.sin(tilt) + dy * math.cos(tilt) + drift_y * t
        return _inside(hwnd, x, y)

    inputs.glide_to(bot, *spot(0), speed=1.3)
    began = time.perf_counter()
    while True:
        t = min((time.perf_counter() - began) / seconds, 1.0)
        inputs._move_to(*spot(t))
        if t >= 1.0:
            break
        time.sleep(0.005)
    time.sleep(random.uniform(0.03, 0.15))


def pointer_wait(bot, hwnd, seconds):
    """Waits `seconds` and moves only the mouse meanwhile: it wanders to random places and
    sometimes swirls, with pauses in between. No camera turn, no zoom, no walking. Used while a
    window or a board is awaited."""
    end = time.monotonic() + seconds
    while True:
        bot.checkpoint()
        left = end - time.monotonic()
        if left <= 0:
            return
        roll = random.random()
        if left > 4.5 and roll < 0.2:
            circle_scribble(bot, hwnd)
        elif left > 1.0 and roll < 0.75:
            wander_pointer(bot, hwnd)
        bot.sleep(max(0.0, min(end - time.monotonic(), random.uniform(0.4, 1.8))))


def moving_activity(bot, hwnd):
    """For 2 to 5 seconds (random) while the character is running by itself (a quest): wanders the
    mouse, swirls it, turns the camera and zooms, in random order. Never walking, because the keys
    would stop the character, and never a camera turn together with a zoom."""
    seconds = random.uniform(2, 5)
    bot.log(f"The character is moving: looking around for {seconds:.1f} s.")
    end = time.monotonic() + seconds
    while end - time.monotonic() > 0.3:
        bot.checkpoint()
        left = end - time.monotonic()
        choice = random.choices(("pointer", "camera", "zoom", "swirl"), weights=(3, 3, 2, 1))[0]
        if choice == "swirl" and left < 2.2:
            choice = "pointer"
        if choice == "pointer":
            wander_pointer(bot, hwnd)
        elif choice == "camera":
            camera_turn(bot, hwnd)
        elif choice == "zoom":
            zoom(bot, hwnd)
        else:
            circle_scribble(bot, hwnd)
        bot.sleep(min(max(end - time.monotonic(), 0), random.uniform(0.1, 0.6)))


def maybe_fidget(bot, hwnd, world_visible):
    """Now and then, at the start of a step, turns the camera a little. `world_visible` is a
    function that tells whether the plain game world is showing: it is only asked when the dice
    say so, because a camera turn or wheel turn over a window would do something else."""
    if random.random() >= FIDGET_CHANCE:
        return
    if world_visible():
        fidget(bot, hwnd)


def wander_pointer(bot, hwnd):
    """Moves the pointer to a random place of the game window without clicking, like a player who
    looks at the screen. Safe at any time."""
    left, top, width, height = _rect(hwnd)
    x = left + width * random.uniform(0.15, 0.85)
    y = top + height * random.uniform(0.15, 0.85)
    inputs.glide_to(bot, x, y, speed=random.uniform(0.7, 1.2))


def between_activities(bot, hwnd, world_visible):
    """Between two daily activities: a random pause, a pointer that wanders, and sometimes a camera
    fidget or one of the EXTRA_ACTIONS (only when the game world is clear)."""
    bot.sleep(random.uniform(0.5, 3.0))
    if random.random() < 0.3:
        circle_scribble(bot, hwnd)
    if random.random() < 0.6:
        wander_pointer(bot, hwnd)
    if random.random() < 0.5:
        maybe_fidget(bot, hwnd, world_visible)
    if EXTRA_ACTIONS and random.random() < EXTRA_CHANCE and world_visible():
        random.choice(EXTRA_ACTIONS)(bot, hwnd)