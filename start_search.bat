@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -c "import playwright.async_api, PIL.Image" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
)
start "" ".venv\Scripts\pythonw.exe" "search.py"
exit /b 0
:fail
echo Please install Python 3.10+ and Playwright.
pause
exit /b 1
