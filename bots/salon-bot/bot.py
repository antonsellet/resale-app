"""Універсальний Telegram-бот запису для будь-якого салону (барбершоп, манікюр, брови, масаж...).

Всі дані салону (назва, послуги, ціни, майстри, графік, адреса, фото) лежать у
salons/<назва-салону>/salon.yaml + salons/<назва-салону>/photos/. Код міняти не треба.

Запуск:  python bot.py nail-room     (або змінна SALON=nail-room)
Що вміє:
- запис: послуга -> майстер -> дата -> час -> телефон -> підтвердження
- кожен майстер робить тільки свої послуги, показує тільки вільний час
- "Мої записи" з можливістю скасувати, картки майстрів з фото, галерея робіт
- нагадування за добу і за 2 години, оцінка після візиту з відгуком у Google
- нагадування "пора знову" через N днів і запис в один клік
- /admin: записи на сьогодні/завтра, закрити або відкрити день
"""

import asyncio
import glob
import logging
import os
import sys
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
    InputMediaPhoto,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

import config
import db

# ---------- Налаштування беруться з salons/<салон>/salon.yaml ----------

ANY = "any"  # "будь-хто вільний"
REMIND_BEFORE_MIN = 120          # нагадування за 2 години
REMIND_DAY_BEFORE_MIN = 24 * 60  # і за добу
REVIEW_AFTER_MIN = 120           # через скільки після візиту просити оцінку
WEEKDAY_UA = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]

CFG: dict = {}
SERVICES: dict = {}
MASTERS: dict = {}
STUDIO_NAME = ADDRESS = PHONE = ""
INSTAGRAM_URL = REVIEW_URL = None
PHOTOS_DIR = WORKS_DIR = ""
MAIN_KB = None


def setup(salon: str):
    """Завантажує конфіг салону і готує бота під нього."""
    global CFG, SERVICES, MASTERS, STUDIO_NAME, ADDRESS, PHONE, INSTAGRAM_URL, REVIEW_URL
    global PHOTOS_DIR, WORKS_DIR, MAIN_KB
    CFG = config.load(salon)
    SERVICES, MASTERS = CFG["services"], CFG["masters"]
    STUDIO_NAME, ADDRESS, PHONE = CFG["name"], CFG["address"], CFG["phone"]
    INSTAGRAM_URL, REVIEW_URL = CFG["instagram"], CFG["review_url"]
    PHOTOS_DIR = os.path.join(CFG["folder"], "photos")   # фото майстрів: photos/<id>.jpg
    WORKS_DIR = os.path.join(PHOTOS_DIR, "works")        # фото робіт (до 10 штук)
    db.DB_PATH = os.getenv("DB_PATH") or os.path.join(CFG["folder"], "bookings.db")
    MAIN_KB = build_main_kb()


def now_local() -> datetime:
    """Поточний час у часовому поясі салону (сервер може бути в іншій країні)."""
    return datetime.now(CFG["tz"]).replace(tzinfo=None)


def today_local() -> date:
    return now_local().date()


def btn(key: str) -> str:
    return {
        "book": f"{CFG['emoji']} Записатися",
        "masters": CFG["texts"]["masters_button"],
        "works": CFG["texts"]["works_button"],
        "price": "💰 Прайс",
        "my": "📋 Мої записи",
        "contacts": "📍 Контакти",
    }[key]


def is_btn(key: str):
    """Фільтр: повідомлення = текст кнопки меню (тексти беруться з конфігу)."""
    return F.text.func(lambda t: bool(CFG) and t == btn(key))


def build_main_kb():
    second = [KeyboardButton(text=btn("masters"))]
    if works_photos():
        second.append(KeyboardButton(text=btn("works")))
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=btn("book"))],
            second,
            [KeyboardButton(text=btn("price")), KeyboardButton(text=btn("my"))],
            [KeyboardButton(text=btn("contacts"))],
        ],
        resize_keyboard=True,
    )


def hours_text() -> str:
    o, c = CFG["open"], CFG["close"]
    t = f"{o // 60}:{o % 60:02d}–{c // 60}:{c % 60:02d}"
    off = CFG["days_off"]
    if not off:
        return f"Щодня {t}"
    return f"{t}, вихідні: {', '.join(WEEKDAY_UA[d] for d in sorted(off))}"


# -----------------------------------------------------------------

router = Router()


class Feedback(StatesGroup):
    text = State()


class Booking(StatesGroup):
    service = State()
    master = State()
    day = State()
    time = State()
    phone = State()
    confirm = State()




def main_kb():
    return MAIN_KB


def kb(rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows]
    )


def master_name(key: str) -> str:
    return MASTERS[key]["name"]


def master_gen(key: str) -> str:
    return MASTERS[key]["gen"]


def masters_for(service_key: str) -> list[str]:
    """Майстрині, які роблять цю послугу."""
    return [k for k, m in MASTERS.items() if service_key in m["services"]]


def free_slots(day: date, service_key: str, master_key: str, now: datetime | None = None):
    """Повертає список вільних слотів [(час 'HH:MM', майстриня)] на день."""
    now = now or now_local()
    duration = SERVICES[service_key][2]
    candidates = masters_for(service_key)
    masters = candidates if master_key == ANY else [m for m in candidates if m == master_key]
    masters = [m for m in masters if not db.is_closed(day, m)]
    result = []
    if day.weekday() in CFG["days_off"]:
        return []
    midnight = datetime.combine(day, datetime.min.time())
    t = midnight + timedelta(minutes=CFG["open"])
    end_of_day = midnight + timedelta(minutes=CFG["close"])
    while t + timedelta(minutes=duration) <= end_of_day:
        if t > now:
            for m in masters:
                if db.is_free(m, t, duration):
                    result.append((t.strftime("%H:%M"), m))
                    break
        t += timedelta(minutes=CFG["slot"])
    return result


def fmt_duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} год {m} хв"
    return f"{h} год" if h else f"{m} хв"


# ---------- Головне меню ----------

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        f"Вітаємо в <b>{STUDIO_NAME}</b> {CFG['emoji']}\n\n{CFG['welcome']}",
        reply_markup=main_kb(),
    )


@router.message(is_btn("price"))
async def price(message: Message):
    lines = [f"• {name} — <b>{p} грн</b> ({fmt_duration(m)})" for name, p, m, _ in SERVICES.values()]
    await message.answer("<b>Прайс</b>\n\n" + "\n".join(lines))


@router.message(is_btn("contacts"))
async def contacts(message: Message):
    await message.answer(
        f"<b>{STUDIO_NAME}</b>\n📍 {ADDRESS}\n📞 {PHONE}\n🕙 {hours_text()}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="📸 Instagram", url=INSTAGRAM_URL)]]
        ) if INSTAGRAM_URL else None,
    )


# ---------- Майстри та роботи ----------

def find_photo(key: str):
    for ext in ("jpg", "jpeg", "png"):
        path = os.path.join(PHOTOS_DIR, f"{key}.{ext}")
        if os.path.exists(path):
            return FSInputFile(path)
    return None


def works_photos() -> list[str]:
    files = []
    for ext in ("jpg", "jpeg", "png"):
        files += glob.glob(os.path.join(WORKS_DIR, f"*.{ext}"))
    return sorted(files)[:10]  # Telegram дозволяє до 10 фото в альбомі


@router.message(is_btn("masters"))
async def masters(message: Message):
    for key, m in MASTERS.items():
        services = ", ".join(SERVICES[s][0].lower() for s in m["services"])
        caption = f"<b>{m['name']}</b>\n{m['info']}\n\n<i>Робить: {services}</i>".replace("\n\n\n", "\n\n")
        markup = kb([[(f"{CFG['emoji']} Записатися до {m['gen']}", f"bookto:{key}")]])
        photo = find_photo(key)
        if photo:
            await message.answer_photo(photo, caption=caption, reply_markup=markup)
        else:
            await message.answer(caption, reply_markup=markup)


@router.message(is_btn("works"))
async def works(message: Message):
    files = works_photos()
    if files:
        await message.answer_media_group([InputMediaPhoto(media=FSInputFile(f)) for f in files])
    rows = [[InlineKeyboardButton(text=btn("book"), callback_data="book")]]
    if INSTAGRAM_URL:
        rows.insert(0, [InlineKeyboardButton(text="📸 Дивитися Instagram", url=INSTAGRAM_URL)])
    await message.answer(
        "Більше робіт у нашому Instagram 👇" if INSTAGRAM_URL else "Сподобалось? Записуйтесь 👇",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("bookto:"))
async def book_to_master(cb: CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[1]
    await state.clear()
    await state.update_data(preset_master=key)
    await state.set_state(Booking.service)
    await cb.message.answer(f"Запис до <b>{master_gen(key)}</b>. Оберіть послугу:", reply_markup=service_kb(key))
    await cb.answer()


# ---------- Запис ----------

def service_kb(master_key: str | None = None):
    keys = MASTERS[master_key]["services"] if master_key else list(SERVICES)
    return kb([[(f"{SERVICES[k][0]} · {SERVICES[k][1]} грн", f"srv:{k}")] for k in keys])


@router.message(is_btn("book"))
@router.message(Command("book"))
async def book_start(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Booking.service)
    await message.answer("Оберіть послугу:", reply_markup=service_kb())


@router.callback_query(F.data == "book")
async def book_start_cb(cb: CallbackQuery, state: FSMContext):
    await book_start(cb.message, state)
    await cb.answer()


@router.callback_query(Booking.service, F.data.startswith("srv:"))
async def pick_service(cb: CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[1]
    await state.update_data(service=key)
    data = await state.get_data()
    if data.get("preset_master"):
        await state.update_data(master=data["preset_master"])
        await show_days(cb, state)
        return
    options = masters_for(key)
    if len(options) == 1:  # послугу робить лише один майстер, не питаємо
        await state.update_data(master=options[0])
        await show_days(cb, state)
        return
    await state.set_state(Booking.master)
    rows = [[(master_name(k), f"mst:{k}")] for k in options] + [[(CFG["texts"]["any_master"], f"mst:{ANY}")]]
    await cb.message.edit_text(f"Послуга: <b>{SERVICES[key][0]}</b>\n\nДо кого записатися?", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.master, F.data.startswith("mst:"))
async def pick_master(cb: CallbackQuery, state: FSMContext):
    await state.update_data(master=cb.data.split(":")[1])
    await show_days(cb, state)


async def show_days(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Booking.day)
    today = today_local()
    buttons = []
    for i in range(CFG["days_ahead"]):
        d = today + timedelta(days=i)
        if d.weekday() in CFG["days_off"]:
            continue
        label = "Сьогодні" if i == 0 else "Завтра" if i == 1 else f"{WEEKDAY_UA[d.weekday()]} {d:%d.%m}"
        buttons.append((label, f"day:{d.isoformat()}"))
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    await cb.message.edit_text("Оберіть день:", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.day, F.data.startswith("day:"))
async def pick_day(cb: CallbackQuery, state: FSMContext):
    day = date.fromisoformat(cb.data.split(":", 1)[1])
    data = await state.get_data()
    slots = free_slots(day, data["service"], data["master"])
    if not slots:
        await cb.answer("На цей день вільних віконець немає 😔 Оберіть інший.", show_alert=True)
        return
    await state.update_data(day=day.isoformat())
    await state.set_state(Booking.time)
    buttons = [(t, f"tm:{t}|{m}") for t, m in slots]
    rows = [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
    rows.append([("⬅️ Інший день", "back:day")])
    await cb.message.edit_text(f"Вільний час на {day:%d.%m}:", reply_markup=kb(rows))
    await cb.answer()


@router.callback_query(Booking.time, F.data == "back:day")
async def back_to_day(cb: CallbackQuery, state: FSMContext):
    await show_days(cb, state)


@router.callback_query(Booking.time, F.data.startswith("tm:"))
async def pick_time(cb: CallbackQuery, state: FSMContext):
    t, master = cb.data[3:].split("|")
    await state.update_data(time=t, real_master=master)
    await state.set_state(Booking.phone)
    await cb.message.edit_text(f"Час: <b>{t}</b> ✅")
    phone_kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Надіслати номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await cb.message.answer("Залиште номер телефону, щоб майстер міг зв'язатися:", reply_markup=phone_kb)
    await cb.answer()


@router.message(Booking.phone)
async def get_phone(message: Message, state: FSMContext):
    phone = message.contact.phone_number if message.contact else (message.text or "").strip()
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) < 10:
        await message.answer("Схоже, номер неправильний. Натисніть кнопку або напишіть номер, напр. 0501234567")
        return
    await state.update_data(phone=phone)
    await state.set_state(Booking.confirm)
    d = await state.get_data()
    name, p, minutes, _ = SERVICES[d["service"]]
    day = date.fromisoformat(d["day"])
    await message.answer("Майже готово!", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        "<b>Перевірте запис:</b>\n\n"
        f"{CFG['emoji']} {name} — {p} грн ({fmt_duration(minutes)})\n"
        f"👤 Майстер: {master_name(d['real_master'])}\n"
        f"📅 {WEEKDAY_UA[day.weekday()]}, {day:%d.%m} о {d['time']}\n"
        f"📞 {phone}",
        reply_markup=kb([[("✅ Підтвердити", "ok"), ("❌ Скасувати", "cancel")]]),
    )


@router.callback_query(Booking.confirm, F.data == "cancel")
async def confirm_no(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("Запис скасовано.")
    await cb.message.answer("Головне меню 👇", reply_markup=main_kb())
    await cb.answer()


@router.callback_query(Booking.confirm, F.data == "ok")
async def confirm_yes(cb: CallbackQuery, state: FSMContext, bot: Bot, now: datetime | None = None):
    now = now or now_local()
    d = await state.get_data()
    start_dt = datetime.fromisoformat(f"{d['day']}T{d['time']}")
    duration = SERVICES[d["service"]][2]
    if db.is_closed(start_dt.date(), d["real_master"]) or not db.is_free(d["real_master"], start_dt, duration):
        await state.clear()
        await cb.message.edit_text("Ой, цей час щойно зайняли 😅 Спробуйте обрати інший.")
        await cb.message.answer("Головне меню 👇", reply_markup=main_kb())
        await cb.answer()
        return
    booking_id = db.add_booking(
        user_id=cb.from_user.id,
        user_name=cb.from_user.full_name,
        phone=d["phone"],
        service=d["service"],
        master=d["real_master"],
        start=start_dt,
        duration=duration,
    )
    left = start_dt - now
    if left <= timedelta(minutes=REMIND_DAY_BEFORE_MIN):
        db.mark(booking_id, "reminded_day")  # до запису менше доби, "добове" нагадування не потрібне
    if left <= timedelta(minutes=REMIND_BEFORE_MIN):
        db.mark(booking_id, "reminded")
    await state.clear()
    await cb.message.edit_text(
        f"🎉 Готово! Чекаємо вас {start_dt:%d.%m} о {start_dt:%H:%M}.\n📍 {ADDRESS}\n\n"
        "Нагадаємо за добу і за 2 години 💛"
    )
    await cb.message.answer("Головне меню 👇", reply_markup=main_kb())
    await cb.answer()
    await notify_admin(
        bot,
        f"🆕 Новий запис #{booking_id}\n"
        f"{SERVICES[d['service']][0]}, {master_name(d['real_master'])}\n"
        f"{start_dt:%d.%m %H:%M}\n{cb.from_user.full_name}, {d['phone']}",
    )


# ---------- Мої записи ----------

@router.message(is_btn("my"))
async def my_bookings(message: Message):
    items = db.user_bookings(message.from_user.id, now_local())
    if not items:
        await message.answer(f"У вас поки немає записів. Тисніть «{btn('book')}» 👇")
        return
    for b in items:
        start_dt = datetime.fromisoformat(b["start"])
        await message.answer(
            f"{CFG['emoji']} {SERVICES[b['service']][0]}\n👤 {master_name(b['master'])}\n📅 {start_dt:%d.%m о %H:%M}",
            reply_markup=cancel_kb(b["id"]),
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
        await message.answer(bookings_text(today_local()))


@router.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Ваш Telegram ID: <code>{message.from_user.id}</code>")


# ---------- Нагадування, відгуки, повторний запис ----------

def cancel_kb(booking_id):
    return kb([[("❌ Скасувати запис", f"del:{booking_id}")]])


async def send_safe(bot: Bot, chat_id: int, text: str, **kw):
    try:
        await bot.send_message(chat_id, text, **kw)
    except Exception as e:  # клієнт заблокував бота тощо
        logging.warning("Не вдалося надіслати %s: %s", chat_id, e)


async def check_events(bot: Bot, now: datetime):
    """Нагадування за добу, за 2 години, прохання оцінити візит і нагадування про корекцію."""
    for b in db.due("reminded_day", now, now + timedelta(minutes=REMIND_DAY_BEFORE_MIN)):
        start_dt = datetime.fromisoformat(b["start"])
        when = "завтра" if start_dt.date() > now.date() else "сьогодні"
        await send_safe(
            bot, b["user_id"],
            f"📅 Нагадуємо: {when} о <b>{start_dt:%H:%M}</b> у вас "
            f"{SERVICES[b['service']][0].lower()} у {master_gen(b['master'])}.\n"
            f"Плани змінились? Скасуйте запис кнопкою нижче.",
            reply_markup=cancel_kb(b["id"]),
        )
        db.mark(b["id"], "reminded_day")

    for b in db.due("reminded", now, now + timedelta(minutes=REMIND_BEFORE_MIN)):
        start_dt = datetime.fromisoformat(b["start"])
        await send_safe(
            bot, b["user_id"],
            f"⏰ Вже скоро! Сьогодні о <b>{start_dt:%H:%M}</b> у вас "
            f"{SERVICES[b['service']][0].lower()} у {master_gen(b['master'])}.\n"
            f"📍 {ADDRESS}\n\nНе встигаєте? Скасуйте, щоб віконце забрав хтось інший 🙏",
            reply_markup=cancel_kb(b["id"]),
        )
        db.mark(b["id"], "reminded")

    for b in db.finished_without_review(now - timedelta(minutes=REVIEW_AFTER_MIN)):
        stars = [(f"{'⭐' * n}", f"rate:{b['id']}:{n}") for n in range(1, 6)]
        await send_safe(
            bot, b["user_id"],
            f"Як вам візит до {master_gen(b['master'])}? Оцініть, будь ласка 🙏",
            reply_markup=kb([stars[:3], stars[3:]]),
        )
        db.mark(b["id"], "review_asked")

    for b in db.due_repeat(now):
        repeat_days = SERVICES[b["service"]][3]
        if not repeat_days or datetime.fromisoformat(b["start"]) + timedelta(days=repeat_days) > now:
            continue
        await send_safe(
            bot, b["user_id"],
            f"Привіт! {CFG['emoji']} Минуло вже {repeat_days} днів після вашого візиту, саме час оновити "
            f"{SERVICES[b['service']][0].lower()}.\nЗаписати вас знову до {master_gen(b['master'])}?",
            reply_markup=kb([[(btn("book"), f"again:{b['id']}")]]),
        )
        db.mark(b["id"], "repeat_asked")


async def events_loop(bot: Bot):
    while True:
        try:
            await check_events(bot, now_local())
        except Exception:
            logging.exception("Помилка в нагадуваннях")
        await asyncio.sleep(60)


@router.callback_query(F.data.startswith("again:"))
async def book_again(cb: CallbackQuery, state: FSMContext):
    """Повторний запис в один клік: та сама послуга і майстер, одразу вибір дня."""
    booking_id = int(cb.data.split(":")[1])
    old = db.get_booking(booking_id, cb.from_user.id)
    if not old:
        await cb.answer("Запис не знайдено", show_alert=True)
        return
    await state.clear()
    await state.update_data(service=old["service"], master=old["master"])
    await show_days(cb, state)


@router.callback_query(F.data.startswith("rate:"))
async def rate(cb: CallbackQuery, state: FSMContext, bot: Bot):
    _, booking_id, n = cb.data.split(":")
    b = db.set_rating(int(booking_id), cb.from_user.id, int(n))
    if not b:
        await cb.answer()
        return
    stars = "⭐" * int(n)
    if int(n) >= 4 and not REVIEW_URL:
        await cb.message.edit_text(f"{stars}\nДякуємо! Раді, що вам сподобалось 💛")
    elif int(n) >= 4:
        await cb.message.edit_text(
            f"{stars}\nДякуємо! Будемо раді відгуку в Google, це дуже допомагає нам 💛",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="✍️ Залишити відгук", url=REVIEW_URL)]]
            ),
        )
    else:
        await state.set_state(Feedback.text)
        await state.update_data(booking_id=b["id"])
        await cb.message.edit_text(f"{stars}\nНам дуже шкода 😔 Напишіть, що було не так, власник обов'язково прочитає.")
    await cb.answer()
    await notify_admin(bot, f"{stars} Оцінка від {b['user_name']} ({master_name(b['master'])})")


@router.message(Feedback.text)
async def feedback_text(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await message.answer("Дякуємо, передали власнику 🙏", reply_markup=main_kb())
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
        f"{datetime.fromisoformat(b['start']):%H:%M} · {master_name(b['master'])} · "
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
    today = today_local()
    if action in ("today", "tomorrow"):
        d = today if action == "today" else today + timedelta(days=1)
        await cb.message.answer(bookings_text(d))
    elif action == "close":
        days = [(day_label(today + timedelta(days=i)), f"adm:closeday:{(today + timedelta(days=i)).isoformat()}")
                for i in range(CFG["days_ahead"])]
        await cb.message.answer("Який день закрити?", reply_markup=kb([days[i:i + 3] for i in range(0, len(days), 3)]))
    elif action == "closeday":
        d = parts[2]
        rows = [[("Весь салон", f"adm:closeit:{d}:*")]] + [
            [(f"Тільки {m['name']}", f"adm:closeit:{d}:{k}")] for k, m in MASTERS.items()
        ]
        await cb.message.edit_text(f"Закрити {date.fromisoformat(d):%d.%m} для кого?", reply_markup=kb(rows))
    elif action == "closeit":
        d, who = date.fromisoformat(parts[2]), parts[3]
        db.close_day(d, who)
        busy = [b for b in db.day_bookings(d) if who == "*" or b["master"] == who]
        msg = f"🚫 {day_label(d)} закрито ({'весь салон' if who == '*' else master_name(who)}). Нові записи на цей день неможливі."
        if busy:
            msg += f"\n\n⚠️ Вже є записи ({len(busy)}), зв'яжіться з клієнтами:\n" + "\n".join(
                f"{datetime.fromisoformat(b['start']):%H:%M} {b['user_name']} {b['phone']}" for b in busy
            )
        await cb.message.edit_text(msg)
    elif action == "open":
        closed = db.closed_days(today)
        if not closed:
            await cb.message.answer("Закритих днів немає.")
        else:
            rows = [[(f"{day_label(date.fromisoformat(c['day']))} · "
                      f"{'всі' if c['master'] == '*' else master_name(c['master'])}",
                      f"adm:openit:{c['day']}:{c['master']}")] for c in closed]
            await cb.message.answer("Який день відкрити?", reply_markup=kb(rows))
    elif action == "openit":
        db.open_day(date.fromisoformat(parts[2]), parts[3])
        await cb.message.edit_text(f"✅ {day_label(date.fromisoformat(parts[2]))} знову відкрито для запису.")
    await cb.answer()


async def main():
    from aiogram.client.default import DefaultBotProperties

    salon = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SALON")
    if not salon:
        raise SystemExit("Вкажи салон: python bot.py nail-room   (папка з salons/)")
    try:
        setup(salon)
    except config.ConfigError as e:
        raise SystemExit(f"❌ Помилка в налаштуваннях салону «{salon}»:\n{e}")
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Немає BOT_TOKEN. Дивись README.md, як його отримати.")
    logging.basicConfig(level=logging.INFO)
    db.init()
    logging.info("Салон: %s (%s), база: %s", STUDIO_NAME, salon, db.DB_PATH)
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    dp.include_router(router)
    asyncio.create_task(events_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
