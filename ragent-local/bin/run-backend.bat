@echo off
rem ragent backend (port 9090), loads config from ragent-local\config
cd /d "%~dp0..\..\ragent"
if not exist "%~dp0..\logs" mkdir "%~dp0..\logs"
if exist "%~dp0..\.env" for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%~dp0..\.env") do set "%%a=%%b"
for %%I in ("%~dp0..\config") do set "CFG=%%~fI"
set "CFG=%CFG:\=/%"
java -jar bootstrap\target\bootstrap-0.0.1-SNAPSHOT.jar "--spring.config.additional-location=file:%CFG%/" > "%~dp0..\logs\backend.log" 2>&1
