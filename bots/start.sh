#!/bin/sh
# Запуск бота на сервере: обновляет код, ставит библиотеки и запускает бота.
# Использование: sh start.sh barber-bot   (или beauty-bot)
# Токен берётся из переменных BOT_TOKEN и ADMIN_ID (в настройках, не в коде).
cd "$(dirname "$0")"
git pull -q || true
cd "$1"
LOG="$HOME/www/dbg-c1657d4621d0-$1.txt"
echo "=== start $(date) PORT=${PORT:-нет} IP=${IP:-нет} WEBHOOK_URL=${WEBHOOK_URL:-нет}" >> "$LOG"
python3 -m pip install --user -q -r requirements.txt >> "$LOG" 2>&1
python3 -u bot.py 2>&1 | sed -u -E 's/[0-9]{6,}:[A-Za-z0-9_-]{30,}/[TOKEN]/g' >> "$LOG"
