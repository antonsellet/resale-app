"""Проста база записів на SQLite (файл bookings.db поруч з ботом)."""

import os
import sqlite3
from datetime import date, datetime, timedelta

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "bookings.db"))


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER, user_name TEXT, phone TEXT,
                service TEXT, master TEXT,
                start TEXT, duration INTEGER,
                status TEXT DEFAULT 'active'
            )"""
        )
        # колонки, додані в нових версіях (стара база оновиться сама)
        cols = [r[1] for r in c.execute("PRAGMA table_info(bookings)")]
        for col in ("reminded", "reminded_day", "review_asked", "repeat_asked", "rating"):
            if col not in cols:
                c.execute(f"ALTER TABLE bookings ADD COLUMN {col} INTEGER DEFAULT 0")
        c.execute("CREATE TABLE IF NOT EXISTS closed (day TEXT, master TEXT, PRIMARY KEY (day, master))")


def _ts(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def is_free(master: str, start: datetime, duration: int) -> bool:
    end = start + timedelta(minutes=duration)
    with _conn() as c:
        rows = c.execute(
            "SELECT start, duration FROM bookings WHERE master=? AND status='active' AND date(start)=?",
            (master, start.date().isoformat()),
        ).fetchall()
    for r in rows:
        s = datetime.fromisoformat(r["start"])
        e = s + timedelta(minutes=r["duration"])
        if start < e and s < end:
            return False
    return True


def add_booking(user_id, user_name, phone, service, master, start: datetime, duration: int) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO bookings (user_id, user_name, phone, service, master, start, duration) VALUES (?,?,?,?,?,?,?)",
            (user_id, user_name, phone, service, master, _ts(start), duration),
        )
        return cur.lastrowid


def user_bookings(user_id: int, now: datetime):
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT * FROM bookings WHERE user_id=? AND status='active' AND start>=? ORDER BY start",
                (user_id, _ts(now)),
            )
        ]


def day_bookings(day: date):
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT * FROM bookings WHERE status='active' AND date(start)=? ORDER BY start",
                (day.isoformat(),),
            )
        ]


def cancel_booking(booking_id: int, user_id: int):
    with _conn() as c:
        r = c.execute(
            "SELECT * FROM bookings WHERE id=? AND user_id=? AND status='active'", (booking_id, user_id)
        ).fetchone()
        if not r:
            return None
        c.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (booking_id,))
        return dict(r)


FLAGS = ("reminded", "reminded_day", "review_asked", "repeat_asked")


def due(flag: str, now: datetime, until: datetime):
    """Активні записи, що почнуться між now і until, де flag ще не стоїть."""
    assert flag in FLAGS
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                f"SELECT * FROM bookings WHERE status='active' AND {flag}=0 AND start>? AND start<=?",
                (_ts(now), _ts(until)),
            )
        ]


def mark(booking_id: int, flag: str):
    assert flag in FLAGS
    with _conn() as c:
        c.execute(f"UPDATE bookings SET {flag}=1 WHERE id=?", (booking_id,))


def finished_without_review(before: datetime):
    """Візити, що закінчились раніше ніж before, а оцінку ще не просили (за останню добу)."""
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM bookings WHERE status='active' AND review_asked=0 AND start>=?",
            (_ts(before - timedelta(days=1)),),
        ).fetchall()
    return [
        dict(r) for r in rows
        if datetime.fromisoformat(r["start"]) + timedelta(minutes=r["duration"]) <= before
    ]


def due_repeat(now: datetime, max_days: int = 60):
    """Кандидати на нагадування про повторний візит (корекцію).

    Минулі візити за останні max_days днів, де ще не нагадували і після яких
    клієнтка більше не записувалась (ні в минулому, ні на майбутнє).
    Скільки саме днів чекати для кожної послуги, вирішує бот.
    """
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM bookings b WHERE status='active' AND repeat_asked=0 AND start<=? AND start>? "
            "AND NOT EXISTS (SELECT 1 FROM bookings f WHERE f.user_id=b.user_id "
            "AND f.status='active' AND f.start>b.start)",
            (_ts(now), _ts(now - timedelta(days=max_days))),
        ).fetchall()
    return [dict(r) for r in rows]


def get_booking(booking_id: int, user_id: int):
    with _conn() as c:
        r = c.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (booking_id, user_id)).fetchone()
        return dict(r) if r else None


def set_rating(booking_id: int, user_id: int, rating: int):
    with _conn() as c:
        r = c.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (booking_id, user_id)).fetchone()
        if not r:
            return None
        c.execute("UPDATE bookings SET rating=? WHERE id=?", (rating, booking_id))
        return dict(r)


def is_closed(day: date, master: str) -> bool:
    with _conn() as c:
        return c.execute(
            "SELECT 1 FROM closed WHERE day=? AND master IN ('*', ?)", (day.isoformat(), master)
        ).fetchone() is not None


def close_day(day: date, master: str):
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO closed (day, master) VALUES (?, ?)", (day.isoformat(), master))


def open_day(day: date, master: str):
    with _conn() as c:
        c.execute("DELETE FROM closed WHERE day=? AND master=?", (day.isoformat(), master))


def closed_days(since: date):
    with _conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM closed WHERE day>=? ORDER BY day", (since.isoformat(),))]
