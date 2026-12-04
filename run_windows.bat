@echo off
setlocal EnableExtensions DisableDelayedExpansion

REM ================================================================================
REM NotebookLM Mini - 1-Click Launcher (Windows)
REM Creates the virtual environment, installs dependencies, and starts the server.
REM ================================================================================

title NotebookLM Mini Launcher
chcp 65001 >nul
set "ROOT=%~dp0"
cd /d "%ROOT%"
if errorlevel 1 goto :ROOT_FAILED

set "PYTHONPATH=%ROOT%"
set "PYTHONUNBUFFERED=1"
REM Prevent an inherited PYTHONINSPECT=1 from opening a Python prompt after -c/-m.
set "PYTHONINSPECT="

echo.
echo ========================================================================
echo          NotebookLM Mini - 1-Click Launcher (Windows)
echo ========================================================================
echo.

REM Reopen the UI immediately if NotebookLM is already running.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\open_frontend.ps1" -CheckExisting
if not errorlevel 1 goto :EXIT_OK

set "UVICORN_RELOAD="
if /i "%~1"=="--reload" set "UVICORN_RELOAD=--reload"

REM -----------------------------------------------------------------------------
REM 1. Find a compatible Python interpreter.
REM -----------------------------------------------------------------------------
REM Reuse the project environment first; Python installed by uv may not be on PATH.
set "RUN_PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%RUN_PY%" goto :FIND_SYSTEM_PYTHON
"%RUN_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 goto :VENV_PYTHON_OLD
echo [1/5] Python: existing project .venv
goto :VENV_READY

:FIND_SYSTEM_PYTHON
set "SYSTEM_PY="
set "SYSTEM_PY_ARGS="

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "SYSTEM_PY=python"
if defined SYSTEM_PY goto :PYTHON_FOUND

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "SYSTEM_PY=py"
    set "SYSTEM_PY_ARGS=-3"
)
if defined SYSTEM_PY goto :PYTHON_FOUND

REM Check common per-user and system-wide Python install locations.
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "SYSTEM_PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "SYSTEM_PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "SYSTEM_PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "%ProgramFiles%\Python311\python.exe" set "SYSTEM_PY=%ProgramFiles%\Python311\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "%ProgramFiles%\Python312\python.exe" set "SYSTEM_PY=%ProgramFiles%\Python312\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "%ProgramFiles%\Python313\python.exe" set "SYSTEM_PY=%ProgramFiles%\Python313\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "C:\Python311\python.exe" set "SYSTEM_PY=C:\Python311\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "C:\Python312\python.exe" set "SYSTEM_PY=C:\Python312\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
if exist "C:\Python313\python.exe" set "SYSTEM_PY=C:\Python313\python.exe"
if defined SYSTEM_PY goto :PYTHON_FOUND
goto :PYTHON_NOT_FOUND

:PYTHON_FOUND
echo [1/5] Python: %SYSTEM_PY% %SYSTEM_PY_ARGS%

REM -----------------------------------------------------------------------------
REM 2. Create and activate the project virtual environment.
REM -----------------------------------------------------------------------------
set "RUN_PY=%ROOT%.venv\Scripts\python.exe"
if exist "%RUN_PY%" goto :VENV_READY

echo [2/5] Creating the virtual environment (.venv)...
"%SYSTEM_PY%" %SYSTEM_PY_ARGS% -m venv "%ROOT%.venv"
if errorlevel 1 goto :VENV_CREATE_FAILED
if not exist "%RUN_PY%" goto :VENV_CREATE_FAILED

:VENV_READY
set "VIRTUAL_ENV="
call "%ROOT%.venv\Scripts\activate.bat"
if not defined VIRTUAL_ENV goto :VENV_ACTIVATE_FAILED

"%RUN_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 goto :VENV_PYTHON_OLD
echo [2/5] Virtual environment (.venv) is ready.

REM -----------------------------------------------------------------------------
REM 3. Check and install backend dependencies.
REM -----------------------------------------------------------------------------
echo [3/5] Checking backend dependencies...
"%RUN_PY%" -c "import fastapi, uvicorn, qdrant_client, sentence_transformers, edge_tts, markitdown, pytesseract" >nul 2>&1
if not errorlevel 1 goto :BACKEND_DEPS_READY

echo.
echo ========================================================================
echo Missing backend dependencies. Installing requirements.txt...
echo This may take several minutes on the first launch.
echo ========================================================================
echo.
"%RUN_PY%" -m pip install --upgrade pip
if errorlevel 1 goto :INSTALL_FAILED
"%RUN_PY%" -m pip install -r "%ROOT%requirements.txt"
if errorlevel 1 goto :INSTALL_FAILED
echo [3/5] Backend dependencies installed.

:BACKEND_DEPS_READY
"%RUN_PY%" -c "import pydub, gtts" >nul 2>&1
if not errorlevel 1 goto :FRONTEND_CHECK
"%RUN_PY%" -m pip install pydub gtts
if errorlevel 1 goto :INSTALL_FAILED

REM -----------------------------------------------------------------------------
REM 4. Ensure the React frontend has a production build.
REM -----------------------------------------------------------------------------
:FRONTEND_CHECK
if exist "%ROOT%frontend\dist\index.html" goto :FRONTEND_READY
echo [4/5] Frontend build not found. Checking npm...
where npm >nul 2>&1
if errorlevel 1 goto :NPM_MISSING
echo [4/5] Building the React frontend...
call :BUILD_FRONTEND
if errorlevel 1 goto :BUILD_FAILED

:FRONTEND_READY
echo [4/5] Frontend is ready.

REM -----------------------------------------------------------------------------
REM 5. Check the port and start the FastAPI application.
REM -----------------------------------------------------------------------------
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$c=New-Object Net.Sockets.TcpClient; try{$c.Connect('127.0.0.1',8000); exit 0}catch{exit 1}finally{$c.Dispose()}" >nul 2>&1
if not errorlevel 1 goto :PORT_IN_USE

echo [5/5] Starting the backend at http://localhost:8000 ...
echo The browser will open automatically when the frontend is ready.
echo Keep this window open. Press Ctrl+C to stop the application.
start "NotebookLM Ready Check" /b powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\open_frontend.ps1"
"%RUN_PY%" -m uvicorn src.api.api:app --host 127.0.0.1 --port 8000 %UVICORN_RELOAD%
if not errorlevel 1 goto :EXIT_OK
goto :SERVER_FAILED

REM Build the frontend in a subroutine so pushd/popd always restore the root.
:BUILD_FRONTEND
pushd "%ROOT%frontend"
if errorlevel 1 exit /b 1
if not exist "node_modules\.bin\vite.cmd" (
    echo Installing frontend dependencies...
    if exist "package-lock.json" (
        call npm ci
    ) else (
        call npm install
    )
    if errorlevel 1 (
        popd
        exit /b 1
    )
)
call npm run build
set "BUILD_EXIT=%ERRORLEVEL%"
popd
exit /b %BUILD_EXIT%

:ROOT_FAILED
echo.
echo ERROR: Could not change to the project directory:
echo        %ROOT%
pause
endlocal & exit /b 1

:PYTHON_NOT_FOUND
echo.
echo ERROR: Python 3.11 or newer was not found.
echo Install it from https://www.python.org/downloads/ and enable Add Python to PATH.
pause
endlocal & exit /b 1

:VENV_CREATE_FAILED
echo.
echo ERROR: Could not create the .venv virtual environment.
echo Check Python installation and write permissions, then try again.
pause
endlocal & exit /b 1

:VENV_ACTIVATE_FAILED
echo.
echo ERROR: Could not activate the .venv virtual environment.
pause
endlocal & exit /b 1

:VENV_PYTHON_OLD
echo.
echo ERROR: The existing .venv uses Python older than 3.11.
echo Rename or remove .venv, then run this launcher again.
pause
endlocal & exit /b 1

:INSTALL_FAILED
echo.
echo ERROR: Dependency installation failed.
echo Check Internet access, write permissions, and the pip output above.
pause
endlocal & exit /b 1

:BUILD_FAILED
echo.
echo ERROR: Frontend build failed. Check Node.js/npm and the output above.
pause
endlocal & exit /b 1

:NPM_MISSING
echo.
echo ERROR: frontend\dist\index.html is missing and npm was not found.
echo Install Node.js LTS, then run this launcher again.
pause
endlocal & exit /b 1

:PORT_IN_USE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\open_frontend.ps1" -TimeoutSeconds 5
if not errorlevel 1 goto :EXIT_OK
echo.
echo ERROR: Port 8000 is already in use. Stop the other service and try again.
pause
endlocal & exit /b 1

:SERVER_FAILED
echo.
echo ERROR: The backend stopped unexpectedly.
echo Check the Python traceback above and the dependency configuration.
pause
endlocal & exit /b 1

:EXIT_OK
endlocal & exit /b 0
