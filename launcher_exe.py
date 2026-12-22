"""Starts RONW AUTOniBOSS without a terminal or Visual Studio Code.

This tiny program is turned into "RONW AUTOniBOSS.exe" by build_exe.bat. The exe must stay in the
project folder, next to main.py and the .venv folder. It runs main.py with the project's own
Python (pythonw, so no black console window appears) and then ends; the bot keeps running and has
its own taskbar button."""
import ctypes
import subprocess
import sys
from pathlib import Path

DETACHED_PROCESS, CREATE_NO_WINDOW = 0x00000008, 0x08000000


def _message(text):
    ctypes.windll.user32.MessageBoxW(None, text, "RONW AUTOniBOSS", 0x10)


def main():
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    main_py = base / "main.py"
    if not main_py.exists():
        _message(f"main.py was not found next to this program:\n{base}\n\nKeep the exe in the project folder.")
        return
    python = base / ".venv" / "Scripts" / "pythonw.exe"
    if not python.exists():
        _message(f"The project's Python was not found:\n{python}\n\nCreate the .venv folder first.")
        return
    subprocess.Popen([str(python), str(main_py)], cwd=str(base),
                     creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW, close_fds=True)


if __name__ == "__main__":
    main()
