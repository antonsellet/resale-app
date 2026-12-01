"""Telegram-бот для запису в барбершоп (демо для портфоліо).

Що вміє:
- запис: послуга -> майстер -> дата -> час -> телефон -> підтвердження
- показує тільки вільні слоти (зайняті ховаються)
- "Мої записи" з можливістю скасувати
- прайс і контакти
- сповіщення адміну про новий запис / скасування

Запуск: див. README.md
"""

import asyncio
import logging
import os
from urllib.parse import urlparse
from datetime import date, datetime, timedelta

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

import db

# ---------- Налаштування барбершопу (міняй під клієнта) ----------

SHOP_NAME = "Barber Lab"
ADDRESS = "Харків, вул. Прикладна, 1"
PHONE = "+380 00 000 00 00"

SERVICES = {
    "cut": ("Чоловіча стрижка", 450, 60),
    "beard": ("Оформлення бороди", 300, 30),
    "combo": ("Стрижка + борода", 650, 90),
    "kids": ("Дитяча стрижка", 350, 45),
}

BARBERS = {
    "max": "Макс",
    "oleg": "Олег",
    "any": "Будь-який вільний",
}

# Опис майстрів для картки з фото. Фото кладуться в папку photos/ як <ключ>.jpg (напр. photos/max.jpg)
BARBER_INFO = {
    "max": "Топ-барбер, 7 років досвіду. Фейди, кроп, класика. Не любить поспішати 😎",
    "oleg": "4 роки досвіду. Бороди, гоління небезпечною бритвою, текстурні стрижки.",
}
PHOTOS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "photos")

REMIND_BEFORE_MIN = 120      # нагадування клієнту за 2 години
REMIND_DAY_BEFORE_MIN = 24 * 60  # і за добу
REVIEW_AFTER_MIN = 120       # через скільки після візиту просити оцінку
REVIEW_URL = "https://maps.google.com"  # посилання на відгуки в Google Maps клієнта

WORK_START = 10  # з 10:00
WORK_END = 20    # до 20:00
SLOT_MINUTES = 30
DAYS_AHEAD = 7
WEEKDAY_UA = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]

# -----------------------------------------------------------------

router = Router()


class Feedback(StatesGroup):
    text = State()


class Booking(StatesGroup):
    service = State()
    barber = State()
    day = State()
    time = State()
    phone = State()
    confirm = State()


MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="✂️ Записатися")],
        [KeyboardButton(text="💈 Наші майстри"), KeyboardButton(text="💰 Прайс")],
        [KeyboardButton(text="📋 Мої записи"), KeyboardButton(text="📍 Контакти")],
    ],
    resize_keyboard=True,
)


def kb(rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows]
    )


def free_slots(day: date, service_key: str, barber_key: str, now: datetime | None = None):
    """Повертає список вільних слотів [(час 'HH:MM', майстер)] на день."""
    now = now or datetime.now()
    duration = SERVICES[service_key][2]
    barbers = [b for b in BARBERS if b != "any"] if barber_key == "any" else [barber_key]
    barbers = [b for b in barbers if not db.is_closed(day, b)]
    result = []
    t = datetime.combine(day, datetime.min.time()).replace(hour=WORK_START)
    end_of_day = t.replace(hour=WORK_END)
    while t + timedelta(minutes=duration) <= end_of_day:
        if t > now:
            for b in barbers:
                if db.is_free(b, t, duration):
                    result.append((t.strftime("%H:%M"), b))
                    break
        t += timedelta(minutes=SLOT_MINUTES)
    return result


# ---------- Головне меню ----------

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        f"Привіт! Це бот барбершопу <b>{SHOP_NAME}</b> 💈\n\n"
        "Тут можна записатися на стрижку за хвилину, без дзвінків.",
        reply_markup=MAIN_KB,
    )


@router.message(F.text == "💰 Прайс")
async def price(message: Message):
    lines = [f"• {name} — <b>{p} грн</b> ({m} хв)" for name, p, m in SERVICES.values()]
    await message.answer("<b>Прайс</b>\n\n" + "\n".join(lines))


@router.message(F.text == "📍 Контакти")
async def contacts(message: Message):
    await message.answer(
        f"<b>{SHOP_NAME}</b>\n📍 {ADDRESS}\n📞 {PHONE}\n🕙 Щодня {WORK_START}:00–{WORK_END}:00"
    )


# ---------- Майстри з фото ----------

def barber_photo(key: str):
    for ext in ("jpg", "jpeg", "png"):
        path = os.path.join(PHOTOS_DIR, f"{key}.{ext}")
        if os.path.exists(path):
            return FSInputFile(path)
    return None


@router.message(F.text == "💈 Наші майстри")
async def masters(message: Message):
    for key, info in BARBER_INFO.items():
        caption = f"<b>{BARBERS[key]}</b>\n{info}"
        markup = kb([[(f"✂️ Записатися до {BARBERS[key]}а", f"bookto:{key}")]])
        photo = barber_photo(key)
        if photo:
            await message.answer_photo(photo, caption=caption, reply_markup=markup)
        else:
            await message.answer(caption, reply_markup=markup)


@router.callback_query(F.data.startswith("bookto:"))
async def book_to_barber(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.update_data(preset_barber=cb.data.split(":")[1])
    await state.set_state(Booking.service)
    await cb.message.answer(f"Запис до <b>{BARBERS[cb.data.split(':')[1]]}а</b>. Обери послугу:", reply_markup=service_kb())
    await cb.answer()


# ---------- Запис ----------

def service_kb():
    return kb([[(f"{n} · {p} грн", f"srv:{k}")] for k, (n, p, _) in SERVICES.items()])


@router.message(F.text == "✂️ Записатися")
@router.message(Command("book"))
async def book_start(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Booking.service)
    await message.answer("Обери послугу:", reply_markup=service_kb())


@router.callback_query(Booking.service, F.data.startswith("srv:"))
async def pick_service(cb: CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[1]
    await state.update_data(service=key)
    data = await state.get_data()
    if data.get("preset_barber"):
        await state.update_data(barber=data["preset_barber"])
        await show_days(cb, state)
        await cb.answer()
        return
    await state.set_state(Booking.barber)
    rows = [[(name, f"brb:{k}")] for k, name in BARBERS.items()]
    await cb.message.edit_text(f"Послуга: <b>{SERVICES[key][0]}</b>\n\nДо якого майстра?", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.barber, F.data.startswith("brb:"))
async def pick_barber(cb: CallbackQuery, state: FSMContext):
    await state.update_data(barber=cb.data.split(":")[1])
    await show_days(cb, state)


async def show_days(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Booking.day)
    today = date.today()
    buttons = []
    for i in range(DAYS_AHEAD):
        d = today + timedelta(days=i)
        label = "Сьогодні" if i == 0 else "Завтра" if i == 1 else f"{WEEKDAY_UA[d.weekday()]} {d:%d.%m}"
        buttons.append((label, f"day:{d.isoformat()}"))
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    await cb.message.edit_text("Обери день:", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.day, F.data.startswith("day:"))
async def pick_day(cb: CallbackQuery, state: FSMContext):
    day = date.fromisoformat(cb.data.split(":", 1)[1])
    data = await state.get_data()
    slots = free_slots(day, data["service"], data["barber"])
    if not slots:
        await cb.answer("На цей день вільних віконець немає 😔 Обери інший.", show_alert=True)
        return
    await state.update_data(day=day.isoformat())
    await state.set_state(Booking.time)
    buttons = [(t, f"tm:{t}|{b}") for t, b in slots]
    rows = [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
    rows.append([("⬅️ Інший день", "back:day")])
    await cb.message.edit_text(f"Вільний час на {day:%d.%m}:", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.time, F.data == "back:day")
async def back_to_day(cb: CallbackQuery, state: FSMContext):
    await show_days(cb, state)


@router.callback_query(Booking.time, F.data.startswith("tm:"))
async def pick_time(cb: CallbackQuery, state: FSMContext):
    t, barber = cb.data[3:].split("|")
    await state.update_data(time=t, real_barber=barber)
    await state.set_state(Booking.phone)
    await cb.message.edit_text(f"Час: <b>{t}</b> ✅")
    phone_kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Надіслати номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await cb.message.answer("Залиш номер телефону, щоб майстер міг зв'язатися:", reply_markup=phone_kb)
    await cb.answer()


@router.message(Booking.phone)
async def get_phone(message: Message, state: FSMContext):
    phone = message.contact.phone_number if message.contact else (message.text or "").strip()
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) < 10:
        await message.answer("Схоже, номер неправильний. Натисни кнопку або напиши номер, напр. 0501234567")
        return
    await state.update_data(phone=phone)
    await state.set_state(Booking.confirm)
    d = await state.get_data()
    name, p, _ = SERVICES[d["service"]]
    day = date.fromisoformat(d["day"])
    await message.answer("Майже готово!", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        "<b>Перевір запис:</b>\n\n"
        f"✂️ {name} — {p} грн\n"
        f"👤 Майстер: {BARBERS[d['real_barber']]}\n"
        f"📅 {WEEKDAY_UA[day.weekday()]}, {day:%d.%m} о {d['time']}\n"
        f"📞 {phone}",
        reply_markup=kb([[("✅ Підтвердити", "ok"), ("❌ Скасувати", "cancel")]]),
    )


@router.callback_query(Booking.confirm, F.data == "cancel")
async def confirm_no(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("Запис скасовано.")
    await cb.message.answer("Головне меню 👇", reply_markup=MAIN_KB)
    await cb.answer()


@router.callback_query(Booking.confirm, F.data == "ok")
async def confirm_yes(cb: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    start_dt = datetime.fromisoformat(f"{d['day']}T{d['time']}")
    duration = SERVICES[d["service"]][2]
    if not db.is_free(d["real_barber"], start_dt, duration):
        await state.clear()
        await cb.message.edit_text("Ой, цей час щойно зайняли 😅 Спробуй обрати інший.")
        await cb.message.answer("Головне меню 👇", reply_markup=MAIN_KB)
        await cb.answer()
        return
    booking_id = db.add_booking(
        user_id=cb.from_user.id,
        user_name=cb.from_user.full_name,
        phone=d["phone"],
        service=d["service"],
        barber=d["real_barber"],
        start=start_dt,
        duration=duration,
    )
    left = start_dt - datetime.now()
    if left <= timedelta(minutes=REMIND_DAY_BEFORE_MIN):
        db.mark(booking_id, "reminded_day")  # до запису менше доби, "добове" нагадування не потрібне
    if left <= timedelta(minutes=REMIND_BEFORE_MIN):
        db.mark(booking_id, "reminded")
    await state.clear()
    await cb.message.edit_text(
        f"🎉 Готово! Чекаємо тебе {start_dt:%d.%m} о {start_dt:%H:%M}.\n📍 {ADDRESS}"
    )
    await cb.message.answer("Головне меню 👇", reply_markup=MAIN_KB)
    await cb.answer()
    await notify_admin(
        bot,
        f"🆕 Новий запис #{booking_id}\n"
        f"{SERVICES[d['service']][0]}, {BARBERS[d['real_barber']]}\n"
        f"{start_dt:%d.%m %H:%M}\n{cb.from_user.full_name}, {d['phone']}",
    )


# ---------- Мої записи ----------

@router.message(F.text == "📋 Мої записи")
async def my_bookings(message: Message):
    items = db.user_bookings(message.from_user.id, datetime.now())
    if not items:
        await message.answer("У тебе поки немає записів. Тисни «✂️ Записатися» 👇")
        return
    for b in items:
        start_dt = datetime.fromisoformat(b["start"])
        await message.answer(
            f"✂️ {SERVICES[b['service']][0]}\n👤 {BARBERS[b['barber']]}\n📅 {start_dt:%d.%m о %H:%M}",
            reply_markup=kb([[("❌ Скасувати запис", f"del:{b['id']}")]]),
        )


@router.callback_query(F.data.startswith("del:"))
async def delete_booking(cb: CallbackQuery, bot: Bot):
    booking_id = int(cb.data.split(":")[1])
    b = db.cancel_booking(booking_id, cb.from_user.id)
    if not b:
        await cb.answer("Запис не знайдено", show_alert=True)
        return
    await cb.message.edit_text("Запис скасовано ✅")
    await cb.answer()
    start_dt = datetime.fromisoformat(b["start"])
    await notify_admin(bot, f"❌ Скасовано запис #{booking_id}: {start_dt:%d.%m %H:%M}, {b['user_name']}")


# ---------- Адмін ----------

async def notify_admin(bot: Bot, text: str):
    admin_id = os.getenv("ADMIN_ID")
    if admin_id:
        try:
            await bot.send_message(int(admin_id), text)
        except Exception as e:  # адмін ще не писав боту, або неправильний ID
            logging.warning("Не вдалося надіслати адміну: %s", e)


@router.message(Command("today"))
async def admin_today(message: Message):
    if is_admin(message.from_user.id):
        await message.answer(bookings_text(date.today()))


@router.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Твій Telegram ID: <code>{message.from_user.id}</code>")


# ---------- Нагадування та відгуки ----------

def cancel_kb(booking_id):
    return kb([[("❌ Скасувати запис", f"del:{booking_id}")]])


async def send_safe(bot: Bot, chat_id: int, text: str, **kw):
    try:
        await bot.send_message(chat_id, text, **kw)
    except Exception as e:  # клієнт заблокував бота тощо
        logging.warning("Не вдалося надіслати %s: %s", chat_id, e)


async def check_events(bot: Bot, now: datetime):
    """Нагадування за добу, за 2 години і прохання оцінити візит."""
    for b in db.due("reminded_day", now, now + timedelta(minutes=REMIND_DAY_BEFORE_MIN)):
        start_dt = datetime.fromisoformat(b["start"])
        await send_safe(
            bot, b["user_id"],
            f"📅 Нагадуємо: завтра о <b>{start_dt:%H:%M}</b> у тебе "
            f"{SERVICES[b['service']][0].lower()} у майстра {BARBERS[b['barber']]}а.\n"
            f"Плани змінились? Скасуй запис кнопкою нижче.",
            reply_markup=cancel_kb(b["id"]),
        )
        db.mark(b["id"], "reminded_day")

    for b in db.due("reminded", now, now + timedelta(minutes=REMIND_BEFORE_MIN)):
        start_dt = datetime.fromisoformat(b["start"])
        await send_safe(
            bot, b["user_id"],
            f"⏰ Вже скоро! Сьогодні о <b>{start_dt:%H:%M}</b> у тебе "
            f"{SERVICES[b['service']][0].lower()} у майстра {BARBERS[b['barber']]}а.\n"
            f"📍 {ADDRESS}\n\nНе встигаєш? Скасуй, щоб віконце забрав хтось інший 🙏",
            reply_markup=cancel_kb(b["id"]),
        )
        db.mark(b["id"], "reminded")

    for b in db.finished_without_review(now - timedelta(minutes=REVIEW_AFTER_MIN)):
        stars = [(f"{'⭐' * n}", f"rate:{b['id']}:{n}") for n in range(1, 6)]
        await send_safe(
            bot, b["user_id"],
            f"Привіт! Як тобі візит до {BARBERS[b['barber']]}а? Оціни, будь ласка 🙏",
            reply_markup=kb([stars[:3], stars[3:]]),
        )
        db.mark(b["id"], "review_asked")


async def events_loop(bot: Bot):
    while True:
        try:
            await check_events(bot, datetime.now())
        except Exception:
            logging.exception("Помилка в нагадуваннях")
        await asyncio.sleep(60)


@router.callback_query(F.data.startswith("rate:"))
async def rate(cb: CallbackQuery, state: FSMContext, bot: Bot):
    _, booking_id, n = cb.data.split(":")
    b = db.set_rating(int(booking_id), cb.from_user.id, int(n))
    if not b:
        await cb.answer()
        return
    stars = "⭐" * int(n)
    if int(n) >= 4:
        await cb.message.edit_text(
            f"{stars}\nДякуємо! Будемо раді відгуку в Google, це дуже допомагає нам 💛",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="✍️ Залишити відгук", url=REVIEW_URL)]]
            ),
        )
    else:
        await state.set_state(Feedback.text)
        await state.update_data(booking_id=b["id"])
        await cb.message.edit_text(f"{stars}\nШкода 😔 Напиши, що було не так, і власник обов'язково це прочитає.")
    await cb.answer()
    await notify_admin(bot, f"{stars} Оцінка від {b['user_name']} ({BARBERS[b['barber']]})")


@router.message(Feedback.text)
async def feedback_text(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await message.answer("Дякуємо, передали власнику 🙏", reply_markup=MAIN_KB)
    await notify_admin(bot, f"💬 Скарга від {message.from_user.full_name}:\n{message.text}")


# ---------- Адмінка: закрити/відкрити день ----------

def is_admin(user_id: int) -> bool:
    return str(user_id) == os.getenv("ADMIN_ID")


def day_label(d: date) -> str:
    return f"{WEEKDAY_UA[d.weekday()]} {d:%d.%m}"


def bookings_text(day: date) -> str:
    items = db.day_bookings(day)
    if not items:
        return f"На {day:%d.%m} записів немає."
    lines = [
        f"{datetime.fromisoformat(b['start']):%H:%M} · {BARBERS[b['barber']]} · "
        f"{SERVICES[b['service']][0]} · {b['user_name']} {b['phone']}"
        for b in items
    ]
    return f"<b>Записи на {day:%d.%m}:</b>\n\n" + "\n".join(lines)


ADMIN_KB = kb([
    [("📅 Сьогодні", "adm:today"), ("📅 Завтра", "adm:tomorrow")],
    [("🚫 Закрити день", "adm:close"), ("✅ Відкрити день", "adm:open")],
])


@router.message(Command("admin"))
async def admin_menu(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer("<b>Адмінка</b> 🛠", reply_markup=ADMIN_KB)


@router.callback_query(F.data.startswith("adm:"))
async def admin_actions(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    parts = cb.data.split(":")
    action = parts[1]
    today = date.today()
    if action in ("today", "tomorrow"):
        d = today if action == "today" else today + timedelta(days=1)
        await cb.message.answer(bookings_text(d))
    elif action == "close":
        days = [(day_label(today + timedelta(days=i)), f"adm:closeday:{(today + timedelta(days=i)).isoformat()}")
                for i in range(14)]
        await cb.message.answer("Який день закрити?", reply_markup=kb([days[i:i + 3] for i in range(0, 14, 3)]))
    elif action == "closeday":
        d = parts[2]
        rows = [[("Весь барбершоп", f"adm:closeit:{d}:*")]] + [
            [(f"Тільки {name}", f"adm:closeit:{d}:{k}")] for k, name in BARBERS.items() if k != "any"
        ]
        await cb.message.edit_text(f"Закрити {date.fromisoformat(d):%d.%m} для кого?", reply_markup=kb(rows))
    elif action == "closeit":
        d, who = date.fromisoformat(parts[2]), parts[3]
        db.close_day(d, who)
        busy = [b for b in db.day_bookings(d) if who == "*" or b["barber"] == who]
        msg = f"🚫 {day_label(d)} закрито ({'весь барбершоп' if who == '*' else BARBERS[who]}). Нові записи на цей день неможливі."
        if busy:
            msg += f"\n\n⚠️ Вже є записи ({len(busy)}), зв'яжись з клієнтами:\n" + "\n".join(
                f"{datetime.fromisoformat(b['start']):%H:%M} {b['user_name']} {b['phone']}" for b in busy
            )
        await cb.message.edit_text(msg)
    elif action == "open":
        closed = db.closed_days(today)
        if not closed:
            await cb.message.answer("Закритих днів немає.")
        else:
            rows = [[(f"{day_label(date.fromisoformat(c['day']))} · "
                      f"{'всі' if c['barber'] == '*' else BARBERS[c['barber']]}",
                      f"adm:openit:{c['day']}:{c['barber']}")] for c in closed]
            await cb.message.answer("Який день відкрити?", reply_markup=kb(rows))
    elif action == "openit":
        db.open_day(date.fromisoformat(parts[2]), parts[3])
        await cb.message.edit_text(f"✅ {day_label(date.fromisoformat(parts[2]))} знову відкрито для запису.")
    await cb.answer()


@router.callback_query()
async def stale_button(cb: CallbackQuery):
    """Кнопка зі старого повідомлення (крок запису загубився) — не мовчимо."""
    await cb.answer("Цей запис застарів. Натисніть «Записатися» в меню ще раз 🙏", show_alert=True)


async def main():
    from aiogram.client.default import DefaultBotProperties

    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Немає BOT_TOKEN. Дивись README.md, як його отримати.")
    logging.basicConfig(level=logging.INFO)
    db.init()
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    dp.include_router(router)
    asyncio.create_task(events_loop(bot))
    if os.getenv("PORT"):
        await run_webhook(bot, dp)
    else:
        await dp.start_polling(bot)


async def run_webhook(bot: Bot, dp: Dispatcher):
    """Режим для хостингу (alwaysdata «User program»): Telegram сам шле оновлення на наш адрес."""
    import hashlib

    from aiohttp import web
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler

    base = os.environ["WEBHOOK_URL"].rstrip("/")  # напр. https://antonbots.alwaysdata.net/barber
    secret = hashlib.sha256(bot.token.encode()).hexdigest()[:32]
    path = urlparse(base).path.rstrip("/") + "/tg"
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=path)

    async def ping(_):
        return web.Response(text="ok")

    app.router.add_get(urlparse(base).path.rstrip("/") + "/ping", ping)
    app.router.add_get("/", ping)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, os.getenv("IP", "::"), int(os.environ["PORT"])).start()
    await bot.set_webhook(base + "/tg", secret_token=secret, drop_pending_updates=False)
    logging.info("Webhook запущено")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
