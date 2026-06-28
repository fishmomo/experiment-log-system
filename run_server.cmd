@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHON_EXE=C:\Users\YUJIE\.conda\envs\byw_py314\python.exe"
set "OUT_LOG=%~dp0server.out.log"
set "ERR_LOG=%~dp0server.err.log"
set "HOST=127.0.0.1"
set "PORT=28020"
set "PYTHONUTF8=1"

echo ==================================================>>"%OUT_LOG%"
echo [%date% %time%] Starting experiment log system>>"%OUT_LOG%"
echo Working directory: %cd%>>"%OUT_LOG%"
echo URL: http://%HOST%:%PORT%>>"%OUT_LOG%"

powershell.exe -NoProfile -Command "try { $client = New-Object Net.Sockets.TcpClient('%HOST%', %PORT%); $client.Close(); exit 0 } catch { exit 1 }" >nul 2>nul
if "%ERRORLEVEL%"=="0" (
  echo Service is already running at http://%HOST%:%PORT%
  echo Service is already running at http://%HOST%:%PORT%>>"%OUT_LOG%"
  echo.
  echo If the page looks old, stop the existing service first, then run this script again.
  pause
  exit /b 0
)

if not exist "%PYTHON_EXE%" (
  echo Python executable not found: %PYTHON_EXE%>>"%ERR_LOG%"
  echo Python executable not found:
  echo %PYTHON_EXE%
  echo.
  echo See log: %ERR_LOG%
  pause
  exit /b 1
)

echo Service URL: http://%HOST%:%PORT%
echo Output log: %OUT_LOG%
echo Error log: %ERR_LOG%
echo Press Ctrl+C to stop the service.
echo.

"%PYTHON_EXE%" -m uvicorn app:app --host %HOST% --port %PORT% 1>>"%OUT_LOG%" 2>>"%ERR_LOG%"
set "EXIT_CODE=%ERRORLEVEL%"

echo [%date% %time%] Service exited with code %EXIT_CODE%>>"%OUT_LOG%"
echo.
echo Service exited with code %EXIT_CODE%.
echo See logs:
echo   %OUT_LOG%
echo   %ERR_LOG%
pause
exit /b %EXIT_CODE%
