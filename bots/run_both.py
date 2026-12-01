"""Оба демо-бота в ОДНОМ процессе (экономим память на бесплатном alwaysdata, 256 МБ).

Хостинг (сайт «User program») даёт PORT и IP. Переменные окружения:
  BOT_TOKEN     — токен бота Nail Room
  BARBER_TOKEN  — токен барбер-бота
  WEBHOOK_URL   — адрес любого из ботов, напр. https://antonbots.alwaysdata.net/nail
                  (берётся только домен; боты живут на /nail и /barber)
Если какого-то токена нет, этот бот просто не запускается.
"""

import asyncio
import hashlib
import importlib.util
import logging
import os
import sys
from urllib.parse import urlparse

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.webhook.aiohttp_server import SimpleRequestHandler

from fsm_store import SQLiteStorage

HERE = os.path.dirname(os.path.abspath(__file__))
BOTS = [  # (папка, путь на сайте, переменная с токеном)
    ("beauty-bot", "/nail", "BOT_TOKEN"),
    ("barber-bot", "/barber", "BARBER_TOKEN"),
]


def load_bot_module(folder: str):
    """Грузим bot.py из папки так, чтобы у каждого бота был свой db.py."""
    path = os.path.join(HERE, folder)
    sys.modules.pop("db", None)
    sys.path.insert(0, path)
    try:
        spec = importlib.util.spec_from_file_location(f"bot_{folder.replace('-', '_')}", os.path.join(path, "bot.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(path)
        sys.modules.pop("db", None)
    return mod


async def main():
    logging.basicConfig(level=logging.INFO)
    u = urlparse(os.environ["WEBHOOK_URL"])
    base = f"{u.scheme}://{u.netloc}"
    app = web.Application()

    async def ping(_):
        return web.Response(text="ok")

    app.router.add_get("/", ping)
    started = []
    for folder, prefix, env in BOTS:
        token = os.getenv(env, "").strip()
        if not token:
            logging.warning("%s: нет %s, пропускаю", folder, env)
            continue
        mod = load_bot_module(folder)
        mod.db.init()
        bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
        dp = Dispatcher(storage=SQLiteStorage(os.path.join(HERE, folder, "fsm.db")))
        dp.include_router(mod.router)
        secret = hashlib.sha256(token.encode()).hexdigest()[:32]
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=prefix + "/tg")
        app.router.add_get(prefix + "/ping", ping)
        started.append((mod, bot, base + prefix + "/tg", secret, folder))

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, os.getenv("IP", "::"), int(os.environ["PORT"])).start()
    for mod, bot, url, secret, folder in started:
        asyncio.create_task(mod.events_loop(bot))
        await bot.set_webhook(url, secret_token=secret)
        logging.info("%s: webhook запущено", folder)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
