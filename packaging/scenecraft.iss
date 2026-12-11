; Inno Setup script: wraps dist\Scenecraft into a single Scenecraft-Setup.exe (per-user install, no admin rights needed)
[Setup]
AppName=Scenecraft
AppVersion=0.1.0
AppPublisher=Scenecraft
DefaultDirName={autopf}\Scenecraft
DefaultGroupName=Scenecraft
OutputDir=..\dist
OutputBaseFilename=Scenecraft-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayIcon={app}\Scenecraft.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "..\dist\Scenecraft\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Scenecraft"; Filename: "{app}\Scenecraft.exe"
Name: "{autodesktop}\Scenecraft"; Filename: "{app}\Scenecraft.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional tasks:"

[Run]
Filename: "{app}\Scenecraft.exe"; Description: "Launch Scenecraft"; Flags: nowait postinstall skipifsilent
