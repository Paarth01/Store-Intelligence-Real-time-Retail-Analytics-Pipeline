@echo off
title Store Intelligence Local Runner
echo ==========================================
echo   🏪 Store Intelligence Local Service
echo ==========================================
echo.
echo 🚀 Launching FastAPI server in a new window...
start "Store Intelligence Server" ".\venv\Scripts\uvicorn.exe" app.main:app --host 0.0.0.0 --port 8000
echo.
timeout /t 2 > nul
echo 🌐 Opening dashboard in default web browser...
start http://localhost:8000/dashboard
echo.
echo ✅ Server is active. Close the separate server terminal window to terminate service.
pause
