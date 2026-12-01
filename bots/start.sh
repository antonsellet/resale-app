#!/bin/sh
# Запуск ботов на сервере: обновляет код, ставит библиотеки и запускает.
#   sh start.sh both         — оба бота в одном процессе (так на alwaysdata Free, см. run_both.py)
#   sh start.sh barber-bot   — один бот (или beauty-bot)
# Токены только в переменных окружения (настройки сайта), не в коде.
rm -f "$HOME"/www/dbg-*.txt
cd "$(dirname "$0")"
git pull -q || true
python3 -c "import aiogram" 2>/dev/null || python3 -m pip install --user -q -r barber-bot/requirements.txt
if [ "$1" = "both" ]; then
  exec python3 -u run_both.py
fi
cd "$1"
exec python3 -u bot.py
