@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -X utf8 douyin_export_enhanced.py --skip-favorites
if errorlevel 1 goto fail
pause
exit /b 0

:fail
echo Task failed. See the message above.
pause
exit /b 1
