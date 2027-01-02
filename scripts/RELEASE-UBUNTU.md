# Мультиплатформенный релиз с Ubuntu

Из корня репозитория:

```bash
sudo apt update && sudo apt install -y git python3
# GitHub CLI: https://cli.github.com/manual/installation
gh auth login
bash scripts/release-from-ubuntu.sh --dry-run
bash scripts/release-from-ubuntu.sh
```

Скрипт **не собирает Windows/macOS на Ubuntu локально**. Он проверяет чистоту `main`, совпадение с `origin/main`, авторизацию GitHub CLI и отсутствие релизного тега, затем создаёт и отправляет аннотированный тег `vX.Y.Z` из `CURRENT_VERSION` в `updates.py`.

Существующий workflow `.github/workflows/windows-installer.yml` запускает отдельные GitHub-hosted runners для Windows, Ubuntu 24.04 и macOS. После успешного выполнения всех трёх сборок публикуется **один GitHub Release** с `M4SPEECH.exe`, `M4SPEECH-Setup.exe`, `M4Speech_X.Y.Z_all.deb` и `M4Speech-X.Y.Z-macOS.dmg`.

Перед следующим релизом увеличьте `CURRENT_VERSION` в `updates.py`, сделайте commit и push в `main`. Повторная публикация существующего тега запрещена. Если какая-либо сборка не проходит, публикация Release не выполняется.

Проверка: `gh run list --workflow windows-installer.yml --limit 5`. Релизы: https://github.com/themaltsev/M4Speech/releases.
