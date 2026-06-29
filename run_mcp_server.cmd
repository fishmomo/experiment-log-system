@echo off
setlocal
cd /d "%~dp0"
if not exist "tmp" mkdir "tmp"
echo [%date% %time%] starting MCP stdio server>>"tmp\mcp_server.err.log"
conda run -n byw_py314 python mcp_server.py 2>>"tmp\mcp_server.err.log"
set EXIT_CODE=%ERRORLEVEL%
if not "%EXIT_CODE%"=="0" (
  echo MCP service exited with code %EXIT_CODE%. See tmp\mcp_server.err.log
  pause
)
exit /b %EXIT_CODE%
