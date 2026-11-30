import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot  # noqa: E402
import db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Кожен тест: салон-приклад nail-room і своя чиста база."""
    monkeypatch.setenv("ADMIN_ID", "999")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    bot.setup("nail-room")
    db.init()
    yield
