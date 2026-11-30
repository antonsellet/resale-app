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

REMIND_BEFORE_MIN = 120  # нагадування клієнту за 2 години

WORK_START = 10  # з 10:00
WORK_END = 20    # до 20:00
SLOT_MINUTES = 30
DAYS_AHEAD = 7
WEEKDAY_UA = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]

# -----------------------------------------------------------------

router = Router()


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
    if start_dt - datetime.now() <= timedelta(minutes=REMIND_BEFORE_MIN):
        db.mark_reminded(booking_id)  # запис "на зараз", нагадувати нема сенсу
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
    if str(message.from_user.id) != os.getenv("ADMIN_ID"):
        return
    items = db.day_bookings(date.today())
    if not items:
        await message.answer("Сьогодні записів немає.")
        return
    lines = [
        f"{datetime.fromisoformat(b['start']):%H:%M} · {BARBERS[b['barber']]} · "
        f"{SERVICES[b['service']][0]} · {b['user_name']} {b['phone']}"
        for b in items
    ]
    await message.answer("<b>Записи на сьогодні:</b>\n\n" + "\n".join(lines))


@router.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Твій Telegram ID: <code>{message.from_user.id}</code>")


# ---------- Нагадування ----------

async def reminder_loop(bot: Bot):
    """Раз на хвилину шукає записи, до яких лишилось <= 2 год, і нагадує клієнту."""
    while True:
        try:
            now = datetime.now()
            for b in db.due_reminders(now, now + timedelta(minutes=REMIND_BEFORE_MIN)):
                start_dt = datetime.fromisoformat(b["start"])
                try:
                    await bot.send_message(
                        b["user_id"],
                        f"⏰ Нагадуємо: сьогодні о <b>{start_dt:%H:%M}</b> у тебе "
                        f"{SERVICES[b['service']][0].lower()} у майстра {BARBERS[b['barber']]}а.\n"
                        f"📍 {ADDRESS}\n\nНе встигаєш? Скасуй запис, щоб віконце забрав хтось інший 🙏",
                        reply_markup=kb([[("❌ Скасувати запис", f"del:{b['id']}")]]),
                    )
                except Exception as e:
                    logging.warning("Не вдалося нагадати #%s: %s", b["id"], e)
                db.mark_reminded(b["id"])
        except Exception:
            logging.exception("Помилка в нагадуваннях")
        await asyncio.sleep(60)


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
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
