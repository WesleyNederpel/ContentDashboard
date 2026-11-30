@echo off
rem ce <script> [args]  -  run a ClipEditor script of the installed app: ce prep.py, ce plans.py put "x.json" --preview
rem Uses the app's own copy of the scripts (..\engines\clip\scripts next to this folder), Python 3.12 with -B,
rem and CLIPEDITOR_DATA from clipData in the app's settings.json (%APPDATA%\WesleyNederpel Stream App\settings.json).
rem It never uses an inherited CLIPEDITOR_DATA: without clipData in the settings it refuses.
setlocal
set "PYTHONUNBUFFERED=1"
if "%~1"=="" (
  echo usage: ce ^<script[.py]^> [arguments]   e.g. ce prep.py
  exit /b 2
)
set "CE_SCRIPT=%~1"
if "%~x1"=="" set "CE_SCRIPT=%~1.py"
set "CE_CODE=%~dp0..\engines\clip"
if not exist "%CE_CODE%\scripts\%CE_SCRIPT%" (
  echo ce: no script "%CE_SCRIPT%" in "%CE_CODE%\scripts" 1>&2
  exit /b 2
)
set "CE_SETTINGS=%APPDATA%\WesleyNederpel Stream App\settings.json"
set "CE_DATA="
rem The settings file is UTF-8 and the path may hold non-ASCII characters: read it as UTF-8, hand it to cmd as UTF-8 (code page 65001).
set "CE_CP="
for /f "tokens=2 delims=:." %%P in ('chcp') do for /f %%N in ("%%P") do set "CE_CP=%%N"
chcp 65001 >nul
for /f "usebackq delims=" %%D in (`powershell -NoProfile -NonInteractive -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; try { (ConvertFrom-Json -InputObject (Get-Content -Raw -Encoding UTF8 -LiteralPath $env:CE_SETTINGS)).clipData } catch { }"`) do set "CE_DATA=%%D"
if defined CE_CP chcp %CE_CP% >nul
set "CLIPEDITOR_DATA="
if not defined CE_DATA (
  echo ce: no clipData in "%CE_SETTINGS%". Set the ClipEditor data folder there first. 1>&2
  exit /b 2
)
set "CLIPEDITOR_DATA=%CE_DATA%"
if defined LOCALAPPDATA set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\StreamApp\pycache"
rem Python 3.12 only: the py launcher's 3.12, else a plain python that really is 3.12.
set "CE_PY="
py -3.12 -c "pass" >nul 2>&1 && set "CE_PY=py -3.12"
if not defined CE_PY call python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>&1 && set "CE_PY=python"
if not defined CE_PY (
  echo ce: Python 3.12 is needed but was not found ^(py -3.12 or a python that is 3.12^). Install it: winget install Python.Python.3.12 1>&2
  exit /b 2
)
rem Everything after the script name goes to Python exactly as typed (= , ; and quotes intact): take %* once and cut the first token off it.
rem Known limit: an argument that holds a quoted & (or other cmd operator) is still seen by cmd itself.
set "CE_ALL=%*"
call set "CE_REST=%%CE_ALL:*%~1=%%"
if "%~1"==%1 if defined CE_REST set "CE_REST=%CE_REST:~1%"
%CE_PY% -B "%CE_CODE%\scripts\%CE_SCRIPT%"%CE_REST%
exit /b %ERRORLEVEL%
