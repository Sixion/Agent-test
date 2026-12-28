@echo off
rem ragent frontend Vite dev server (port 5173)
cd /d "%~dp0..\..\ragent\frontend"
if not exist "%~dp0..\logs" mkdir "%~dp0..\logs"
npm run dev > "%~dp0..\logs\frontend.log" 2>&1
