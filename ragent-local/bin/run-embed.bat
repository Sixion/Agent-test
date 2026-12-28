@echo off
rem Local retrieval server (Embedding + Rerank via fastembed, port 11434)
cd /d "%~dp0..\embed-server"
if not exist "%~dp0..\logs" mkdir "%~dp0..\logs"
if exist "%~dp0..\.env" for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%~dp0..\.env") do set "%%a=%%b"
set "MODELS=%~dp0..\embed-server\models"
if exist "%MODELS%\models--Qdrant--Qwen3-Embedding-0.6B-onnx" if exist "%MODELS%\models--onnx-community--bge-reranker-v2-m3-ONNX" (
  set "HF_HUB_OFFLINE=1"
) else (
  rem models not cached yet: allow download from mirror (or run scripts\download_models.py first)
  set "HF_ENDPOINT=https://hf-mirror.com"
)
set "PYTHONUNBUFFERED=1"
".venv\Scripts\python.exe" -u server.py > "%~dp0..\logs\embed.log" 2>&1
