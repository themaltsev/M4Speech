#define AppName "M4Speech"
#ifndef AppVersion
  #error AppVersion must be supplied as /DAppVersion=X.Y.Z
#endif
#define AppExe "M4SPEECH.exe"
#ifndef SourceExe
  #define SourceExe "..\dist\M4Speech-Portable.exe"
#endif

[Setup]
AppId={{90C85A27-B6BB-4FD1-BB7E-6D9A1B711FAB}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=themaltsev
DefaultDirName={localappdata}\M4SPEECH
CloseApplications=force
UsePreviousAppDir=no
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
SetupIconFile=..\resources\m4-speech.ico
OutputDir=..\dist
OutputBaseFilename=M4SPEECH-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Dirs]
Name: "{userappdata}\selected-text-speech"

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "{#AppExe}"; Flags: ignoreversion
Source: "uninstall-windows.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительные значки:"; Flags: unchecked

[Icons]
Name: "{userprograms}\M4Speech"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "M4Speech.Desktop"; IconFilename: "{app}\{#AppExe}"
Name: "{autodesktop}\M4Speech"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "M4Speech.Desktop"; IconFilename: "{app}\{#AppExe}"
Name: "{userprograms}\Uninstall M4Speech"; Filename: "{sys}\cmd.exe"; Parameters: "/c ""{app}\uninstall-windows.cmd"""; WorkingDir: "{app}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Запустить M4Speech"; Flags: postinstall skipifsilent nowait

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM {#AppExe}"; Flags: runhidden waituntilterminated; RunOnceId: "StopSelectedTextSpeech"

[Code]
var
  RemoveUserConfig: Boolean;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  { Setup may run from SSH or another Windows session, where Restart Manager
    cannot close the interactive app because of a session mismatch. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM M4SPEECH.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

procedure InitializeWizard;
begin
  RemoveUserConfig := False;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ConfigPath, DefaultConfig: String;
  ExistingConfig: AnsiString;
begin
  if CurStep = ssPostInstall then
  begin
    ConfigPath := ExpandConstant('{userappdata}\selected-text-speech\config.env');
    DefaultConfig :=
      '# Выбери синтез: TTS_ENGINE=piper (локально) или TTS_ENGINE=edge (интернет)'#13#10 +
      '# Переключение: поменяй TTS_ENGINE и сохрани этот файл.'#13#10 +
      'TTS_ENGINE=piper'#13#10 +
      'PIPER_MODEL=models\ru_RU-irina-medium.onnx'#13#10 +
      'PIPER_VOLUME=1.0'#13#10 +
      'EDGE_TTS_VOICE=ru-RU-SvetlanaNeural'#13#10 +
      'EDGE_TTS_RATE=+0%'#13#10 +
      'EDGE_TTS_VOLUME=+0%'#13#10 +
      'EDGE_TTS_PITCH=+0Hz'#13#10 +
      'MPV_PLAYBACK_SPEED=1.35'#13#10 +
      'MPV_PLAYBACK_VOLUME=100'#13#10 +
      'API_MAX_ATTEMPTS=3'#13#10 +
      'API_RETRY_BASE_SECONDS=1.5'#13#10 +
      'API_RETRY_MAX_SECONDS=8'#13#10 +
      'HOTKEY=alt+esc'#13#10;
    if not FileExists(ConfigPath) then
      SaveStringToFile(ConfigPath, DefaultConfig, False)
    else if LoadStringFromFile(ConfigPath, ExistingConfig) then
    begin
      if Pos('TTS_ENGINE=', Uppercase(String(ExistingConfig))) = 0 then
        SaveStringToFile(ConfigPath,
          ''#13#10 + '# Выбор движка: TTS_ENGINE=piper (локально) или TTS_ENGINE=edge (интернет).'#13#10 +
          '# Поменяй значение TTS_ENGINE и сохрани файл для переключения.'#13#10 +
          'TTS_ENGINE=piper'#13#10 + 'PIPER_MODEL=models\ru_RU-irina-medium.onnx'#13#10, True);
      if Pos('HOTKEY=', Uppercase(String(ExistingConfig))) = 0 then
        SaveStringToFile(ConfigPath, #13#10 + 'HOTKEY=alt+esc'#13#10, True);
    end;

  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveUserConfig := MsgBox('Удалить пользовательские настройки вместе с программой?',
      mbConfirmation, MB_YESNO) = IDYES;
  if (CurUninstallStep = usPostUninstall) and RemoveUserConfig then
    DelTree(ExpandConstant('{userappdata}\selected-text-speech'), True, True, True);
end;
