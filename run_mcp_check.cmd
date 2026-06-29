@echo off
setlocal
cd /d "%~dp0"
if not exist "tmp" mkdir "tmp"
echo Checking MCP service...
conda run -n byw_py314 python mcp_check.py 2>>"tmp\mcp_check.err.log"
set EXIT_CODE=%ERRORLEVEL%
if "%EXIT_CODE%"=="0" (
  echo.
  echo MCP check passed.
) else (
  echo.
  echo MCP check failed with code %EXIT_CODE%.
  echo See tmp\mcp_check.err.log
)
pause
exit /b %EXIT_CODE%
