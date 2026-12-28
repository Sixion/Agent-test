@echo off
setlocal EnableExtensions
title ragent stop-all
for %%P in (5173 9090 9099 11434) do call :killport %%P
pushd "%~dp0"
docker compose stop >nul 2>&1
popd
echo [ragent] app services stopped; containers stopped (data kept).
echo [ragent] Run start-all.bat to start again.
exit /b 0

:killport
for /f "tokens=5" %%a in ('netstat -ano 2^>nul ^| findstr /c:":%~1 " ^| findstr /c:"LISTENING"') do (
  taskkill /F /PID %%a >nul 2>&1
)
exit /b 0
