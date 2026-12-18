@echo off
chcp 65001 >nul
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
where pythonw >nul 2>nul
if errorlevel 1 goto fallback
start "" pythonw -m aidetector gui %*
exit /b 0
:fallback
python -m aidetector gui %*
if errorlevel 1 pause
