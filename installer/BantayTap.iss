; Bantay Tap installer (Inno Setup 6). Build-Installer.bat compiles this after the app is built.
#define AppName "Bantay Tap"
#define AppVersion "0.9.1"
#define AppPublisher "Kleis Technology"
#define AppExe "BantayTap.exe"

[Setup]
AppId={{6B1F2D7A-4C2E-4E71-9A0B-B4A7A1E0C2D5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=BantayTap-Setup-{#AppVersion}
SetupIconFile=bantaytap.ico
UninstallDisplayIcon={app}\{#AppExe}
WizardStyle=modern
WizardImageFile=wizard-large.bmp
WizardSmallImageFile=wizard-small.bmp
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Put a Bantay Tap icon on the desktop"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Bantay Tap automatically when Windows starts (recommended for the gate computer)"; GroupDescription: "Shortcuts:"
Name: "firewall"; Description: "Let teachers' phones and the library or canteen open the dashboard over the school WiFi"; GroupDescription: "Network:"

[Dirs]
; the database and backups live here, writable by every user of this computer
Name: "{commonappdata}\BantayTap"; Permissions: users-modify

[Files]
Source: "..\dist\BantayTap\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\sample-students.csv"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; DestName: "README.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\Bantay Tap"; Filename: "{app}\{#AppExe}"
Name: "{group}\Stop Bantay Tap"; Filename: "{app}\{#AppExe}"; Parameters: "--stop"
Name: "{group}\Data and backups folder"; Filename: "{commonappdata}\BantayTap"
Name: "{group}\Uninstall Bantay Tap"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Bantay Tap"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{commonstartup}\Bantay Tap"; Filename: "{app}\{#AppExe}"; Tasks: startup

[Run]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Bantay Tap"" dir=in action=allow program=""{app}\{#AppExe}"" enable=yes profile=private,domain"; Flags: runhidden; Tasks: firewall
Filename: "{app}\{#AppExe}"; Description: "Open Bantay Tap now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#AppExe}"; Parameters: "--stop"; Flags: runhidden; RunOnceId: "StopApp"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Bantay Tap"""; Flags: runhidden; RunOnceId: "DelFirewall"

[Messages]
FinishedLabel=Bantay Tap is installed. The data and daily backups are kept in C:\ProgramData\BantayTap and are not removed if you uninstall.
