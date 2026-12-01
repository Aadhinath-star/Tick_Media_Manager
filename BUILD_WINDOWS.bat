@echo off
setlocal
cd /d "%~dp0"
title Media Manager - Windows Release Build

 echo [1/6] Checking Python...
where python >nul 2>nul || (echo Python 3.11/3.12 x64 is required on the BUILD machine.& goto :fail)

 echo [2/6] Creating isolated build environment...
if not exist .build-venv python -m venv .build-venv
call .build-venv\Scripts\activate.bat || goto :fail

 echo [3/6] Installing build dependencies...
python -m pip install --upgrade pip
if errorlevel 1 goto :fail
python -m pip install pyinstaller customtkinter pillow yt-dlp python-vlc
if errorlevel 1 goto :fail

 echo [4/6] Validating icon and source...
python -m py_compile MediaManager.pyw
if errorlevel 1 goto :fail
python make_ico.py
if errorlevel 1 goto :fail

 echo [5/6] Building ONE application executable...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
python -m PyInstaller --noconfirm --clean MediaManager.spec
if errorlevel 1 goto :fail
if not exist "dist\Media Manager.exe" (echo EXE missing.& goto :fail)

 echo [6/6] Building installer...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
if not defined ISCC (echo Install Inno Setup 6 to create the Setup.exe.& goto :fail)
"%ISCC%" setup.iss
if errorlevel 1 goto :fail

echo.
echo SUCCESS: ONE application EXE and its installer were created.
echo dist\Media Manager.exe
echo installer\Media Manager Setup.exe
pause
exit /b 0
:fail
echo.
echo BUILD FAILED. Read the first error above.
pause
exit /b 1
