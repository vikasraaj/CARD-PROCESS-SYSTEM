@echo off
rem Build the single-file EXE: dist\CardProcessSystem.exe
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean CardProcessSystem.spec
if errorlevel 1 (
    echo.
    echo BUILD FAILED
    exit /b 1
)
for /f "delims=" %%v in ('python -c "from app.state import APP_VERSION; print(APP_VERSION)"') do set "APPVER=%%v"
if defined APPVER copy /Y "dist\CardProcessSystem.exe" "dist\CardProcessSystem_v%APPVER%.exe" >nul
echo.
echo Built: dist\CardProcessSystem.exe
if defined APPVER echo Versioned copy: dist\CardProcessSystem_v%APPVER%.exe
