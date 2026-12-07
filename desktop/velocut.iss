; VeloCut desktop installer (Inno Setup 6). Built by desktop/build.py, which passes AppVersion, AppDir (the
; @electron/packager output folder), IconFile and OutputDir.
; Per-user install without admin rights. User data lives in %LOCALAPPDATA%\VeloCut and is kept on uninstall.

#ifndef AppVersion
  #error AppVersion is required
#endif

[Setup]
AppId={{3F2B8C71-5D44-4A0E-9C6B-2E7D1A8F4B93}
AppName=VeloCut
AppVersion={#AppVersion}
AppPublisher=VeloCut
DefaultDirName={localappdata}\Programs\VeloCut
DefaultGroupName=VeloCut
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=VeloCut-{#AppVersion}-windows-x64-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\VeloCut.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
#if FileExists(AppDir + "\resources\velocut\app\LICENSE")
LicenseFile={#AppDir}\resources\velocut\app\LICENSE
#endif

[Languages]
; Inno Setup ships no official Simplified Chinese messages file, so the wizard is in English.
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start VeloCut when I sign in to Windows"; Flags: unchecked

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VeloCut"; Filename: "{app}\VeloCut.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\VeloCut"; Filename: "{app}\VeloCut.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\VeloCut"; Filename: "{app}\VeloCut.exe"; WorkingDir: "{app}"; Tasks: autostart

[Registry]
; velocut:// app links (desktop/electron/main.js): Windows starts VeloCut.exe with the link as an argument.
Root: HKCU; Subkey: "Software\Classes\velocut"; ValueType: string; ValueName: ""; ValueData: "URL:VeloCut Protocol"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\velocut"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\velocut\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\VeloCut.exe"",0"
Root: HKCU; Subkey: "Software\Classes\velocut\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\VeloCut.exe"" ""%1"""

[Run]
Filename: "{app}\VeloCut.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,VeloCut}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\resources"
