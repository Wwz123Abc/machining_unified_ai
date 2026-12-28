@echo off
title Machining Unified AI (127.0.0.1:8010)
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtualenv not found: %~dp0.venv\Scripts\python.exe
    pause
    exit /b 1
)

set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1

echo ========================================================
echo   Machining Unified AI - Local Server Starting...
echo   Home:        http://127.0.0.1:8010/
echo   Text-to-CAD: http://127.0.0.1:8010/text-to-cad
echo   Press Ctrl+C to stop
echo ========================================================
echo.

".venv\Scripts\python.exe" -m uvicorn machining_unified.api.service:app --host 127.0.0.1 --port 8010
echo.
echo [INFO] Server exited with code %ERRORLEVEL%.
pause
