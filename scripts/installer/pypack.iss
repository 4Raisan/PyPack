; PyPack Windows Installer (Inno Setup 6)
#ifndef AppVersion
  #define AppVersion "0.3.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\build\pyinstaller-onedir\PyPack"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\Release\Setup\Windows"
#endif

[Setup]
AppId={{9A6B5C2F-4F21-4A1D-9B7F-3E1F2D4E9C01}
AppName=PyPack
AppVersion={#AppVersion}
AppVerName=PyPack {#AppVersion}
AppPublisher=PyPack
AppPublisherURL=https://github.com/4Raisan/PyPack
AppSupportURL=https://github.com/4Raisan/PyPack
AppUpdatesURL=https://github.com/4Raisan/PyPack/releases
DefaultDirName={autopf}\PyPack
DefaultGroupName=PyPack
AllowNoIcons=yes
LicenseFile=..\..\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename=PyPack-{#AppVersion}-win64-setup
SetupIconFile=..\..\assets\pypack.ico
UninstallDisplayIcon={app}\PyPack.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesEnvironment=yes
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "addtopath"; Description: "Add PyPack CLI to your user PATH"; GroupDescription: "Command-line integration:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PyPack"; Filename: "{app}\PyPack.exe"; IconFilename: "{app}\PyPack.exe"
Name: "{group}\{cm:UninstallProgram,PyPack}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PyPack"; Filename: "{app}\PyPack.exe"; IconFilename: "{app}\PyPack.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PyPack.exe"; Description: "{cm:LaunchProgram,PyPack}"; Flags: nowait postinstall skipifsilent

[Code]
const
  EnvKey = 'Environment';

procedure AddToUserPath(Dir: string);
var
  CurrentPath: string;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', CurrentPath) then
    CurrentPath := '';
  if Pos(';' + Lowercase(Dir) + ';', ';' + Lowercase(CurrentPath) + ';') = 0 then
  begin
    if (CurrentPath <> '') and (CurrentPath[Length(CurrentPath)] <> ';') then
      CurrentPath := CurrentPath + ';';
    CurrentPath := CurrentPath + Dir;
    RegWriteExpandStringValue(HKCU, EnvKey, 'Path', CurrentPath);
  end;
end;

procedure RemoveFromUserPath(Dir: string);
var
  CurrentPath, UpperDir, Updated, Part: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', CurrentPath) then
    Exit;
  UpperDir := Lowercase(Dir);
  Updated := '';
  while CurrentPath <> '' do
  begin
    P := Pos(';', CurrentPath);
    if P > 0 then
    begin
      Part := Copy(CurrentPath, 1, P - 1);
      Delete(CurrentPath, 1, P);
    end
    else
    begin
      Part := CurrentPath;
      CurrentPath := '';
    end;
    if (Part <> '') and (Lowercase(Part) <> UpperDir) then
    begin
      if Updated <> '' then
        Updated := Updated + ';';
      Updated := Updated + Part;
    end;
  end;
  RegWriteExpandStringValue(HKCU, EnvKey, 'Path', Updated);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddToUserPath(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromUserPath(ExpandConstant('{app}'));
end;
