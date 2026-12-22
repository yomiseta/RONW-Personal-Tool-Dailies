"""AFK Grind: sends a character to a monster's map and leaves it fighting there with the offline
idle switched on. The first steps are the same for every monster (process.py). Each monster has
its own small file in this folder that does the monster-specific part.

To add a monster: copy giearth.py, change NAME, IDLE_RANGE and select(). The file is found by
itself and its NAME appears in the drop-down of the CHAR window of the Accounts window.
"""
import importlib
import pkgutil

NONE = "None"                      # the drop-down value that switches AFK Grind off for a character
_SKIP = {"process"}                # files of this folder that are not monsters


def _load():
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name in _SKIP or info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{info.name}")
        except Exception:           # a broken monster file must not break the console
            continue
        name = getattr(module, "NAME", None)
        if name:
            found[name] = module
    return found


def monster_names():
    """The names for the drop-down, "None" first."""
    return [NONE] + sorted(_load())


def get(name):
    """The module of a monster by its name, or None (also for "None")."""
    return _load().get(name)
