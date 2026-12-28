@echo off
rem ragent MCP server (port 9099)
cd /d "%~dp0..\..\ragent"
if not exist "%~dp0..\logs" mkdir "%~dp0..\logs"
java -jar mcp-server\target\mcp-server-0.0.1-SNAPSHOT.jar > "%~dp0..\logs\mcp.log" 2>&1
