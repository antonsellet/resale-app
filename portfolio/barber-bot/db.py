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
                status TEXT DEFAULT 'active',
                reminded INTEGER DEFAULT 0
            )"""
        )
        cols = [r[1] for r in c.execute("PRAGMA table_info(bookings)")]
        if "reminded" not in cols:  # стара база без цієї колонки
            c.execute("ALTER TABLE bookings ADD COLUMN reminded INTEGER DEFAULT 0")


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


def due_reminders(now: datetime, until: datetime):
    """Активні записи, що почнуться між now і until, яким ще не нагадували."""
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT * FROM bookings WHERE status='active' AND reminded=0 AND start>? AND start<=?",
                (now.isoformat(timespec="minutes"), until.isoformat(timespec="minutes")),
            )
        ]


def mark_reminded(booking_id: int):
    with _conn() as c:
        c.execute("UPDATE bookings SET reminded=1 WHERE id=?", (booking_id,))
