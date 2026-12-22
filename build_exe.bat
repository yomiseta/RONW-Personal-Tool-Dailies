@echo off
rem Builds "RONW AUTOniBOSS.exe" in this folder. Run it once (double-click). Needs internet for pip.
cd /d "%~dp0"
if not exist ".venv\Scripts\activate.bat" (
    echo The .venv folder was not found. Run this file from the project folder.
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pyinstaller
set ICON=
if exist "assets\app.ico" set ICON=--icon "assets\app.ico"
rem Add --uac-admin to the next line if the game runs as administrator, so the bot can click in it.
pyinstaller --noconfirm --onefile --noconsole --name "RONW AUTOniBOSS" %ICON% launcher_exe.py
if not exist "dist\RONW AUTOniBOSS.exe" (
    echo The build failed.
    pause
    exit /b 1
)
copy /y "dist\RONW AUTOniBOSS.exe" "RONW AUTOniBOSS.exe" >nul
rmdir /s /q build
rmdir /s /q dist
del /q "RONW AUTOniBOSS.spec"
echo.
echo Done: "RONW AUTOniBOSS.exe" is in this folder. Double-click it, or right-click it and Pin to taskbar.
pause
