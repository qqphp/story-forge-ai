@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=%~dp0.venv\Scripts\python.exe"

where node >nul 2>&1
if errorlevel 1 (
    echo Node.js was not found. Install Node.js and reopen this script.
    goto :failed
)
if not exist "node_modules\vite\bin\vite.js" (
    echo Frontend dependencies are missing. Run npm ci first.
    goto :failed
)
"%PYTHON%" -c "import uvicorn" >nul 2>&1
if errorlevel 1 (
    echo Python or uvicorn is missing. Install backend/requirements.txt first.
    goto :failed
)

powershell.exe -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort 3000,8000 -ErrorAction SilentlyContinue) { Write-Host 'Port 3000 or 8000 is already in use. Close the existing service before starting again.'; exit 1 }"
if errorlevel 1 goto :failed

start "StoryForge Backend - close to stop" /D "%~dp0" cmd /k ""%PYTHON%" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000"
start "StoryForge Frontend - close to stop" /D "%~dp0" cmd /k "node node_modules\vite\bin\vite.js --host 0.0.0.0"

powershell.exe -NoProfile -Command "$ErrorActionPreference = 'Stop'; $ready = $false; for ($i = 0; $i -lt 30; $i++) { try { $null = Invoke-WebRequest 'http://127.0.0.1:3000/' -UseBasicParsing -TimeoutSec 2; foreach ($url in @('http://127.0.0.1:8000/api/health', 'http://127.0.0.1:3000/api/health')) { $health = Invoke-RestMethod $url -TimeoutSec 2; if ($health.ok -ne $true -or $health.service -ne 'StoryForge AI') { throw 'Unexpected health response' } }; $ready = $true; break } catch { Start-Sleep -Seconds 1 } }; if (-not $ready) { Write-Host 'Startup check failed. Check the frontend and backend windows for errors.'; exit 1 }; Write-Host 'StoryForge is ready: http://127.0.0.1:3000/'"
if errorlevel 1 goto :failed

exit /b 0

:failed
pause
exit /b 1
