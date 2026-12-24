@echo off
rem ANY ENGINE relay: the first start sets everything up inside this folder, later starts just open it.
rem Nothing is installed outside this folder. To remove the program, delete the folder.
rem   start.bat                 start the relay
rem   start.bat card            put the app on another memory card, with a key of its own
rem   start.bat devices         which devices may connect
rem   start.bat remove <id>     this device can never connect again
rem   start.bat show-key        show the PIN again
rem   start.bat new-key         a new PIN
rem   start.bat web on          a PSP may open web pages (web off: no longer)
rem   start.bat screen on       a PSP may see and use this PC's screen (screen off: no longer)
setlocal
cd /d "%~dp0"
if not exist relay\relay.py (
  echo The other files are missing. Drag the whole folder any-engine out of the ZIP first, into your own
  echo user folder: C:\Users\ and your name. Then start this file there.
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe goto get
.venv\Scripts\python.exe -c "import PIL, audioop, certifi, sys; sys.exit(open('requirements.lock', 'rb').read() != open('.venv/installed.lock', 'rb').read())" >nul 2>&1
if not errorlevel 1 goto run
:get
echo Looking for Python.
set "PY="
rem Python's own launcher may install a missing version by itself. Not from here.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
for %%V in (3.13 3.14 3.15) do if not defined PY call :try py -%%V
if not defined PY call :try python
if not defined PY (
  echo ANY ENGINE needs Python 3.14 or 3.13, 64-bit. Get it from https://www.python.org/downloads/latest/python3.14/
  echo and start this again.
  pause
  exit /b 1
)
echo Getting three small packages: for pictures, for sound, and the list that tells real websites from forged ones. This takes about a minute.
%PY% -m venv --clear .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --require-hashes --only-binary :all: -r requirements.lock
if errorlevel 1 goto failed
copy /y requirements.lock .venv\installed.lock >nul
if exist relay\ears\model.int8.onnx .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --require-hashes --only-binary :all: -r requirements-voice.lock
:run
if exist relay\config.json goto ready
.venv\Scripts\python.exe relay\first_start.py
if /i "%~1"=="card" (
  pause
  exit /b
)
:ready
if /i "%~1"=="card" (
  .venv\Scripts\python.exe relay\first_start.py card
  pause
  exit /b
)
if /i "%~1"=="devices" (
  .venv\Scripts\python.exe relay\novid_live.py list
  pause
  exit /b
)
if /i "%~1"=="remove" (
  .venv\Scripts\python.exe relay\novid_live.py remove "%~2"
  pause
  exit /b
)
.venv\Scripts\python.exe relay\relay.py %*
if errorlevel 1 (
  pause
  exit /b 1
)
if not "%~1"=="" pause
exit /b

:failed
echo That did not work. Check the internet connection and start this again.
pause
exit /b 1

:try
%* -c "import sys; sys.exit(sys.version_info < (3, 13) or sys.maxsize < 2**32)" >nul 2>&1
if not errorlevel 1 set "PY=%*"
exit /b
