#!/usr/bin/env python3
"""DEV-ONLY: тестовые пользователи и друзья админа в ЛОКАЛЬНОЙ базе.

Запуск:  python3 scripts/dev_seed_test_users.py --yes [--admin admin]
Повторный запуск пересоздаёт тестовых (логины test1..test8), реальных не трогает.
Защита: не работает при признаках production/staging (RENDER, FLASK_ENV=production,
APP_ENV/ENVIRONMENT = production|staging, нестандартный DATABASE_PATH).
Перед записью делает копию базы рядом (*.bak-seed).
"""
import os, sys, shutil, sqlite3, uuid, time
import hashlib, secrets

def generate_password_hash(pw, method=None):
    # формат werkzeug (pbkdf2:sha256:итерации$соль$хеш), без зависимости от werkzeug
    salt = secrets.token_urlsafe(12)[:16]
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 1000000)
    return f"pbkdf2:sha256:1000000${salt}${dk.hex()}"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "vecherinka.db")
PASSWORD = "test1234"

def guard():
    bad = [k for k in ("RENDER", "RENDER_SERVICE_ID", "DYNO") if os.environ.get(k)]
    for k in ("FLASK_ENV", "APP_ENV", "ENVIRONMENT", "ENV"):
        if os.environ.get(k, "").lower() in ("production", "prod", "staging", "stage"):
            bad.append(k)
    dp = os.environ.get("DATABASE_PATH")
    if dp and os.path.abspath(dp) != DB:
        bad.append("DATABASE_PATH=" + dp)
    if bad:
        sys.exit("ОТКАЗ: похоже на не-локальное окружение: " + ", ".join(bad))
    if "--yes" not in sys.argv:
        sys.exit("Добавь --yes, чтобы записать в " + DB)

USERS = [  # логин, имя, аватар, роль
    ("test1", "Маша", "💃|#ff5da2", "friend"),
    ("test2", "Дима", "🧔|#4f8cff", "friend"),
    ("test3", "Катя", "🦊|#ff9f43", "friend"),
    ("test4", "Игорь", "🎸|#22c55e", "incoming"),   # запрос к админу
    ("test5", "Лена", "🌸|#a855f7", "outgoing"),    # запрос от админа
    ("test6", "Саша", "🐼|#64748b", "none"),
    ("test7", "Оля", "🍀|#14b8a6", "none"),
    ("test8", "Макс", "🚀|#ef4444", "none"),
]

def main():
    guard()
    admin_login = sys.argv[sys.argv.index("--admin") + 1] if "--admin" in sys.argv else "admin"
    shutil.copy2(DB, DB + ".bak-seed")
    db = sqlite3.connect(DB)
    db.execute("PRAGMA foreign_keys=ON")
    adm = db.execute("SELECT id FROM users WHERE email=?", (admin_login,)).fetchone()
    if not adm:
        sys.exit("Нет аккаунта админа: " + admin_login)
    adm = adm[0]
    for login, *_ in USERS:
        row = db.execute("SELECT id FROM users WHERE email=?", (login,)).fetchone()
        if row:
            uid = row[0]
            for q in ("DELETE FROM friendships WHERE user_id=? OR friend_id=?",
                      "DELETE FROM friend_requests WHERE from_user_id=? OR to_user_id=?"):
                db.execute(q, (uid, uid))
            db.execute("DELETE FROM users WHERE id=?", (uid,))
    h = generate_password_hash(PASSWORD, method="pbkdf2:sha256")
    now = time.time()
    for i, (login, name, av, role) in enumerate(USERS):
        uid = str(uuid.uuid4())
        db.execute("INSERT INTO users (id,email,password_hash,email_verified,name,avatar_type,avatar_value,"
                   "friend_code,last_seen_at,terms_accepted_at) VALUES (?,?,?,1,?,'emoji',?,?,?,datetime('now'))",
                   (uid, login, h, name, av, "t" + uuid.uuid4().hex[:7],
                    now if i % 2 == 0 else None))  # половина «в сети»
        if role == "friend":
            for a, b in ((adm, uid), (uid, adm)):
                db.execute("INSERT INTO friendships (user_id,friend_id) VALUES (?,?)", (a, b))
        elif role == "incoming":
            db.execute("INSERT INTO friend_requests (from_user_id,to_user_id,source) VALUES (?,?,'manual')", (uid, adm))
        elif role == "outgoing":
            db.execute("INSERT INTO friend_requests (from_user_id,to_user_id,source) VALUES (?,?,'manual')", (adm, uid))
    db.commit()
    print("Готово. Пароль для всех:", PASSWORD)
    for login, name, _, role in USERS:
        print(f"  {login:6} {name:6} {role}")

main()
