MEDIA MANAGER - WINDOWS BUILD NOTES
Copyright (C) 2026 Made by Aadhinath.

This is a single-application project. MediaManager.pyw is the one application entry point;
MediaManager.spec packages it as one windowed executable named "Media Manager.exe".
The installer script creates "Media Manager Setup.exe" and installs the app icon.

BUILD REQUIREMENTS (Windows 11 x64):
- Python 3.11 or 3.12 x64 available as `python`
- Inno Setup 6
- Internet connection for Python build packages

BUILD:
1. Extract this folder to a writable location.
2. Run BUILD_WINDOWS.bat.
3. Outputs: dist\Media Manager.exe and installer\Media Manager Setup.exe.

NOTES:
- The build script deliberately creates one app executable, not one EXE per Python module.
- Windows Open With registration uses the packaged executable and AppIcon.ico, never python.exe.
- The user can enable/disable Open With from the application's existing player/settings control.
- This Linux-side preparation validates Python syntax only; the Windows EXE and Inno installer must
  be built and tested on Windows. VLC's native libVLC runtime and Demucs/PyTorch models are not
  bundled by this build script; the current source expects VLC installed and installs AI packages
  at runtime. Do not advertise those as fully self-contained until separately bundled/tested.
