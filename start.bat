@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
  python translator.py %*
) else (
  py translator.py %*
)
pause