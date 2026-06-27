@echo off
cd /d "%~dp0"
"C:\Users\YUJIE\.conda\envs\byw_py314\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8000
