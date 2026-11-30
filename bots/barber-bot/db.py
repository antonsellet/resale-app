"""Проста база записів на SQLite (файл bookings.db поруч з ботом)."""

import os
import sqlite3
from datetime import date, datetime, timedelta

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "bookings.db"))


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
                service TEXT, barber TEXT,
                start TEXT, duration INTEGER,
                status TEXT DEFAULT 'active'
            )"""
        )
        # колонки, додані в нових версіях (стара база оновиться сама)
        cols = [r[1] for r in c.execute("PRAGMA table_info(bookings)")]
        for col in ("reminded", "reminded_day", "review_asked", "rating"):
            if col not in cols:
                c.execute(f"ALTER TABLE bookings ADD COLUMN {col} INTEGER DEFAULT 0")
        c.execute("CREATE TABLE IF NOT EXISTS closed (day TEXT, barber TEXT, PRIMARY KEY (day, barber))")


def is_free(barber: str, start: datetime, duration: int) -> bool:
    end = start + timedelta(minutes=duration)
    with _conn() as c:
        rows = c.execute(
            "SELECT start, duration FROM bookings WHERE barber=? AND status='active' AND date(start)=?",
            (barber, start.date().isoformat()),
        ).fetchall()
    for r in rows:
        s = datetime.fromisoformat(r["start"])
        e = s + timedelta(minutes=r["duration"])
        if start < e and s < end:
            return False
    return True


def add_booking(user_id, user_name, phone, service, barber, start: datetime, duration: int) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO bookings (user_id, user_name, phone, service, barber, start, duration) VALUES (?,?,?,?,?,?,?)",
            (user_id, user_name, phone, service, barber, start.isoformat(timespec="minutes"), duration),
        )
        return cur.lastrowid


def user_bookings(user_id: int, now: datetime):
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT * FROM bookings WHERE user_id=? AND status='active' AND start>=? ORDER BY start",
                (user_id, now.isoformat(timespec="minutes")),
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


FLAGS = ("reminded", "reminded_day", "review_asked")


def due(flag: str, now: datetime, until: datetime):
    """Активні записи, що почнуться між now і until, де flag ще не стоїть."""
    assert flag in FLAGS
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                f"SELECT * FROM bookings WHERE status='active' AND {flag}=0 AND start>? AND start<=?",
                (now.isoformat(timespec="minutes"), until.isoformat(timespec="minutes")),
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
            ((before - timedelta(days=1)).isoformat(timespec="minutes"),),
        ).fetchall()
    return [
        dict(r) for r in rows
        if datetime.fromisoformat(r["start"]) + timedelta(minutes=r["duration"]) <= before
    ]


def set_rating(booking_id: int, user_id: int, rating: int):
    with _conn() as c:
        r = c.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (booking_id, user_id)).fetchone()
        if not r:
            return None
        c.execute("UPDATE bookings SET rating=? WHERE id=?", (rating, booking_id))
        return dict(r)


def is_closed(day: date, barber: str) -> bool:
    with _conn() as c:
        return c.execute(
            "SELECT 1 FROM closed WHERE day=? AND barber IN ('*', ?)", (day.isoformat(), barber)
        ).fetchone() is not None


def close_day(day: date, barber: str):
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO closed (day, barber) VALUES (?, ?)", (day.isoformat(), barber))


def open_day(day: date, barber: str):
    with _conn() as c:
        c.execute("DELETE FROM closed WHERE day=? AND barber=?", (day.isoformat(), barber))


def closed_days(since: date):
    with _conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM closed WHERE day>=? ORDER BY day", (since.isoformat(),))]
