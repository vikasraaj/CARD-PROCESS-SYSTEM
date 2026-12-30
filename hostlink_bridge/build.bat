@echo off
rem Build HostLinkBridge.exe (single-file C++17 program).
rem Prefer MinGW g++ (no generator setup); fall back to CMake.
cd /d "%~dp0"
where g++ >nul 2>&1
if not errorlevel 1 (
    g++ -std=c++17 -O2 -Wall -Wextra -o HostLinkBridge.exe src\main.cpp -lws2_32 || exit /b 1
    echo Built: hostlink_bridge\HostLinkBridge.exe
    exit /b 0
)
where cmake >nul 2>&1
if errorlevel 1 (
    echo ERROR: neither g++ nor cmake found on PATH.
    exit /b 1
)
cmake -S . -B build || exit /b 1
cmake --build build --config Release || exit /b 1
if exist build\Release\HostLinkBridge.exe copy /Y build\Release\HostLinkBridge.exe HostLinkBridge.exe >nul
if exist build\HostLinkBridge.exe copy /Y build\HostLinkBridge.exe HostLinkBridge.exe >nul
echo Built: hostlink_bridge\HostLinkBridge.exe
