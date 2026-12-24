@echo off
rem Voice typing: gets the speech engine (about 30 MB) and NVIDIA's speech model (126 MB) into this folder
rem and switches voice typing on. What you say is turned into words on this computer. No sound is sent anywhere.
setlocal
cd /d "%~dp0"
if not exist relay\config.json goto first
if not exist .venv\Scripts\python.exe goto first
.venv\Scripts\python.exe -c "import sys; sys.exit(sys.version_info >= (3, 15))"
if errorlevel 1 (
  echo The speech engine does not exist for Python 3.15 yet. Everything else works with it.
  echo For voice typing, install Python 3.14 from https://www.python.org/downloads/latest/python3.14/
  echo Then delete the folder .venv here, run start.bat once, and start this again.
  pause
  exit /b 1
)
echo Getting the speech engine.
.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --require-hashes --only-binary :all: -r requirements-voice.lock
if errorlevel 1 (
  echo That did not work. Check the internet connection and start this again.
  pause
  exit /b 1
)
.venv\Scripts\python.exe relay\ears\get_model.py
pause
exit /b

:first
echo Run start.bat once first, then this.
pause
exit /b 1
