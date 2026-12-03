#define AppName "M4Speech"
#ifndef AppVersion
  #define AppVersion "1.3.25"
#endif
#define AppExe "M4SPEECH.exe"
#define SourceExe "M4-TTS.exe"

[Setup]
AppId={{90C85A27-B6BB-4FD1-BB7E-6D9A1B711FAB}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=themaltsev
DefaultDirName={localappdata}\M4SPEECH
CloseApplications=yes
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
Source: "..\dist\{#SourceExe}"; DestDir: "{app}"; DestName: "{#AppExe}"; Flags: ignoreversion
Source: "uninstall-windows.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительные значки:"; Flags: unchecked

[Icons]
Name: "{userprograms}\M4Speech"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\M4Speech"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon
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
  ExitCode: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\{#AppExe}')) then
  begin
    if not Exec(ExpandConstant('{app}\{#AppExe}'), '--quit', '', SW_HIDE,
      ewWaitUntilTerminated, ExitCode) then
      Result := 'Не удалось закрыть запущенный M4Speech. Закрой приложение и повтори установку.'
    else if ExitCode <> 0 then
      Result := 'M4Speech не завершился корректно. Закрой приложение и повтори установку.';
  end;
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
