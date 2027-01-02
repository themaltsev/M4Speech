[CmdletBinding()]
param(
    [string]$Version = $env:M4SPEECH_VERSION,
    [switch]$DryRun,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $Version) {
    $versionOutput = & python -c "import ast, pathlib, sys; p=pathlib.Path(sys.argv[1]); t=ast.parse(p.read_text(encoding='utf-8')); print(next(ast.literal_eval(n.value) for n in t.body if isinstance(n, ast.Assign) and any(isinstance(x, ast.Name) and x.id == 'CURRENT_VERSION' for x in n.targets)))" (Join-Path $repoRoot 'updates.py') 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Could not read CURRENT_VERSION from updates.py' }
    $Version = ($versionOutput | Out-String).Trim()
}
if ($Version -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
    throw "Version must use X.Y.Z: $Version"
}
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required' }

function Invoke-Checked {
    param([Parameter(Mandatory)][string]$Program, [Parameter(Mandatory)][string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

$python = (Get-Command python -ErrorAction Stop).Source
$installerCompiler = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if (-not $installerCompiler) { throw 'Inno Setup compiler ISCC.exe is not installed on this Windows runner' }
$iss = Join-Path $repoRoot 'windows/installer.iss'
foreach ($path in @(
    $iss,
    (Join-Path $repoRoot 'windows/speech.py'),
    (Join-Path $repoRoot 'resources/m4-speech.ico'),
    (Join-Path $repoRoot 'resources/m4-speech.png'),
    (Join-Path $repoRoot 'resources/m4-speech-playing.png'),
    (Join-Path $repoRoot 'frontend/index.html'),
    (Join-Path $repoRoot 'resources/speech-preparing.svg'),
    (Join-Path $repoRoot 'resources/speech-playing.svg'),
    (Join-Path $repoRoot 'resources/speech-cancelled.svg'),
    (Join-Path $repoRoot 'resources/sounds/speech-start.wav'),
    (Join-Path $repoRoot 'resources/sounds/speech-cancel.wav')
)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required build input is missing: $path" }
}
$finalDir = Join-Path $repoRoot 'dist'
$finalNames = @('M4SPEECH.exe', 'M4SPEECH-Setup.exe', 'windows.SHA256SUMS')
if (-not $DryRun) {
    foreach ($name in $finalNames) {
        $target = Join-Path $finalDir $name
        if (Test-Path -LiteralPath $target) {
            $item = Get-Item -LiteralPath $target -Force
            if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Refusing to replace non-regular output path: $target"
            }
            if (-not $Force) { throw "Output already exists: $target (pass -Force to replace this exact file)" }
        }
    }
}
$pythonInfo = & $python -c "import platform,sys; print(platform.python_version(), platform.architecture()[0], platform.machine()); assert sys.version_info[:2] == (3,12); assert platform.architecture()[0] == '64bit'; assert platform.machine().lower() in ('amd64','x86_64')" 2>&1
if ($LASTEXITCODE -ne 0) { throw "Python 3.12 x64 is required: $pythonInfo" }
$innoVersion = (& $installerCompiler.Source '/?' 2>&1 | Select-Object -First 1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw 'ISCC.exe cannot be started on this runner' }
if ($DryRun) {
    Write-Output "Windows preflight OK: Python $pythonInfo; Inno Setup $innoVersion; build=$Version; native runner only; no files changed"
    exit 0
}

$tempRoot = $env:RUNNER_TEMP
if (-not $tempRoot) { $tempRoot = [IO.Path]::GetTempPath() }
$stage = Join-Path $tempRoot ("m4speech-windows-" + [Guid]::NewGuid().ToString('N'))
$publishStage = $null
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    $archive = Join-Path $stage 'source.zip'
    $buildRoot = Join-Path $stage 'source'
    Invoke-Checked 'git' @('-C', $repoRoot, 'archive', '--format=zip', "--output=$archive", 'HEAD')
    Expand-Archive -LiteralPath $archive -DestinationPath $buildRoot
    Remove-Item -LiteralPath $archive -Force
    $sourceCommit = (& git -C $repoRoot rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Could not identify source commit' }
    Set-Content -Path (Join-Path $buildRoot 'build_identity.py') -Value "COMMIT_SHA = '$sourceCommit'" -Encoding ascii
    Push-Location $buildRoot
    try {
        $env:PYTHONPATH = $buildRoot
        $env:SDL_AUDIODRIVER = 'dummy'
        Invoke-Checked $python @('--version')
        Invoke-Checked $python @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'requirements-piper.txt', '-r', 'requirements-edge.txt', '-r', 'requirements-windows.txt', 'pyinstaller')

        foreach ($test in @(
            'tests/check_edge_stream.py',
            'tests/check_activity_indicator.py',
            'tests/check_voice_labels.py',
            'tests/check_settings_bridge.py',
            'tests/check_download_voice.py',
            'tests/check_release_build_tools.py'
        )) {
            Write-Output "Windows runner test: $test"
            Invoke-Checked $python @($test)
        }

        $modelDir = Join-Path $buildRoot 'dist/models'
        Invoke-Checked $python @('scripts/download_voice.py', '--windows', $modelDir)
        $voices = @(
            'ru_RU-irina-medium.onnx', 'ru_RU-irina-medium.onnx.json',
            'ru_RU-denis-medium.onnx', 'ru_RU-denis-medium.onnx.json',
            'ru_RU-dmitri-medium.onnx', 'ru_RU-dmitri-medium.onnx.json',
            'ru_RU-ruslan-medium.onnx', 'ru_RU-ruslan-medium.onnx.json'
        )
        foreach ($voice in $voices) {
            $voicePath = Join-Path $modelDir $voice
            if (-not (Test-Path -LiteralPath $voicePath -PathType Leaf) -or (Get-Item $voicePath).Length -eq 0) {
                throw "Piper model resource is missing: $voicePath"
            }
        }
        $piperSmoke = 'import sys,wave; from piper import PiperVoice; v=PiperVoice.load(sys.argv[1]); f=wave.open(sys.argv[2],"wb"); v.synthesize_wav("Проверка локальной модели",f); f.close()'
        Invoke-Checked $python @('-c', $piperSmoke, (Join-Path $modelDir 'ru_RU-irina-medium.onnx'), (Join-Path $stage 'piper-smoke.wav'))
        Invoke-Checked $python @('scripts/set_version.py', 'updates.py', $Version)
        Invoke-Checked $python @('scripts/set_version.py', '--check', 'updates.py', $Version)
        Invoke-Checked $python @('-c', "import updates; assert updates.CURRENT_VERSION == '$Version'")

        $portableStage = Join-Path $buildRoot 'dist/pyinstaller'
        $workPath = Join-Path $stage 'pyinstaller-work'
        # PyInstaller resolves relative --add-data sources from the generated
        # spec file directory. Keep that file in the staged source root, while
        # sending bulky outputs and work caches to the outer temporary stage.
        $specPath = $buildRoot
        New-Item -ItemType Directory -Force -Path $portableStage, $workPath | Out-Null
        $pyinstallerArgs = @(
            '-m', 'PyInstaller', '--clean', '--noconfirm', '--onefile', '--windowed',
            '--name', 'M4Speech-Portable', '--icon', 'resources/m4-speech.ico', '--paths', '.',
            '--distpath', $portableStage, '--workpath', $workPath, '--specpath', $specPath,
            '--additional-hooks-dir', 'scripts/pyinstaller-hooks',
            '--collect-all', 'edge_tts', '--collect-all', 'piper', '--collect-all', 'onnxruntime',
            '--collect-all', 'webview', '--collect-all', 'av', '--collect-all', 'pygame',
            '--collect-all', 'pystray', '--collect-all', 'PIL', '--collect-all', 'pywinauto',
            '--collect-all', 'comtypes', '--collect-all', 'soundcard',
            '--add-data', 'resources/m4-speech.png;resources',
            '--add-data', 'resources/m4-speech-playing.png;resources',
            '--add-data', 'frontend;frontend',
            '--add-data', 'resources/speech-preparing.svg;resources',
            '--add-data', 'resources/speech-playing.svg;resources',
            '--add-data', 'resources/speech-cancelled.svg;resources',
            '--add-data', 'resources/sounds/speech-start.wav;resources/sounds',
            '--add-data', 'resources/sounds/speech-cancel.wav;resources/sounds'
        )
        foreach ($voice in $voices) {
            $pyinstallerArgs += @('--add-data', "$modelDir\$voice;models")
        }
        $pyinstallerArgs += @(
            '--hidden-import', 'keyboard', '--hidden-import', 'tkinter', '--hidden-import', 'tkinter.ttk',
            '--hidden-import', 'settings_webview', '--hidden-import', 'windows.app', '--hidden-import', 'windows.gui',
            '--hidden-import', 'windows.hotkeys', '--hidden-import', 'windows.tray_overlay', '--hidden-import', 'updates',
            '--hidden-import', 'windows.processes', '--hidden-import', 'windows.clipboard', '--hidden-import', 'windows.cues',
            '--hidden-import', 'win32com.client', '--hidden-import', 'win32com.client.dynamic',
            '--hidden-import', 'pythoncom', '--hidden-import', 'pywintypes', '--hidden-import', 'win32api',
            '--hidden-import', 'win32con', '--hidden-import', 'win32gui', '--hidden-import', 'win32process',
            '--hidden-import', 'onnxruntime.capi.onnxruntime_pybind11_state', 'windows/speech.py'
        )
        Invoke-Checked $python $pyinstallerArgs
        $portable = Join-Path $portableStage 'M4Speech-Portable.exe'
        if (-not (Test-Path -LiteralPath $portable -PathType Leaf)) { throw 'PyInstaller did not create M4Speech-Portable.exe' }
        Invoke-Checked $python @('scripts/verify_windows_bundle.py', $portable)

        $stageDist = Join-Path $buildRoot 'dist'
        $stageIss = Join-Path $buildRoot 'windows/installer.iss'
        $portableForInno = $portable.Replace('/', '\')
        Invoke-Checked $installerCompiler.Source @("/DAppVersion=$Version", "/DSourceExe=$portableForInno", $stageIss)
        $setup = Join-Path $stageDist 'M4SPEECH-Setup.exe'
        if (-not (Test-Path -LiteralPath $setup -PathType Leaf) -or (Get-Item $setup).Length -eq 0) {
            throw 'Inno Setup did not create M4SPEECH-Setup.exe'
        }
        Copy-Item -LiteralPath $portable -Destination (Join-Path $stageDist 'M4SPEECH.exe')
        Invoke-Checked $python @('scripts/release_artifacts.py', 'manifest', '--root', $stageDist, '--manifest', 'windows.SHA256SUMS', '--files', 'M4SPEECH.exe', 'M4SPEECH-Setup.exe')

        foreach ($mode in @('--verify-ui-runtime', '--verify-webview-runtime', '--verify-audio-backend', '--verify-win32-backend', '--verify-edge-tts', '--verify-local-piper', '--verify-piper-voices', '--verify-windows-voices', '--verify-tray-icon')) {
            Write-Output "Packaged Windows smoke test: $mode"
            $check = Start-Process -FilePath $portable -ArgumentList $mode -Wait -PassThru -WindowStyle Hidden
            if ($check.ExitCode -ne 0) { throw "Portable app mode $mode failed with exit code $($check.ExitCode)" }
        }
        $marker = Join-Path $stage 'detached-worker-smoke.txt'
        $worker = Start-Process -FilePath $portable -ArgumentList @('--verify-detached-worker', "`"$marker`"") -Wait -PassThru -WindowStyle Hidden
        if ($worker.ExitCode -ne 0) { throw "Could not start detached Piper worker: $($worker.ExitCode)" }
        $deadline = (Get-Date).AddSeconds(90)
        while (-not (Test-Path -LiteralPath $marker) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        if (-not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne 'ok') {
            throw 'Detached one-file worker did not finish local Piper synthesis'
        }

        $installDir = Join-Path $stage 'installed/M4SPEECH'
        $installArgs = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/TASKS=desktopicon', "/DIR=`"$installDir`"")
        $install = Start-Process -FilePath $setup -ArgumentList $installArgs -Wait -PassThru -WindowStyle Hidden
        if ($install.ExitCode -ne 0) { throw "Installer exited with code $($install.ExitCode)" }
        $installedExe = Join-Path $installDir 'M4SPEECH.exe'
        if (-not (Test-Path -LiteralPath $installedExe -PathType Leaf)) { throw 'Installer did not install M4SPEECH.exe' }
        foreach ($mode in @('--verify-ui-runtime', '--verify-webview-runtime', '--verify-win32-backend', '--verify-local-piper', '--verify-tray-icon')) {
            $check = Start-Process -FilePath $installedExe -ArgumentList $mode -Wait -PassThru -WindowStyle Hidden
            if ($check.ExitCode -ne 0) { throw "Installed app mode $mode failed with exit code $($check.ExitCode)" }
        }
        $shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'M4Speech.lnk'
        if (-not (Test-Path -LiteralPath $shortcut -PathType Leaf)) { throw 'Installer did not create the requested desktop shortcut' }

        New-Item -ItemType Directory -Force -Path $finalDir | Out-Null
        $publishStage = Join-Path $finalDir ('.m4speech-windows-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $publishStage | Out-Null
        Copy-Item -LiteralPath (Join-Path $stageDist 'M4SPEECH.exe') -Destination $publishStage
        Copy-Item -LiteralPath $setup -Destination $publishStage
        Invoke-Checked $python @('scripts/release_artifacts.py', 'manifest', '--root', $publishStage, '--manifest', 'windows.SHA256SUMS', '--files', 'M4SPEECH.exe', 'M4SPEECH-Setup.exe')
        foreach ($name in @('M4SPEECH.exe', 'M4SPEECH-Setup.exe', 'windows.SHA256SUMS')) {
            Move-Item -LiteralPath (Join-Path $publishStage $name) -Destination (Join-Path $finalDir $name) -Force
        }
        Write-Output "Native Windows build and installer smoke tests passed: $finalDir"
    }
    finally {
        Pop-Location
    }
}
finally {
    if ($publishStage -and (Test-Path -LiteralPath $publishStage)) { Remove-Item -LiteralPath $publishStage -Recurse -Force }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
