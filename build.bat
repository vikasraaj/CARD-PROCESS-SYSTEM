@echo off
rem Build the single-file EXE: dist\CardProcessSystem.exe
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean CardProcessSystem.spec
if errorlevel 1 (
    echo.
    echo BUILD FAILED
    exit /b 1
)
echo.
echo Built: dist\CardProcessSystem.exe
