; Per-user installer: needs no administrator. Uninstalling keeps the company data.
[Setup]
AppId={{6E0D3C55-6C0F-4C7E-9A55-3B8C1D6F2A10}
AppName=Cauce
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\Cauce
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=Cauce-{#Version}-windows-x64
SetupIconFile=icono.ico
UninstallDisplayIcon={app}\cauce.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "..\dist\cauce\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Cauce"; Filename: "{app}\cauce.exe"
Name: "{userdesktop}\Cauce"; Filename: "{app}\cauce.exe"

[Run]
Filename: "{app}\cauce.exe"; Description: "Abrir Cauce"; Flags: nowait postinstall skipifsilent

[Messages]
ConfirmUninstall=Se quitará el programa. Tus datos se conservan en tu carpeta personal. ¿Continuar?
