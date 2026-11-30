"""Створює папку під нового клієнта з готовим salon.yaml.

    python new_salon.py beauty-kava            (копія налаштувань nail-room)
    python new_salon.py top-barber barber-lab  (копія налаштувань barber-lab)

Потім відкрий salons/<назва>/salon.yaml і заміни дані на дані клієнта.
"""

import os
import re
import shutil
import sys

import config

if len(sys.argv) < 2 or not re.match(r"^[a-z0-9_-]+$", sys.argv[1]):
    raise SystemExit("Вкажи назву латиницею без пробілів: python new_salon.py beauty-kava")
name, source = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "nail-room")
dst = os.path.join(config.SALONS_DIR, name)
if os.path.exists(dst):
    raise SystemExit(f"Папка {dst} вже є, обери іншу назву")
os.makedirs(os.path.join(dst, "photos", "works"))
shutil.copy(os.path.join(config.SALONS_DIR, source, "salon.yaml"), dst)
print(f"✅ Готово: {dst}\n1) Відредагуй {os.path.join(dst, 'salon.yaml')}\n"
      f"2) Фото майстрів клади в photos/<id>.jpg, фото робіт у photos/works/\n"
      f"3) Перевір: python check.py {name}")
