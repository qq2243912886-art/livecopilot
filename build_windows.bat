@echo off
rem Build LiveCopilot.exe on Windows (run from this folder).
setlocal
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)

%PY% -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -U pip
pip install -r requirements.txt pyinstaller

pyinstaller --noconfirm --clean --onefile --windowed ^
  --name LiveCopilot ^
  --paths src ^
  --collect-all pyaudiowpatch ^
  --hidden-import keyboard ^
  --collect-submodules websocket ^
  --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtWebEngineWidgets ^
  run_livecopilot.py

echo.
echo Done: dist\LiveCopilot.exe
endlocal
