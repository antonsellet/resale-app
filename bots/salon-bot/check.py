"""Перевіряє salon.yaml без запуску бота:  python check.py beauty-kava"""

import os
import sys

import config

name = sys.argv[1] if len(sys.argv) > 1 else ""
try:
    cfg = config.load(name)
except config.ConfigError as e:
    raise SystemExit(f"❌ {e}")
photos = os.path.join(cfg["folder"], "photos")
print(f"✅ {cfg['name']}: {len(cfg['services'])} послуг, {len(cfg['masters'])} майстрів")
for mid, m in cfg["masters"].items():
    has = any(os.path.exists(os.path.join(photos, f"{mid}.{e}")) for e in ("jpg", "jpeg", "png"))
    print(f"   {m['name']}: {len(m['services'])} послуг, фото: {'є' if has else 'немає (буде без фото)'}")
