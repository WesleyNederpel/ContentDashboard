@echo off
rem ce <script> [args]  -  run a ClipEditor script of the installed app: ce prep.py, ce plans.py put "x.json" --preview
rem Uses the app's own copy of the scripts (..\engines\clip\scripts next to this folder), Python 3.12 with -B,
rem and CLIPEDITOR_DATA from clipData in the app's settings.json (%APPDATA%\WesleyNederpel Stream App\settings.json).
setlocal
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
for /f "usebackq delims=" %%D in (`powershell -NoProfile -NonInteractive -Command "try { (ConvertFrom-Json -InputObject (Get-Content -Raw -LiteralPath $env:CE_SETTINGS)).clipData } catch { }"`) do set "CE_DATA=%%D"
if defined CE_DATA set "CLIPEDITOR_DATA=%CE_DATA%"
if not defined CLIPEDITOR_DATA (
  echo ce: no clipData in "%CE_SETTINGS%". Set the ClipEditor data folder there first. 1>&2
  exit /b 2
)
if defined LOCALAPPDATA set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\StreamApp\pycache"
set "CE_PY=python"
py -3.12 -c "pass" >nul 2>&1 && set "CE_PY=py -3.12"
rem Everything after the script name, untouched (quotes included).
set "CE_ARGS="
for /f "tokens=1,* delims= " %%A in ("%*") do set "CE_ARGS=%%B"
%CE_PY% -B "%CE_CODE%\scripts\%CE_SCRIPT%" %CE_ARGS%
exit /b %ERRORLEVEL%
