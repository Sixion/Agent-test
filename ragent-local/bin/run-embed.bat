@echo off
rem Local embedding server (Qwen3-Embedding-0.6B via fastembed, port 11434)
cd /d "%~dp0..\embed-server"
if not exist "%~dp0..\logs" mkdir "%~dp0..\logs"
if exist "%~dp0..\.env" for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%~dp0..\.env") do set "%%a=%%b"
set "HF_HUB_OFFLINE=1"
set "PYTHONUNBUFFERED=1"
".venv\Scripts\python.exe" -u server.py > "%~dp0..\logs\embed.log" 2>&1
