@echo off
setlocal
cd /d "%~dp0"

if not exist "data\sep.db" (
  echo data\sep.db not found. Build the local database first:
  echo   python -m pip install -r requirements-build.txt
  echo   python scripts\fetch_sources.py
  echo   python -m sepdict.build
  pause
  exit /b 1
)

if not "%~1"=="" goto launch
curl.exe -s -o nul --max-time 2 "http://127.0.0.1:8787/api/meta" >nul 2>nul
if not errorlevel 1 (
  start "" "http://127.0.0.1:8787/"
  exit /b 0
)

:launch
if exist ".venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto py
where python >nul 2>nul
if not errorlevel 1 goto python
goto missing

:venv
".venv\Scripts\python.exe" server.py --open %*
goto end

:py
py -3 server.py --open %*
goto end

:python
python server.py --open %*
goto end

:missing
echo Python was not found. Install Python 3.10+ and run:
echo     python server.py --open
pause
exit /b 1

:end
endlocal
