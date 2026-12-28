@echo off
setlocal EnableExtensions
title ragent start-all
set "ROOT=%~dp0"
set "BIN=%ROOT%bin"
set "LOGS=%ROOT%logs"
if not exist "%LOGS%" mkdir "%LOGS%"

rem ---------- 0. load .env ----------
if exist "%ROOT%.env" (
  for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%ROOT%.env") do (
    if not "%%~a"=="" set "%%a=%%b"
  )
)
if not defined ZHIPU_API_KEY echo [warn] ZHIPU_API_KEY is empty - copy .env.example to .env and fill it in

rem ---------- 1. Docker Desktop ----------
docker info >nul 2>&1
if not errorlevel 1 goto :docker_ok
echo [1/6] Docker is not running, launching Docker Desktop ...
if exist "C:\Program Files\Docker\Docker\Docker Desktop.exe" (
  start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe"
) else (
  echo [error] Docker Desktop not found in default path
  pause
  exit /b 1
)
set "DOCKER_OK="
for /l %%i in (1,1,60) do (
  if not defined DOCKER_OK (
    docker info >nul 2>&1
    if not errorlevel 1 set "DOCKER_OK=1"
    if not defined DOCKER_OK ping -n 3 127.0.0.1 >nul
  )
)
if not defined DOCKER_OK (
  echo [error] Docker still not ready after 120s. Open Docker Desktop manually and run this script again.
  pause
  exit /b 1
)
:docker_ok
echo [1/6] Docker is ready

rem ---------- 2. dependency containers ----------
echo [2/6] Starting dependency containers ...
pushd "%ROOT%"
docker compose up -d
if errorlevel 1 (
  echo [error] docker compose up failed
  popd
  pause
  exit /b 1
)
popd
set "PG_OK="
for /l %%i in (1,1,60) do (
  if not defined PG_OK (
    for /f "delims=" %%s in ('docker inspect --format "{{.State.Health.Status}}" ragent-postgres 2^>nul') do if "%%s"=="healthy" set "PG_OK=1"
    if not defined PG_OK ping -n 3 127.0.0.1 >nul
  )
)
if not defined PG_OK (
  echo [error] postgres is not healthy, check: docker logs ragent-postgres
  pause
  exit /b 1
)
echo       postgres is healthy

rem ---------- 3. embedding server ----------
call :portup 11434
if not errorlevel 1 (
  echo [3/6] Embedding server already running
  goto :embed_ok
)
echo [3/6] Starting local embedding server ...
start "ragent-embed" /min "%BIN%\run-embed.bat"
call :waitport 11434 60
if errorlevel 1 (
  echo [error] embedding server not ready, see %LOGS%\embed.log
  pause
  exit /b 1
)
:embed_ok

rem ---------- 4. mcp server ----------
call :portup 9099
if not errorlevel 1 (
  echo [4/6] MCP server already running
  goto :mcp_ok
)
echo [4/6] Starting MCP server ...
start "ragent-mcp" /min "%BIN%\run-mcp.bat"
call :waitport 9099 60
if errorlevel 1 (
  echo [error] MCP server not ready, see %LOGS%\mcp.log
  pause
  exit /b 1
)
:mcp_ok

rem ---------- 5. backend ----------
call :portup 9090
if not errorlevel 1 (
  echo [5/6] Backend already running
  goto :backend_ok
)
echo [5/6] Starting backend ...
start "ragent-backend" /min "%BIN%\run-backend.bat"
call :waitport 9090 90
if errorlevel 1 (
  echo [error] backend not ready, see %LOGS%\backend.log
  pause
  exit /b 1
)
:backend_ok

rem ---------- 6. frontend ----------
call :portup 5173
if not errorlevel 1 (
  echo [6/6] Frontend already running
  goto :frontend_ok
)
echo [6/6] Starting frontend ...
start "ragent-frontend" /min "%BIN%\run-frontend.bat"
call :waitport 5173 60
if errorlevel 1 (
  echo [error] frontend not ready, see %LOGS%\frontend.log
  pause
  exit /b 1
)
:frontend_ok

echo.
echo ======================================================
echo   ragent is UP
echo     UI       : http://127.0.0.1:5173   (admin / admin)
echo     Backend  : http://127.0.0.1:9090
echo     MCP      : http://127.0.0.1:9099
echo     Embed    : http://127.0.0.1:11434
echo     Logs     : %LOGS%
echo   Stop: run stop-all.bat
echo ======================================================
echo.
pause
exit /b 0

rem ================= helpers =================
:portup
netstat -ano 2>nul | findstr /c:":%~1 " | findstr /c:"LISTENING" >nul
exit /b %errorlevel%

:waitport
set "WP_N=0"
:wp_loop
call :portup %~1
if not errorlevel 1 exit /b 0
set /a WP_N+=1
if %WP_N% GEQ %~2 exit /b 1
ping -n 2 127.0.0.1 >nul
goto :wp_loop
