"""Тести універсального бота (на прикладі салону nail-room). Запуск: python -m pytest tests"""

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import bot
import db

USER = 111
TOMORROW = date.today() + timedelta(days=1)  # у nail-room вихідних немає


def run(coro):
    return asyncio.run(coro)


def at(day: date, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day.isoformat()}T{hhmm}")


# ---------- фейкові об'єкти Telegram ----------

class FakeBot:
    def __init__(self):
        self.sent = []  # (chat_id, text, kwargs)

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text, kw))


def make_state():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=USER, user_id=USER))


def make_message(text=None, contact=None):
    m = MagicMock()
    m.text = text
    m.contact = contact
    m.from_user = SimpleNamespace(id=USER, full_name="Марія Тест")
    m.answer = AsyncMock()
    m.answer_photo = AsyncMock()
    m.answer_media_group = AsyncMock()
    m.edit_text = AsyncMock()
    return m


def make_cb(data, user_id=USER):
    cb = MagicMock()
    cb.data = data
    cb.from_user = SimpleNamespace(id=user_id, full_name="Марія Тест")
    cb.message = make_message()
    cb.answer = AsyncMock()
    return cb


def last_text(mock):
    args, kwargs = mock.call_args
    return args[0] if args else kwargs["text"]


def buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


# ---------- база ----------

def test_overlap_detection():
    db.add_booking(USER, "A", "0501234567", "mani_gel", "anna", at(TOMORROW, "10:00"), 90)
    assert not db.is_free("anna", at(TOMORROW, "11:00"), 60)   # перетинається
    assert db.is_free("anna", at(TOMORROW, "11:30"), 60)       # одразу після
    assert db.is_free("olia", at(TOMORROW, "10:00"), 60)       # інша майстриня вільна


def test_cancelled_booking_frees_slot():
    bid = db.add_booking(USER, "A", "0501234567", "mani", "anna", at(TOMORROW, "10:00"), 60)
    assert db.cancel_booking(bid, 222) is None                  # чужий запис не скасувати
    assert db.cancel_booking(bid, USER)["id"] == bid
    assert db.is_free("anna", at(TOMORROW, "10:00"), 60)


def test_init_is_repeatable():
    db.init()
    db.init()
    db.add_booking(USER, "A", "1", "mani", "anna", at(TOMORROW, "10:00"), 60)
    assert len(db.day_bookings(TOMORROW)) == 1


# ---------- послуги, майстрині, слоти ----------

def test_masters_for_service():
    assert bot.masters_for("brows") == ["olia"]
    assert bot.masters_for("ext") == ["anna"]
    assert set(bot.masters_for("mani_gel")) == {"anna", "olia"}


def test_every_service_has_a_master():
    for key in bot.SERVICES:
        assert bot.masters_for(key), f"послугу {key} ніхто не робить"
    for m in bot.MASTERS.values():
        assert set(m["services"]) <= set(bot.SERVICES)


def test_slots_respect_duration_and_work_hours():
    now = at(TOMORROW, "00:00")
    slots = bot.free_slots(TOMORROW, "ext", "anna", now=now)  # 150 хв
    times = [t for t, _ in slots]
    assert times[0] == "09:00"
    assert times[-1] == "17:30"  # 17:30 + 2.5 год = 20:00
    assert all(m == "anna" for _, m in slots)


def test_slots_hide_past_times():
    now = at(TOMORROW, "14:10")
    times = [t for t, _ in bot.free_slots(TOMORROW, "mani", "anna", now=now)]
    assert times[0] == "14:30"


def test_master_who_does_not_do_service_gets_no_slots():
    now = at(TOMORROW, "00:00")
    assert bot.free_slots(TOMORROW, "brows", "anna", now=now) == []


def test_any_master_falls_back_to_free_one():
    now = at(TOMORROW, "00:00")
    db.add_booking(2, "B", "1", "mani_gel", "anna", at(TOMORROW, "10:00"), 90)
    slots = dict(bot.free_slots(TOMORROW, "mani_gel", bot.ANY, now=now))
    assert slots["10:00"] == "olia"


def test_closed_day_has_no_slots():
    now = at(TOMORROW, "00:00")
    db.close_day(TOMORROW, "olia")
    assert bot.free_slots(TOMORROW, "brows", bot.ANY, now=now) == []
    assert bot.free_slots(TOMORROW, "mani", "anna", now=now)  # Анна працює
    db.close_day(TOMORROW, "*")
    assert bot.free_slots(TOMORROW, "mani", bot.ANY, now=now) == []
    db.open_day(TOMORROW, "*")
    db.open_day(TOMORROW, "olia")
    assert bot.free_slots(TOMORROW, "brows", "olia", now=now)


def test_fmt_duration():
    assert bot.fmt_duration(30) == "30 хв"
    assert bot.fmt_duration(60) == "1 год"
    assert bot.fmt_duration(150) == "2 год 30 хв"


# ---------- нагадування, відгуки, повторний запис ----------

def test_reminders_day_and_two_hours():
    fb = FakeBot()
    start = datetime(2026, 12, 10, 15, 0)
    db.add_booking(USER, "A", "1", "mani_gel", "anna", start, 90)

    run(bot.check_events(fb, start - timedelta(hours=23)))
    assert len(fb.sent) == 1 and "завтра" in fb.sent[0][1] and "Анни" in fb.sent[0][1]

    run(bot.check_events(fb, start - timedelta(hours=22)))
    assert len(fb.sent) == 1  # вдруге не дублює

    run(bot.check_events(fb, start - timedelta(minutes=100)))
    assert len(fb.sent) == 2 and "Вже скоро" in fb.sent[1][1]


def test_review_after_visit():
    fb = FakeBot()
    start = datetime(2026, 12, 10, 12, 0)
    bid = db.add_booking(USER, "A", "1", "brows", "olia", start, 45)
    for f in ("reminded", "reminded_day"):
        db.mark(bid, f)
    run(bot.check_events(fb, start + timedelta(minutes=45 + 60)))
    assert fb.sent == []  # ще рано
    run(bot.check_events(fb, start + timedelta(minutes=45 + 121)))
    assert len(fb.sent) == 1 and "Олі" in fb.sent[0][1]
    assert len(buttons(fb.sent[0][2]["reply_markup"])) == 5


def _past_visit(service, start, user=USER, master="anna"):
    bid = db.add_booking(user, "A", "1", service, master, start, bot.SERVICES[service][2])
    for f in ("reminded", "reminded_day", "review_asked"):
        db.mark(bid, f)
    return bid


def test_repeat_reminder_after_21_days():
    fb = FakeBot()
    visit = datetime(2026, 11, 1, 12, 0)
    bid = _past_visit("mani_gel", visit)
    run(bot.check_events(fb, visit + timedelta(days=20)))
    assert fb.sent == []
    run(bot.check_events(fb, visit + timedelta(days=21, minutes=1)))
    assert len(fb.sent) == 1 and "21 днів" in fb.sent[0][1]
    assert buttons(fb.sent[0][2]["reply_markup"])[0].callback_data == f"again:{bid}"
    run(bot.check_events(fb, visit + timedelta(days=22)))
    assert len(fb.sent) == 1  # один раз


def test_no_repeat_if_already_booked_again():
    fb = FakeBot()
    visit = datetime(2026, 11, 1, 12, 0)
    _past_visit("mani_gel", visit)
    db.add_booking(USER, "A", "1", "mani_gel", "anna", visit + timedelta(days=25), 90)
    run(bot.check_events(fb, visit + timedelta(days=21, minutes=1)))
    assert not any("днів" in t for _, t, _ in fb.sent)


def test_no_repeat_for_removal():
    fb = FakeBot()
    visit = datetime(2026, 11, 1, 12, 0)
    _past_visit("removal", visit)
    run(bot.check_events(fb, visit + timedelta(days=30)))
    assert fb.sent == []


def test_blocked_user_does_not_break_loop():
    class BrokenBot(FakeBot):
        async def send_message(self, chat_id, text, **kw):
            raise RuntimeError("bot was blocked by the user")

    start = datetime(2026, 12, 10, 15, 0)
    db.add_booking(USER, "A", "1", "mani", "anna", start, 60)
    run(bot.check_events(BrokenBot(), start - timedelta(hours=1)))  # не падає


# ---------- сценарій запису через обробники ----------

def test_full_booking_flow():
    state, fb = make_state(), FakeBot()

    async def flow():
        await bot.book_start(make_message("💅 Записатися"), state)

        cb = make_cb("srv:mani_gel")
        await bot.pick_service(cb, state)
        labels = [b.text for b in buttons(cb.message.edit_text.call_args.kwargs["reply_markup"])]
        assert labels == ["Анна", "Оля", "Будь-яка вільна"]

        await bot.pick_master(make_cb("mst:olia"), state)
        await bot.pick_day(make_cb(f"day:{TOMORROW.isoformat()}"), state)
        await bot.pick_time(make_cb("tm:12:00|olia"), state)

        bad = make_message("123")
        await bot.get_phone(bad, state)
        assert "неправильний" in last_text(bad.answer)

        msg = make_message("050 123 45 67")
        await bot.get_phone(msg, state)
        assert "Оля" in last_text(msg.answer) and "650 грн" in last_text(msg.answer)

        ok = make_cb("ok")
        await bot.confirm_yes(ok, state, fb, now=at(TOMORROW, "00:00") - timedelta(days=1))
        assert "Готово" in last_text(ok.message.edit_text)

    run(flow())
    [b] = db.day_bookings(TOMORROW)
    assert (b["master"], b["service"], b["start"][-5:], b["duration"]) == ("olia", "mani_gel", "12:00", 90)
    assert b["reminded_day"] == 0  # запис більш ніж за добу: добове нагадування ще буде
    assert fb.sent and "Новий запис" in fb.sent[0][1]  # адміну прийшло
    assert run(state.get_state()) is None


def test_single_master_service_skips_master_step():
    state = make_state()

    async def flow():
        await bot.book_start(make_message(), state)
        cb = make_cb("srv:brows")
        await bot.pick_service(cb, state)
        assert last_text(cb.message.edit_text) == "Оберіть день:"
        assert (await state.get_data())["master"] == "olia"
        assert await state.get_state() == bot.Booking.day.state

    run(flow())


def test_preset_master_shows_only_her_services():
    state = make_state()
    cb = make_cb("bookto:olia")
    run(bot.book_to_master(cb, state))
    keys = [b.callback_data for b in buttons(cb.message.answer.call_args.kwargs["reply_markup"])]
    assert "srv:brows" in keys and "srv:ext" not in keys
    assert "Олі" in last_text(cb.message.answer)


def test_taken_slot_is_rejected_on_confirm():
    state, fb = make_state(), FakeBot()

    async def flow():
        await state.set_state(bot.Booking.confirm)
        await state.update_data(service="mani", day=TOMORROW.isoformat(), time="10:00",
                                real_master="anna", phone="0501234567")
        db.add_booking(2, "Хтось", "1", "mani", "anna", at(TOMORROW, "10:00"), 60)
        cb = make_cb("ok")
        await bot.confirm_yes(cb, state, fb)
        assert "щойно зайняли" in last_text(cb.message.edit_text)

    run(flow())
    assert len(db.day_bookings(TOMORROW)) == 1


def test_book_again_prefills_service_and_master():
    state = make_state()
    bid = _past_visit("ext", datetime(2026, 11, 1, 12, 0))
    cb = make_cb(f"again:{bid}")
    run(bot.book_again(cb, state))
    data = run(state.get_data())
    assert data == {"service": "ext", "master": "anna"}
    assert run(state.get_state()) == bot.Booking.day.state

    stranger = make_cb(f"again:{bid}", user_id=222)
    run(bot.book_again(stranger, make_state()))
    stranger.answer.assert_called_with("Запис не знайдено", show_alert=True)


def test_rating_high_links_to_google_low_asks_feedback():
    fb = FakeBot()
    b1 = db.add_booking(USER, "A", "1", "mani", "anna", datetime(2026, 11, 1, 12), 60)
    b2 = db.add_booking(USER, "A", "1", "mani", "anna", datetime(2026, 11, 2, 12), 60)

    cb = make_cb(f"rate:{b1}:5")
    s1 = make_state()
    run(bot.rate(cb, s1, fb))
    assert buttons(cb.message.edit_text.call_args.kwargs["reply_markup"])[0].url == bot.REVIEW_URL

    cb = make_cb(f"rate:{b2}:2")
    s2 = make_state()
    run(bot.rate(cb, s2, fb))
    assert run(s2.get_state()) == bot.Feedback.text.state
    run(bot.feedback_text(make_message("Довго чекала"), s2, fb))
    assert any("Довго чекала" in t for _, t, _ in fb.sent)


def test_admin_close_day_warns_about_bookings():
    db.add_booking(USER, "Марія", "0501234567", "mani", "anna", at(TOMORROW, "10:00"), 60)
    cb = make_cb(f"adm:closeit:{TOMORROW.isoformat()}:anna", user_id=999)
    run(bot.admin_actions(cb))
    text = last_text(cb.message.edit_text)
    assert "закрито" in text and "Марія" in text
    assert db.is_closed(TOMORROW, "anna") and not db.is_closed(TOMORROW, "olia")


def test_admin_is_protected():
    cb = make_cb(f"adm:closeit:{TOMORROW.isoformat()}:*", user_id=USER)
    run(bot.admin_actions(cb))
    assert not db.is_closed(TOMORROW, "anna")


def test_texts_menu():
    m = make_message()
    run(bot.price(m))
    assert "Нарощування нігтів" in last_text(m.answer) and "2 год 30 хв" in last_text(m.answer)
    m = make_message()
    run(bot.masters(m))
    assert m.answer_photo.call_count == 2  # фото-заглушки лежать у photos/
    m = make_message()
    run(bot.works(m))
    assert len(m.answer_media_group.call_args.args[0]) == 4


# ---------- конфіг ----------

import pytest  # noqa: E402

import config  # noqa: E402


def write_salon(tmp_path, monkeypatch, text, name="test-salon"):
    monkeypatch.setattr(config, "SALONS_DIR", str(tmp_path))
    (tmp_path / name).mkdir()
    (tmp_path / name / "salon.yaml").write_text(text, encoding="utf-8")
    return name


MINIMAL = """
name: "Тест"
address: "Харків"
phone: "+380"
hours:
  open: "10:30"
  close: "19:00"
  days_off: [нд]
services:
  - id: cut
    name: "Стрижка"
    price: 400
    minutes: 60
masters:
  - id: ivan
    name: "Іван"
"""


def test_all_bundled_salons_are_valid():
    import os
    for name in os.listdir(config.SALONS_DIR):
        cfg = config.load(name)
        assert cfg["services"] and cfg["masters"]


def test_barber_config_all_services():
    bot.setup("barber-lab")
    assert bot.STUDIO_NAME == "Barber Lab"
    assert set(bot.masters_for("cut")) == {"max", "oleg"}
    assert bot.btn("book") == "💈 Записатися"
    bot.setup("nail-room")


def test_minimal_config_defaults_days_off_and_half_hours(tmp_path, monkeypatch):
    name = write_salon(tmp_path, monkeypatch, MINIMAL)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    bot.setup(name)
    db.init()
    assert bot.MASTERS["ivan"]["gen"] == "Іван"           # name_gen не обов'язкове
    assert bot.MASTERS["ivan"]["services"] == ["cut"]     # services за замовчуванням: all
    monday = TOMORROW + timedelta(days=(7 - TOMORROW.weekday()) % 7)
    sunday = monday + timedelta(days=6)
    times = [t for t, _ in bot.free_slots(monday, "cut", "ivan", now=at(monday, "00:00") - timedelta(days=1))]
    assert times[0] == "10:30" and times[-1] == "18:00"
    assert bot.free_slots(sunday, "cut", bot.ANY, now=at(monday, "00:00") - timedelta(days=1)) == []
    assert "вихідні: Нд" in bot.hours_text()
    m = make_message()
    run(bot.contacts(m))
    assert m.answer.call_args.kwargs["reply_markup"] is None  # без Instagram немає кнопки


@pytest.mark.parametrize("broken, expect", [
    (MINIMAL.replace('name: "Тест"', ""), "name"),
    (MINIMAL.replace('"10:30"', '"пів на одинадцяту"'), "hours.open"),
    (MINIMAL.replace("[нд]", "[неділя]"), "days_off"),
    (MINIMAL.replace("price: 400", "price: дешево"), "числами"),
    (MINIMAL + "    services: [cut, color]\n", "color"),
    (MINIMAL.replace("id: ivan", "id: Іван Петрович"), "латинськими"),
    (MINIMAL.replace("  - id: cut", "  - id: cut\n   oops"), "лапки"),
])
def test_config_errors_are_human_readable(tmp_path, monkeypatch, broken, expect):
    name = write_salon(tmp_path, monkeypatch, broken)
    with pytest.raises(config.ConfigError, match=expect):
        config.load(name)


def test_unknown_salon_lists_available():
    with pytest.raises(config.ConfigError, match="nail-room"):
        config.load("nope")


def test_now_local_uses_salon_timezone():
    from datetime import timezone
    kyiv = datetime.now(timezone.utc).astimezone(bot.CFG["tz"]).replace(tzinfo=None)
    assert abs((bot.now_local() - kyiv).total_seconds()) < 5
