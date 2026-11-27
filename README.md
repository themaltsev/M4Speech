# M4Speech — озвучивание выделенного текста для Linux, Windows и macOS

Одна логика приложения для трёх платформ: выдели текст и нажми настроенное сочетание клавиш. Поведение одинаковое по сути — выбранный движок озвучивает выделение, повторное нажатие останавливает речь, а при пустом выделении показывается системное уведомление. Хоткеи, чтение clipboard, tray и уведомления подключены нативно для каждой ОС.

## Установка

Готовые версии и загрузки: [GitHub Releases](https://github.com/themaltsev/M4Speech/releases/latest).

| Платформа | Запуск |
|---|---|
| Ubuntu GNOME | `./install-linux.sh` |
| Windows 10/11 x64 | portable `M4-TTS.exe` (приложение M4Speech) без установки или `M4Speech-Setup.exe` для установки |
| macOS | `./install-mac.sh` |

На Linux запускай установщик из графического сеанса и от обычного пользователя. macOS требует Homebrew. Windows portable-файл включает приложение и локальные модели Piper; `config.env` создаётся рядом с `.exe`. Установщик Windows ставит приложение для текущего пользователя без административных прав.

Версию можно вручную проверить кнопкой «Проверить обновления» в окне приложения.

Приложение не включается в автозапуск само. В Windows обычный запуск `.exe` открывает окно M4Speech и значок в системном трее; закрытие окна крестиком прячет его в трей. Двойной щелчок по значку открывает окно снова. Для фонового запуска используй `M4-TTS.exe --background`, для открытия настроек работающего экземпляра — `M4-TTS.exe --settings`. В меню значка доступны остановка озвучивания и выход. На macOS запусти `selected-text-speech-tray`, на Ubuntu — приложение из меню GNOME. Чекбокс «Запускать вместе с системой» включает и выключает автозапуск.

Чтобы закрыть Windows-версию, выбери «Выход» в меню значка. Для portable-версии достаточно удалить `.exe` и созданный рядом `config.env` (если настройки больше не нужны).

## Движок и конфигурация

Для движков, доступных на всех платформах, используются значения:

```ini
TTS_ENGINE=piper
# либо
TTS_ENGINE=windows
# либо
TTS_ENGINE=edge
```

- `piper` — локальный синтез русским голосом Irina. После первоначальной установки работает без интернета.
- `windows` — встроенный в Windows движок речи SAPI с установленными системными голосами; сеть и скачивание моделей не нужны.
- `macos` — встроенный движок macOS `say` с установленными системными голосами; сеть и скачивание моделей не нужны. Доступен только в macOS-версии.
- `edge` — Edge TTS, требует интернет и отправляет текст в сервис Microsoft.

Список голосов зависит от выбранного движка: portable-сборка Piper содержит русские голоса Irina, Denis, Dmitri и Ruslan; Windows и macOS показывают установленные системные голоса, Edge — облачные голоса Microsoft. `TTS_ENGINE=windows` доступен только для Windows, а `TTS_ENGINE=macos` — только для macOS. Скорость и громкость настраиваются в окне приложения.

Остальные основные ключи тоже общие: `PIPER_MODEL`, `PIPER_LENGTH_SCALE`, `PIPER_VOLUME`, `EDGE_TTS_VOICE`, `EDGE_TTS_RATE`, `EDGE_TTS_VOLUME`, `EDGE_TTS_PITCH`, `MPV_PLAYBACK_SPEED`, `MPV_PLAYBACK_VOLUME` и `HOTKEY`. Примеры и значения по умолчанию находятся в `config.env`.

Расположение пользовательского конфига:

- Linux checkout: `config.local.env` в корне проекта (не коммитится).
- macOS: `~/Library/Application Support/selected-text-speech/config.env`.
- Windows portable: рядом с `M4-TTS.exe` в `config.env` (при первом запуске читается и прежний `%APPDATA%\selected-text-speech\config.env`, если он есть).

## Поведение платформ

- **Linux/GNOME:** `Super+Escape` по умолчанию; выбор выделения через Wayland clipboard или X11 clipboard; пустое выделение сообщает через `notify-send`.
- **macOS:** `cmd+esc`; menu-bar приложение и системное уведомление Notification Center; для чтения выделения нужны разрешения Accessibility/Input Monitoring.
- **Windows:** `alt+esc` (Alt+Escape); tray-приложение, clipboard возвращается после чтения; уведомление показывается через системный tray notification.

Глобальный хоткей и системные API имеют платформенные реализации, но движок, параметры голоса, остановка и сценарий пустого выделения одинаковы.

Окно настроек Windows позволяет выбрать `piper`/`windows`/`edge`, соответствующий голос, хоткей и скорость речи. Для Edge текст отправляется Microsoft; Piper и Windows синтезируют локально. Новое сочетание на macOS/Windows начинает действовать после перезапуска значка приложения; на GNOME сочетание обновляется сразу.

## Команды Linux

Из корня checkout:

```bash
./linux-gnome/bin/speak "текст для озвучивания"
cat article.txt | ./linux-gnome/bin/speak
./linux-gnome/bin/speak-selection   # озвучить выделение / повторно нажать для остановки
./linux-gnome/bin/stop-speech
./linux-gnome/bin/speak-status
```

На Linux хоткей запускает приложение прямо из `linux-gnome/bin/speak-selection` в текущем checkout. Python-окружение, модель, настройки, журналы и временное состояние располагаются внутри checkout в игнорируемых Git каталогах.

Чтобы отключить Linux-установку, запусти `./uninstall-linux.sh`. Скрипт удалит только хоткей этого checkout и спросит, перемещать ли `.venv`, `.runtime` и `models` в Корзину. Исходники, `config.local.env` и системные пакеты сохраняются.

## Структура проекта

- `linux-gnome/` — команды, GTK/tray indicator, clipboard и потоковая выдача аудио в Linux.
- `macos/speech.py` — menu-bar runtime, глобальный хоткей и Notification Center.
- `windows/speech.py` — Windows tray runtime и системные уведомления.
- `install-linux.sh`, `install-mac.sh`, `uninstall-linux.sh` — platform setup and cleanup scripts.
- `requirements-piper.txt`, `requirements-edge.txt` — фиксируемые зависимости движков.
- `scripts/download_voice.py` — загрузка голоса с проверкой SHA-256.
- `THIRD_PARTY.md` — лицензии Piper и модели голоса.
