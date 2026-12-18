"""Монеты: внутренняя валюта за одобренные идеи (этап 1 — только начисление).

Баланс не хранится, а считается из журнала coin_ledger. Награды и дневной лимит
идей лежат в app_settings, чтобы менять их без правки кода.
"""
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, session

from .db import get_db

coins_bp = Blueprint("coins", __name__, url_prefix="/api/coins")

# Что награждаем: тип предложения -> (таблица, ключ награды в настройках, причина в журнале)
REWARD_TYPES = {
    "dare": ("fanty_dares", "coin_reward_dare", "dare_approved"),
    "truth": ("fanty_truths", "coin_reward_truth", "truth_approved"),
}
DEFAULTS = {"coin_reward_dare": 2, "coin_reward_truth": 1, "ideas_daily_limit": 5}
# «Сутки» считаем по московскому времени (UTC+3, без перехода на летнее)
DAY_OFFSET = timedelta(hours=3)


def get_setting(db, key):
    row = db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    if row:
        try:
            return max(0, int(row["value"]))
        except (TypeError, ValueError):
            pass
    return DEFAULTS[key]


def get_settings(db):
    return {key: get_setting(db, key) for key in DEFAULTS}


def set_settings(db, values):
    for key, value in values.items():
        if key in DEFAULTS:
            db.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(max(0, min(1000, int(value))))),
            )


def reward_for(db, kind):
    return get_setting(db, REWARD_TYPES[kind][1])


def get_balance(db, user_id):
    row = db.execute("SELECT COALESCE(SUM(delta), 0) AS b FROM coin_ledger WHERE user_id = ?", (user_id,)).fetchone()
    return int(row["b"])


def moscow_day_start_utc(now=None):
    """Начало текущих московских суток в UTC, в формате SQLite ('YYYY-MM-DD HH:MM:SS')."""
    now = now or datetime.utcnow()
    local = now + DAY_OFFSET
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return (start_local - DAY_OFFSET).strftime("%Y-%m-%d %H:%M:%S")


def ideas_sent_today(db, user_id, kind):
    table = REWARD_TYPES[kind][0]
    row = db.execute(
        f"SELECT COUNT(*) AS c FROM {table} WHERE created_by_user_id = ? AND created_at >= ?",
        (user_id, moscow_day_start_utc()),
    ).fetchone()
    return int(row["c"])


def daily_limit_reached(db, user_id, kind):
    return ideas_sent_today(db, user_id, kind) >= get_setting(db, "ideas_daily_limit")


def _eligible_author(db, user_id):
    """Монеты получает игрок с аккаунтом, не тестовый."""
    if not user_id:
        return False
    user = db.execute("SELECT is_tester FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(user) and not user["is_tester"]


def award_for_approval(db, kind, item_ids):
    """Начисляет награду авторам только что одобренных предложений.

    Вызывается после перевода в 'active'. Повторный вызов безопасен: UNIQUE в журнале
    не пропустит второе начисление за то же предложение. Возвращает число начислений.
    Коммит делает вызывающий код.
    """
    if kind not in REWARD_TYPES or not item_ids:
        return 0
    table, _key, reason = REWARD_TYPES[kind]
    amount = reward_for(db, kind)
    if amount <= 0:
        return 0
    placeholders = ",".join("?" * len(item_ids))
    rows = db.execute(
        f"SELECT id, created_by_user_id FROM {table} WHERE status = 'active' AND id IN ({placeholders})",
        list(item_ids),
    ).fetchall()
    given = 0
    for r in rows:
        if not _eligible_author(db, r["created_by_user_id"]):
            continue
        cur = db.execute(
            "INSERT OR IGNORE INTO coin_ledger (user_id, delta, reason, source_type, source_id) VALUES (?, ?, ?, ?, ?)",
            (r["created_by_user_id"], amount, reason, kind, str(r["id"])),
        )
        given += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return given


def history(db, user_id, limit=100):
    rows = db.execute(
        """SELECT l.id, l.delta, l.reason, l.source_type, l.source_id, l.created_at, l.seen_at,
                  COALESCE(d.text, t.text) AS text
           FROM coin_ledger l
           LEFT JOIN fanty_dares d ON l.source_type = 'dare' AND d.id = CAST(l.source_id AS INTEGER)
           LEFT JOIN fanty_truths t ON l.source_type = 'truth' AND t.id = CAST(l.source_id AS INTEGER)
           WHERE l.user_id = ? ORDER BY l.id DESC LIMIT ?""",
        (user_id, limit),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "delta": r["delta"],
            "reason": r["reason"],
            "sourceType": r["source_type"],
            "sourceId": r["source_id"],
            "text": r["text"],
            "createdAt": r["created_at"],
            "seen": bool(r["seen_at"]),
        }
        for r in rows
    ]


def _current_user_id():
    return session.get("user_id")


@coins_bp.route("/balance")
def balance():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Нужно войти в аккаунт"}), 401
    db = get_db()
    unseen = db.execute(
        "SELECT COALESCE(SUM(delta), 0) AS s, COUNT(*) AS c FROM coin_ledger WHERE user_id = ? AND seen_at IS NULL",
        (user_id,),
    ).fetchone()
    return jsonify({"balance": get_balance(db, user_id), "unseenCoins": int(unseen["s"]), "unseenCount": int(unseen["c"])})


@coins_bp.route("/history")
def history_route():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Нужно войти в аккаунт"}), 401
    db = get_db()
    return jsonify({"balance": get_balance(db, user_id), "items": history(db, user_id)})


@coins_bp.route("/seen", methods=["POST"])
def mark_seen():
    """Игрок увидел плашку «+N монет»: больше её не показываем."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Нужно войти в аккаунт"}), 401
    db = get_db()
    db.execute("UPDATE coin_ledger SET seen_at = datetime('now') WHERE user_id = ? AND seen_at IS NULL", (user_id,))
    db.commit()
    return jsonify({"ok": True})
