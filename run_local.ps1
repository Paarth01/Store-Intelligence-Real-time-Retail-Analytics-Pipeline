# Store Intelligence Local Runner
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  🏪 Store Intelligence Local Service  " -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "🚀 Launching FastAPI server in a new window..." -ForegroundColor Green

# Start the uvicorn server in a separate window
Start-Process -FilePath ".\venv\Scripts\uvicorn.exe" -ArgumentList "app.main:app --host 0.0.0.0 --port 8000"

# Wait 2 seconds for server initialization
Start-Sleep -Seconds 2

Write-Host "🌐 Opening dashboard in default web browser..." -ForegroundColor Yellow
Start-Process "http://localhost:8000/dashboard"

Write-Host ""
Write-Host "✅ Server is active. Close the separate server window to terminate service." -ForegroundColor Green
