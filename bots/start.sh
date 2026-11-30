#!/bin/sh
# Запуск бота на сервере: обновляет код, ставит библиотеки и запускает бота.
# Использование: sh start.sh barber-bot   (или beauty-bot)
# Токен берётся из переменных BOT_TOKEN и ADMIN_ID (в настройках сайта, не в коде).
# На alwaysdata (Free) бот работает как сайт «User program»: хостинг даёт PORT, бот включает webhook.
rm -f "$HOME"/www/dbg-*.txt
cd "$(dirname "$0")"
git pull -q || true
cd "$1"
python3 -c "import aiogram" 2>/dev/null || python3 -m pip install --user -q -r requirements.txt
exec python3 -u bot.py
