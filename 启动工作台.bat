@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe launch_workbench.py
) else (
  python launch_workbench.py
)
if errorlevel 1 pause
