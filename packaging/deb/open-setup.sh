#!/usr/bin/env bash
set -euo pipefail

if ! command -v x-terminal-emulator >/dev/null 2>&1; then
  notify-send "M4Speech" "Открой Terminal и выполни m4speech-open-setup" 2>/dev/null || true
  exit 1
fi
exec x-terminal-emulator -e /bin/bash -lc '/usr/lib/m4speech/setup-user; status=$?; if [ "$status" -ne 0 ]; then echo; echo "Настройка M4Speech завершилась с ошибкой (код $status)."; read -r -p "Нажми Enter, чтобы закрыть окно..."; fi; exit "$status"'
