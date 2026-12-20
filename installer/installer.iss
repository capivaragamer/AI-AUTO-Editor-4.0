; Inno Setup 6 — instalador do AI AUTO EDITOR (compilado pelo build_exe.ps1)
#ifndef AppVersion
  #define AppVersion "4.0.0"
#endif
[Setup]
AppId={{6D1A8E2C-5C3B-4B8E-9E4E-0C4F1B7A5D10}
AppName=AI AUTO EDITOR
AppVersion={#AppVersion}
AppPublisher=Capivara Sulista
DefaultDirName={autopf}\AI AUTO EDITOR
DefaultGroupName=AI AUTO EDITOR
UninstallDisplayIcon={app}\AIAutoEditor.exe
SetupIconFile=..\resources\icons\app.ico
OutputDir=..\dist
OutputBaseFilename=AIAutoEditor-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"
[Files]
Source: "..\dist\AIAutoEditor\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
[Icons]
Name: "{group}\AI AUTO EDITOR"; Filename: "{app}\AIAutoEditor.exe"
Name: "{autodesktop}\AI AUTO EDITOR"; Filename: "{app}\AIAutoEditor.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\AIAutoEditor.exe"; Description: "Abrir o AI AUTO EDITOR"; Flags: nowait postinstall skipifsilent
