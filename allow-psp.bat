@echo off
rem Run once. Lets devices on this computer's own hotspot reach the relay (TCP 8765), and nobody else.
rem Windows asks for a Yes, because only an administrator may change the firewall.
rem   allow-psp.bat          add the rule
rem   allow-psp.bat undo     take it away again
setlocal
set "FILE=%~dp0windows\firewall-hotspot.ps1"
set "MORE="
if /i "%~1"=="undo" set "MORE= -Undo"
if not exist "%FILE%" (
  echo The other files are missing. Drag the whole folder any-engine out of the ZIP first, into your own
  echo user folder: C:\Users\ and your name. Then start this file there.
  pause
  exit /b 1
)
powershell -NoProfile -Command "try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"' + $env:FILE + '\"' + $env:MORE); exit $p.ExitCode } catch { exit 1 }"
if errorlevel 3 (
  echo Done. But Windows also has a rule that blocks Python, and that one wins. To remove it, press
  echo Windows key + R, type wf.msc, choose Inbound Rules and delete the entries of Python with the red sign.
  goto end
)
if errorlevel 1 ( echo Nothing was changed. ) else ( echo Done. )
:end
pause
