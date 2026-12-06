@echo off
REM ==============================================================================
REM Google NotebookLM Mini - Project CLI Manager (Windows)
REM Usage:
REM   manage.bat dev     - Chay moi truong phat trien (Auto reload)
REM   manage.bat health  - Kiem tra suc khoe toan bo he sinh thai
REM   manage.bat install - Cai dat toan bo dependencies (Python & Frontend)
REM   manage.bat build   - Bien dich Frontend React SPA vao production
REM   manage.bat clean   - Don dep cache (__pycache__, logs, temporary files)
REM   manage.bat autostart [on^|off^|status] - Run at Windows sign-in (current user)
REM ==============================================================================

chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
set "PYTHONUNBUFFERED=1"
REM Prevent an inherited PYTHONINSPECT=1 from opening a Python prompt.
set "PYTHONINSPECT="

REM Kich hoat moi truong ao neu co.
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)

set "COMMAND=%~1"
if "%COMMAND%"=="" set "COMMAND=help"

if /i "%COMMAND%"=="dev" goto :CMD_DEV
if /i "%COMMAND%"=="health" goto :CMD_HEALTH
if /i "%COMMAND%"=="install" goto :CMD_INSTALL
if /i "%COMMAND%"=="build" goto :CMD_BUILD
if /i "%COMMAND%"=="clean" goto :CMD_CLEAN
if /i "%COMMAND%"=="autostart" goto :CMD_AUTOSTART
if /i "%COMMAND%"=="help" goto :CMD_HELP

echo ❌ Lệnh không hợp lệ: %COMMAND%
goto :CMD_HELP

:CMD_DEV
call "%~dp0run_windows.bat" --reload
exit /b %ERRORLEVEL%

:CMD_HEALTH
echo 🔍 Đang chẩn đoán tình trạng hệ thống...
python -c "from src.api.routers.system import system_health_check; res = system_health_check(); print('\n=== KẾT QUẢ CHẨN ĐOÁN HỆ THỐNG ==='); print('Trạng thái tổng thể:', res.get('status', '').upper()); [print(('✅' if v.get('status') == 'healthy' else '⚠️'), '[' + k.upper() + ']:', v.get('message')) for k, v in res.get('components', {}).items()]; print('==================================\n')"
if errorlevel 1 exit /b 1
goto :EOF

:CMD_INSTALL
echo 📦 Đang cài đặt thư viện Backend từ requirements.txt...
python -m pip install --upgrade pip
if errorlevel 1 exit /b 1
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
echo 🎨 Đang cài đặt thư viện Frontend...
cd frontend
call npm install
if errorlevel 1 exit /b 1
cd ..
echo ✅ Đã cài đặt hoàn tất toàn bộ dependencies!
goto :EOF

:CMD_BUILD
echo 🔨 Đang biên dịch Frontend React SPA...
cd frontend
call npm run build
if errorlevel 1 (
    cd ..
    exit /b 1
)
cd ..
echo ✅ Build Frontend hoàn tất tại thư mục frontend/dist!
goto :EOF

:CMD_CLEAN
echo 🧹 Đang dọn dẹp cache và các tệp tạm thời...
for /d /r . %%d in (__pycache__) do @if exist "%%d" rd /s /q "%%d"
for /d /r . %%d in (.pytest_cache) do @if exist "%%d" rd /s /q "%%d"
if exist "storage\podcasts\temp_*" rd /s /q "storage\podcasts\temp_*"
if exist "storage\podcasts\gtts_*" rd /s /q "storage\podcasts\gtts_*"
echo ✅ Đã dọn dẹp sạch sẽ!
goto :EOF

:CMD_AUTOSTART
set "STARTUP_ACTION=%~2"
if not defined STARTUP_ACTION set "STARTUP_ACTION=status"
if /i "%STARTUP_ACTION%"=="on" goto :RUN_AUTOSTART
if /i "%STARTUP_ACTION%"=="off" goto :RUN_AUTOSTART
if /i "%STARTUP_ACTION%"=="status" goto :RUN_AUTOSTART
echo Usage: manage.bat autostart [on^|off^|status]
exit /b 1

:RUN_AUTOSTART
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows_startup.ps1" -Action "%STARTUP_ACTION%"
exit /b %ERRORLEVEL%

:CMD_HELP
echo ========================================================================
echo          🛠️  NOTEBOOKLM MINI - CLI MANAGER (WINDOWS)
echo ========================================================================
echo Cách dùng:
echo   manage.bat dev      : Khởi chạy máy chủ ở chế độ reload (Hot-reload)
echo   manage.bat health   : Tự chẩn đoán tình trạng hệ thống và AI models
echo   manage.bat install  : Cài đặt toàn bộ thư viện cần thiết
echo   manage.bat build    : Biên dịch lại giao diện Frontend React
echo   manage.bat clean    : Dọn dẹp bộ nhớ đệm và các tệp rác tạm thời
echo   manage.bat autostart on/off/status : Chay khi dang nhap Windows
echo ========================================================================
goto :EOF
