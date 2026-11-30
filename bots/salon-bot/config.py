"""Читає salons/<назва>/salon.yaml і перевіряє, що все заповнено правильно.

Якщо в конфігу помилка, бот не стартує і пише зрозуміло, що саме не так.
"""

import os
import re
from zoneinfo import ZoneInfo

import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SALONS_DIR = os.path.join(BASE_DIR, "salons")

DAY_NAMES = {
    "пн": 0, "вт": 1, "ср": 2, "чт": 3, "пт": 4, "сб": 5, "нд": 6, "вс": 6,
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

DEFAULT_TEXTS = {
    "masters_button": "👩‍🎨 Майстри",
    "any_master": "Будь-хто вільний",
    "works_button": "✨ Наші роботи",
}


class ConfigError(Exception):
    pass


ID_RE = re.compile(r"^[a-z0-9_-]{1,20}$")


def _id(value, where) -> str:
    v = str(value).strip()
    if not ID_RE.match(v):
        raise ConfigError(f"{where}: id «{v}» має бути маленькими латинськими літерами/цифрами, без пробілів, до 20 символів")
    return v


def _time(value, field) -> int:
    """'9:30' -> 570 (хвилин від півночі)."""
    try:
        h, m = str(value).strip().split(":")
        minutes = int(h) * 60 + int(m)
        assert 0 <= minutes <= 24 * 60
        return minutes
    except Exception:
        raise ConfigError(f"hours.{field}: напиши час як \"9:00\", а не {value!r}")


def _need(d: dict, key: str, where: str):
    if d.get(key) in (None, ""):
        raise ConfigError(f"{where}: не заповнено поле «{key}»")
    return d[key]


def load(salon: str) -> dict:
    folder = os.path.join(SALONS_DIR, salon)
    path = os.path.join(folder, "salon.yaml")
    if not os.path.exists(path):
        have = ", ".join(sorted(os.listdir(SALONS_DIR))) if os.path.isdir(SALONS_DIR) else "нічого"
        raise ConfigError(f"Немає файлу {path}. Є салони: {have}")
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Помилка у файлі salon.yaml (перевір лапки й відступи):\n{e}")

    for key in ("name", "address", "phone"):
        _need(raw, key, "salon.yaml")

    hours = raw.get("hours") or {}
    open_min = _time(hours.get("open", "9:00"), "open")
    close_min = _time(hours.get("close", "20:00"), "close")
    if close_min <= open_min:
        raise ConfigError("hours: час закриття має бути пізніше за відкриття")
    days_off = []
    for d in hours.get("days_off") or []:
        key = str(d).strip().lower()
        if key not in DAY_NAMES:
            raise ConfigError(f"hours.days_off: не знаю день {d!r}. Пиши пн, вт, ср, чт, пт, сб, нд")
        days_off.append(DAY_NAMES[key])

    services = {}
    for i, s in enumerate(raw.get("services") or [], 1):
        where = f"services, послуга №{i}"
        sid = _id(_need(s, "id", where), where)
        if sid in services:
            raise ConfigError(f"{where}: id «{sid}» вже є, зроби інший")
        try:
            price, minutes = int(_need(s, "price", where)), int(_need(s, "minutes", where))
        except ValueError:
            raise ConfigError(f"{where}: price і minutes мають бути числами")
        repeat = s.get("repeat")
        services[sid] = (str(_need(s, "name", where)), price, minutes, int(repeat) if repeat else None)
    if not services:
        raise ConfigError("services: додай хоча б одну послугу")

    masters = {}
    for i, m in enumerate(raw.get("masters") or [], 1):
        where = f"masters, майстер №{i}"
        mid = _id(_need(m, "id", where), where)
        if mid in masters or mid in ("any", "*"):
            raise ConfigError(f"{where}: id «{mid}» не підходить, зроби інший")
        srv = m.get("services", "all")
        srv = list(services) if srv == "all" else [str(x) for x in (srv or [])]
        unknown = [x for x in srv if x not in services]
        if unknown:
            raise ConfigError(f"{where}: таких послуг немає в services: {', '.join(unknown)}")
        name = str(_need(m, "name", where))
        masters[mid] = {
            "name": name,
            "gen": str(m.get("name_gen") or name),
            "info": str(m.get("about") or ""),
            "services": srv,
        }
    if not masters:
        raise ConfigError("masters: додай хоча б одного майстра")
    nobody = [services[k][0] for k in services if not any(k in m["services"] for m in masters.values())]
    if nobody:
        raise ConfigError(f"Цю послугу ніхто з майстрів не робить: {', '.join(nobody)}")

    try:
        tz = ZoneInfo(raw.get("timezone") or "Europe/Kyiv")
    except Exception:
        raise ConfigError(f"timezone: не знаю часовий пояс {raw.get('timezone')!r}")

    return {
        "salon": salon,
        "folder": folder,
        "name": str(raw["name"]),
        "emoji": str(raw.get("emoji") or "✨"),
        "welcome": str(raw.get("welcome") or "Тут можна записатися за хвилину, без дзвінків і переписок."),
        "address": str(raw["address"]),
        "phone": str(raw["phone"]),
        "instagram": raw.get("instagram") or None,
        "review_url": raw.get("review_url") or None,
        "tz": tz,
        "open": open_min,
        "close": close_min,
        "days_off": days_off,
        "slot": int(hours.get("slot_minutes") or 30),
        "days_ahead": int(hours.get("days_ahead") or 14),
        "services": services,
        "masters": masters,
        "texts": {**DEFAULT_TEXTS, **(raw.get("texts") or {})},
    }
