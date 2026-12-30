@echo off
REM ============================================================================
REM Launch the PRISTINE PRACX base (terranx_PRACX.exe.bak, MD5 2d0b1438) at
REM 3840x2160, for comparing what the unmodified game draws. Our patched
REM terranx_PRACX.exe is NEVER touched.
REM
REM It refreshes a playable copy "terranx_pristine.exe" straight from the .bak each
REM run, then hands that exe to run-at-resolution.ps1 (which safely swaps the ini
REM resolution and restores it on exit). The desktop "Pristine" shortcut runs this.
REM ============================================================================
setlocal
call "%~dp0game-path.bat"
set "SRC=%GAME_DIR%\terranx_PRACX.exe.bak"
set "DST=%GAME_DIR%\terranx_pristine.exe"
if not exist "%SRC%" (
  echo [error] pristine base not found: "%SRC%"
  pause
  exit /b 1
)
echo [info] refreshing pristine copy from .bak ...
copy /Y "%SRC%" "%DST%" >nul
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-at-resolution.ps1" -Width 3840 -Height 2160 -GameDir "%GAME_DIR%" -GameExe "terranx_pristine.exe"
pause
endlocal
