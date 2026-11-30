#!/bin/sh
# Запуск бота на сервере: обновляет код, ставит библиотеки и запускает бота.
# Использование: sh start.sh barber-bot   (или beauty-bot)
# Токен берётся из переменных BOT_TOKEN и ADMIN_ID (в настройках сервиса, не в коде).
set -e
cd "$(dirname "$0")"
git pull -q || true
cd "$1"
python3 -m pip install --user -q -r requirements.txt
exec python3 bot.py
