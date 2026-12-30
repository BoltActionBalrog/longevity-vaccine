@echo off
REM Command-line build of uimod.dll from the SAME Visual Studio project the IDE uses
REM (uimod.vcxproj), so CLI and IDE builds are identical. Win32/x86 only -- terranx.exe
REM is a 32-bit process. No system PATH dependency; MSBuild is sourced from the VS install.
REM Usage: build.bat [Debug|Release]   (default Release)
setlocal

set "CONFIG=%~1"
if "%CONFIG%"=="" set "CONFIG=Release"

set "VS=C:\Program Files\Microsoft Visual Studio\2022\Community"
set "MSBUILD=%VS%\MSBuild\Current\Bin\MSBuild.exe"
if not exist "%MSBUILD%" ( echo [build] MSBuild not found: "%MSBUILD%" & exit /b 1 )

REM Under the machine's one run lock (work\scripts\run_lock.py: one heavy run of this repo at a time), where a
REM working Python and that script are present; else as it always built. Every path stays inside quotes.
set "RUNLOCK=%~dp0..\..\work\scripts\run_lock.py"
if not exist "%RUNLOCK%" goto unlocked
py -c "" >nul 2>nul || goto unlocked

py "%RUNLOCK%" run --what "the DLL build" --processes 1 -- "%MSBUILD%" "%~dp0uimod.vcxproj" /nologo /v:minimal ^
    /p:Configuration=%CONFIG% /p:Platform=Win32 || exit /b 1
goto built

:unlocked
"%MSBUILD%" "%~dp0uimod.vcxproj" /nologo /v:minimal ^
    /p:Configuration=%CONFIG% /p:Platform=Win32 || exit /b 1

:built
echo.
echo [build] Output: "%~dp0build\%CONFIG%\uimod.dll"
