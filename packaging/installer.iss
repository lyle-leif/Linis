; Linis installer (Inno Setup 6). Built by packaging\build.ps1:  ISCC /DAppVer=1.0.0 installer.iss
; Per-user, no admin prompt. Never touches the user's data in %USERPROFILE%\.linis (PRD S23).

#ifndef AppVer
  #define AppVer "0.0.0"
#endif

[Setup]
AppId={{7C1E2B54-3A0D-4E52-9B8C-5D1F0A6C4E21}
AppName=Linis
AppVersion={#AppVer}
AppVerName=Linis {#AppVer}
AppPublisher=Lyle Daniel Esguerra
AppComments=A safe, local laptop cleaner. Recycle Bin first, always undoable.
VersionInfoVersion={#AppVer}
DefaultDirName={localappdata}\Programs\Linis
DefaultGroupName=Linis
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Linis-Setup-{#AppVer}
SetupIconFile=..\linis\gui\assets\linis.ico
UninstallDisplayIcon={app}\Linis.exe
UninstallDisplayName=Linis
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
CloseApplications=force
CloseApplicationsFilter=*.exe
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop icon"; GroupDescription: "Shortcuts:"
Name: "addtopath"; Description: "Let me type ""linis"" in any terminal (adds Linis to your PATH)"; GroupDescription: "Terminal:"
Name: "startup"; Description: "Start Linis with Windows (a tray icon watches Downloads and only tells you what can go)"; GroupDescription: "Background:"; Flags: unchecked

[Files]
Source: "..\dist\Linis\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; bin\ holds only linis.cmd: on PATH, "linis" must not find Linis.exe (Windows ignores case, .exe beats .cmd)
Source: "linis.cmd"; DestDir: "{app}\bin"; Flags: ignoreversion

[InstallDelete]
; the earlier test build put linis.cmd next to Linis.exe
Type: files; Name: "{app}\linis.cmd"

[Icons]
Name: "{group}\Linis"; Filename: "{app}\Linis.exe"; Comment: "Safe, local laptop cleaner"
Name: "{group}\Uninstall Linis"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Linis"; Filename: "{app}\Linis.exe"; Tasks: desktopicon; Comment: "Safe, local laptop cleaner"

[Registry]
; Start with Windows (unticked by default). The app's own switch reads and writes the same value.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Linis"; \
  ValueData: """{app}\Linis.exe"" --tray"; Tasks: startup
; PATH: append {app} once.
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\bin"; \
  Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}\bin'))

[Run]
Filename: "{app}\Linis.exe"; Description: "Open Linis now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM Linis.exe"; Flags: runhidden; RunOnceId: "StopLinis"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM linis-cli.exe"; Flags: runhidden; RunOnceId: "StopLinisCli"
; The opt-in weekly temp clean (v1.1): remove its task if the user turned it on.
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""\Linis\Temp clean"""; Flags: runhidden; RunOnceId: "RemoveTempTask"

[Code]
procedure RemoveFromPath(Dir: string); forward;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  // An earlier build put the app folder itself on PATH, where "linis" found Linis.exe. Take it off.
  if CurStep = ssPostInstall then RemoveFromPath(ExpandConstant('{app}'));
end;

function NeedsAddPath(Dir: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Lowercase(Dir) + ';', ';' + Lowercase(Paths) + ';') = 0;
end;

procedure RemoveFromPath(Dir: string);
var
  Paths, Low, Needle: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Paths) then exit;
  Paths := ';' + Paths + ';';
  Low := Lowercase(Paths);
  Needle := ';' + Lowercase(Dir) + ';';
  P := Pos(Needle, Low);
  if P = 0 then exit;
  Delete(Paths, P, Length(Needle) - 1);
  { trim the ; we added around it }
  if (Length(Paths) > 0) and (Paths[1] = ';') then Delete(Paths, 1, 1);
  if (Length(Paths) > 0) and (Paths[Length(Paths)] = ';') then Delete(Paths, Length(Paths), 1);
  RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Paths);
end;

procedure RemoveOwnStartupEntry(Dir: string);
var
  V: string;
begin
  { Only Linis's own value, and only if it points at this install. }
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Linis', V) then
    if Pos(Lowercase(Dir), Lowercase(V)) > 0 then
      RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Linis');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    RemoveFromPath(ExpandConstant('{app}\bin'));
    RemoveFromPath(ExpandConstant('{app}'));   // 1.0.0 test builds added this
    RemoveOwnStartupEntry(ExpandConstant('{app}'));
  end;
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('Linis was removed.' + #13#10#13#10 +
           'Your Linis data (cleanup history, Undo information, settings) is still in ' +
           ExpandConstant('{%USERPROFILE}') + '\.linis. Delete that folder yourself if you don''t need it.',
           mbInformation, MB_OK);
end;
