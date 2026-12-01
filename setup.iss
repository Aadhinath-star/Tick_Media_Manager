; Inno Setup script for the single Media Manager desktop application.
#define AppName "Media Manager"
#define AppExe "Media Manager.exe"
#define AppProgID "TICK.MediaManager.File"

[Setup]
AppId={{D9E83C61-8A7A-4B87-AE8D-2E79E6D4A210}
AppName={#AppName}
AppVersion=1.0.0
AppPublisher=Made by Aadhinath
AppCopyright=Copyright (C) 2026 Made by Aadhinath
DefaultDirName={autopf}\Media Manager
DefaultGroupName=Media Manager
UninstallDisplayIcon={app}\AppIcon.ico
SetupIconFile=AppIcon.ico
LicenseFile=LICENSE.txt
OutputDir=installer
OutputBaseFilename=Media Manager Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "AppIcon.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Media Manager"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\AppIcon.ico"
Name: "{autodesktop}\Media Manager"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\AppIcon.ico"

[Registry]
; Register one app ProgID and advertise supported media types. Do not steal defaults.
Root: HKCU; Subkey: "Software\Classes\.mp4\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.mkv\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.webm\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.mov\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.avi\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.m4v\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.mp3\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.m4a\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.wav\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.ogg\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.opus\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.flac\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.aac\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.aif\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.aiff\OpenWithProgids"; ValueType: none; ValueName: "{#AppProgID}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\{#AppProgID}"; ValueType: string; ValueName: ""; ValueData: "Media Manager media file"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\{#AppProgID}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "Media Manager"
Root: HKCU; Subkey: "Software\Classes\{#AppProgID}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\AppIcon.ico"
Root: HKCU; Subkey: "Software\Classes\{#AppProgID}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\Applications\{#AppExe}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\AppIcon.ico"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch Media Manager"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\AppIcon.ico"
