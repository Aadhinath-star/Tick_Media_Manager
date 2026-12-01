@echo off
setlocal
cd /d "%~dp0"
title MEDIA MANAGER - Release Build
echo.
echo =========================================================
echo   MEDIA MANAGER - Windows Release Build
echo   (C) 2026 Made by Aadhinath
echo =========================================================
echo.

set "PYTHON=python"
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found on PATH.
    goto :error
)

echo [1/5] Checking project files...
for %%F in ("MediaManager.pyw" "MediaManager.spec" "AppIcon.ico" "setup.iss" "make_ico.py") do (
    if not exist "%%~F" (
        echo [ERROR] Required file missing: %%~F
        goto :error
    )
)

if not exist "assets" mkdir "assets"
if not exist "assets\README.txt" (
    >"assets\README.txt" echo Optional application assets can be placed in this folder.
)
if not exist "LICENSE.txt" (
    >"LICENSE.txt" echo MEDIA MANAGER
    >>"LICENSE.txt" echo Copyright ^(C^) 2026 Made by Aadhinath.
    >>"LICENSE.txt" echo All rights reserved.
    >>"LICENSE.txt" echo.
    >>"LICENSE.txt" echo Third-party components retain their respective licenses.
)

echo [2/5] Installing build dependencies...
python -m pip install --upgrade pyinstaller customtkinter pillow yt-dlp python-vlc
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    goto :error
)

echo [3/5] Validating supplied AppIcon.ico...
python make_ico.py
if errorlevel 1 goto :error

echo [4/5] Building Media Manager.exe...
if exist "build" rmdir /s /q "build"
python -m PyInstaller --noconfirm --clean "MediaManager.spec"
if errorlevel 1 (
    echo [ERROR] PyInstaller failed. See the error above.
    goto :error
)
if not exist "dist\Media Manager.exe" (
    echo [ERROR] EXE was not created.
    goto :error
)

echo [5/5] Building installer...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC (
    for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
)
if not defined ISCC (
    echo [WARNING] Inno Setup 6 not found. EXE built; installer skipped.
    goto :success
)
if not exist "installer" mkdir "installer"
"%ISCC%" "setup.iss"
if errorlevel 1 (
    echo [ERROR] Inno Setup failed.
    goto :error
)
echo [SUCCESS] EXE and installer built.
echo   dist\Media Manager.exe
echo   installer\Media Manager Setup.exe
goto :success

:success
echo.
echo =========================================================
echo   BUILD FINISHED
echo =========================================================
pause
exit /b 0

:error
echo.
echo =========================================================
echo   BUILD FAILED - review the first error above
echo =========================================================
pause
exit /b 1
