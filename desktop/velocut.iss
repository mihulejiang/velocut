; VeloCut desktop installer (Inno Setup 6). Built by desktop/build.py, which passes AppVersion, StageDir and OutputDir.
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
SetupIconFile={#StageDir}\velocut.ico
UninstallDisplayIcon={app}\velocut.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
#if FileExists(StageDir + "\app\LICENSE")
LicenseFile={#StageDir}\app\LICENSE
#endif

[Languages]
; Inno Setup ships no official Simplified Chinese messages file, so the wizard is in English.
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start VeloCut when I sign in to Windows"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VeloCut"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\app\desktop\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\velocut.ico"
Name: "{autodesktop}\VeloCut"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\app\desktop\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\velocut.ico"; Tasks: desktopicon
Name: "{userstartup}\VeloCut"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\app\desktop\launcher.py"" --no-browser"; WorkingDir: "{app}"; IconFilename: "{app}\velocut.ico"; Tasks: autostart

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-I ""{app}\app\desktop\launcher.py"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,VeloCut}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
