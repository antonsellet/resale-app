"""FSM-сховище в SQLite: крок запису не губиться, коли хостинг перезапускає процес."""

import json
import sqlite3
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey


class SQLiteStorage(BaseStorage):
    def __init__(self, path: str):
        self.c = sqlite3.connect(path)
        self.c.execute("CREATE TABLE IF NOT EXISTS fsm (k TEXT PRIMARY KEY, state TEXT, data TEXT)")
        self.c.commit()

    @staticmethod
    def _k(key: StorageKey) -> str:
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.thread_id}:{key.business_connection_id}:{key.destiny}"

    def _row(self, key):
        return self.c.execute("SELECT state, data FROM fsm WHERE k=?", (self._k(key),)).fetchone() or (None, "{}")

    def _save(self, key, state, data):
        self.c.execute("INSERT OR REPLACE INTO fsm VALUES (?,?,?)", (self._k(key), state, json.dumps(data)))
        self.c.commit()

    async def set_state(self, key: StorageKey, state=None) -> None:
        s = state.state if isinstance(state, State) else state
        self._save(key, s, json.loads(self._row(key)[1]))

    async def get_state(self, key: StorageKey):
        return self._row(key)[0]

    async def set_data(self, key: StorageKey, data: dict[str, Any]) -> None:
        self._save(key, self._row(key)[0], dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        return json.loads(self._row(key)[1])

    async def close(self) -> None:
        self.c.close()
