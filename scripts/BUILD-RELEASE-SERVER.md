# Сборка релиза непосредственно на Ubuntu-сервере

```bash
bash scripts/build-release-server.sh --dry-run
bash scripts/build-release-server.sh                 # только сборка
bash scripts/build-release-server.sh --publish       # сборка + публикация
```

**В отличие от `release-from-ubuntu.sh`, этот скрипт не запускает GitHub Actions.** Все команды сборки выполняются на самом сервере. GitHub используется только для публикации готовых файлов через `gh release create`.

Требования: Ubuntu x86_64, `git`, `python3`, `dpkg-deb`, `wine`, Windows Python 3.12 внутри Wine, Inno Setup 6 внутри Wine, `gh` с авторизацией, сеть для загрузки зависимостей и Piper-моделей. Путь Windows Python: `M4SPEECH_WIN_PYTHON` (по умолчанию `C:\\Python312\\python.exe`); Inno Setup: `M4SPEECH_ISCC` (по умолчанию `C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe`). Windows PyInstaller запускается под Wine; **сборка и работоспособность на реальной Windows должны быть проверены отдельно**.

macOS: проект использует `hdiutil`/`iconutil` для оригинального DMG. Эти программы не доступны в Linux. Поэтому требуется **настроенный совместимый упаковщик DMG** — исполняемый скрипт, указанный в `M4SPEECH_DMG_BUILD_COMMAND`, с интерфейсом `<version> <output-dir>`. Он должен создать настоящий файл `M4Speech-<version>-macOS.dmg`. Без него скрипт останавливается **до сборки**, а не публикует поддельный DMG. При необходимости упаковщик может использовать удалённый macOS host, но тогда это уже не полностью локальная сборка на Ubuntu.

Пример:
```bash
export M4SPEECH_DMG_BUILD_COMMAND=/opt/m4speech/bin/build-macos-dmg
bash scripts/build-release-server.sh --dry-run
bash scripts/build-release-server.sh --publish
```

Артефакты сохраняются в `dist/server-release/vX.Y.Z/`: Windows EXE, Windows Setup, Ubuntu DEB, macOS DMG и `SHA256SUMS`. Перед публикацией проверяются все четыре файла и контрольные суммы. Публикация возможна только с чистой актуальной ветки `main`, если тега и релиза ещё нет. Версия берётся из `updates.py`.

**Внимание:** текущий GitHub workflow тоже срабатывает на теги. Для серверного режима скрипт создаёт GitHub Release напрямую и не отправляет тег отдельно; для чистого серверного процесса следует отключить автоматическую сборку по тегам в Actions, чтобы избежать дублей.
