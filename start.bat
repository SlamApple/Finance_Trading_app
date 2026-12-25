@echo off
rem Starts the trading platform: API (127.0.0.1:8000) and dashboard (http://127.0.0.1:5173).
rem Starts in TEST mode without any API token (TP_OPEN_TEST_MODE). The admin token is only needed
rem when switching to ACTIVE: add TP_ADMIN_TOKEN to backend\.env and restart.
rem First run: creates backend\.venv, installs dependencies and writes backend\.env.
rem Profit is never guaranteed; see README.md for the disclaimer.
setlocal
set "ROOT=%~dp0"
set "BACKEND=%ROOT%backend"
set "FRONTEND=%ROOT%frontend"
set "PY=%BACKEND%\.venv\Scripts\python.exe"

where python >nul 2>nul || (echo Python was not found on PATH. & goto :fail)
where npm >nul 2>nul || (echo Node.js/npm was not found on PATH. & goto :fail)

if not exist "%PY%" (
    echo Creating Python virtual environment...
    python -m venv "%BACKEND%\.venv" || goto :fail
    "%PY%" -m pip install -r "%BACKEND%\requirements-dev.txt" || goto :fail
)

if not exist "%BACKEND%\.env" (
    echo Creating backend\.env for TEST mode ^(no API token needed^)...
    echo TP_OPEN_TEST_MODE=true> "%BACKEND%\.env"
)

if not exist "%FRONTEND%\node_modules\.bin\vite.cmd" (
    echo Installing frontend dependencies...
    pushd "%FRONTEND%"
    call npm install || (popd & goto :fail)
    popd
)

echo Starting API...
start "Trading API" /D "%BACKEND%" cmd /k ""%PY%" -m trading_platform.api"
echo Starting dashboard...
start "Trading Dashboard" /D "%FRONTEND%" cmd /k "npm run dev"

rem Wait until the dashboard and the API (through the dashboard proxy) answer, then open the browser.
set /a TRIES=0
:wait
curl -s -f -o nul http://127.0.0.1:5173/api/health && goto :ready
set /a TRIES+=1
if %TRIES% geq 60 (echo The application did not start within 60 seconds; check the two server windows. & goto :fail)
ping -n 2 127.0.0.1 >nul
goto :wait
:ready
start "" "http://127.0.0.1:5173"
exit /b 0

:fail
echo Start aborted.
pause
exit /b 1
