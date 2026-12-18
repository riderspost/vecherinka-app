"""Web Push: подписки устройств и отправка уведомлений.

Работает только в установленных PWA (на iPhone так требует система) и если человек разрешил
уведомления. Ключи VAPID берутся из окружения (VAPID_PRIVATE_KEY — PEM, \\n допустимы),
иначе один раз создаются и лежат в файле .vapid_key.pem рядом с .flask_secret.
Без ключей и без библиотеки pywebpush отправка тихо отключена: игра от этого не страдает.

notify_user(user_id, title, body, url) — общая функция для всех, кому нужен пуш
(запросы в друзья, приглашения в игру). Отправка идёт в фоне, запрос не ждёт push-сервис.
"""
import base64
import json
import logging
import os
import sqlite3
import threading

from flask import Blueprint, jsonify, request

from .auth import get_current_user
from .db import BASE_DIR, DATABASE_PATH, get_db

log = logging.getLogger(__name__)
push_bp = Blueprint("push", __name__, url_prefix="/api/push")

KEY_FILE = os.environ.get("VAPID_KEY_FILE") or os.path.join(BASE_DIR, ".vapid_key.pem")
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "https://plynger.app")
MAX_SUBS_PER_USER = 10
MAX_ENDPOINT_LEN = 1000

_vapid = None
_vapid_lock = threading.Lock()


def _load_vapid():
    """Возвращает (Vapid, публичный ключ для браузера) или (None, None), если нельзя."""
    global _vapid
    with _vapid_lock:
        if _vapid is not None:
            return _vapid
        try:
            from cryptography.hazmat.primitives import serialization
            from py_vapid import Vapid

            pem = (os.environ.get("VAPID_PRIVATE_KEY") or "").replace("\\n", "\n").strip()
            if pem:
                vapid = Vapid.from_pem(pem.encode())
            elif os.path.exists(KEY_FILE):
                vapid = Vapid.from_file(KEY_FILE)
            else:
                vapid = Vapid()
                vapid.generate_keys()
                vapid.save_key(KEY_FILE)
            raw = vapid.public_key.public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
            public = base64.urlsafe_b64encode(raw).decode().rstrip("=")
            _vapid = (vapid, public)
        except Exception:  # нет библиотеки или ключ испорчен: пуши просто выключены
            log.exception("web push disabled")
            _vapid = (None, None)
        return _vapid


def public_key():
    return _load_vapid()[1]


def webpush_send(subscription, payload):
    """Одна отправка. Вынесена отдельно, чтобы в тестах подменять. Бросает исключение при ошибке."""
    from pywebpush import webpush

    vapid, _ = _load_vapid()
    webpush(
        subscription_info=subscription,
        data=payload,
        vapid_private_key=vapid,
        vapid_claims={"sub": VAPID_SUBJECT},
        ttl=3600,
        timeout=8,
    )


def _deliver(subs, payload):
    dead = []
    for sub in subs:
        info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
        try:
            webpush_send(info, payload)
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):  # подписка отозвана: убираем
                dead.append(sub["endpoint"])
            else:
                log.warning("push failed (%s): %s", status, exc)
    if dead:
        conn = sqlite3.connect(DATABASE_PATH, timeout=10)
        try:
            conn.executemany("DELETE FROM push_subscriptions WHERE endpoint = ?", [(e,) for e in dead])
            conn.commit()
        finally:
            conn.close()


# Тесты ставят True, чтобы отправка шла сразу и без потоков.
SYNC = False


def notify_user(user_id, title, body, url="/", tag=None):
    """Отправить пуш на все устройства человека. Безопасно вызывать всегда: без ключей и без подписок ничего не делает."""
    if not user_id or _load_vapid()[0] is None:
        return 0
    db = get_db()
    subs = [
        dict(r)
        for r in db.execute(
            "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ? LIMIT ?", (user_id, MAX_SUBS_PER_USER)
        ).fetchall()
    ]
    if not subs:
        return 0
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag}, ensure_ascii=False)
    if SYNC:
        _deliver(subs, payload)
    else:
        threading.Thread(target=_deliver, args=(subs, payload), daemon=True).start()
    return len(subs)


@push_bp.route("/key", methods=["GET"])
def get_key():
    key = public_key()
    if not key:
        return jsonify({"enabled": False})
    return jsonify({"enabled": True, "key": key})


@push_bp.route("/subscribe", methods=["POST"])
def subscribe():
    db = get_db()
    user = get_current_user(db)
    if not user:
        return jsonify({"error": "Требуется вход"}), 401
    data = request.get_json(silent=True) or {}
    keys = data.get("keys") or {}
    endpoint = data.get("endpoint")
    p256dh, auth = keys.get("p256dh"), keys.get("auth")
    if not all(isinstance(v, str) and v for v in (endpoint, p256dh, auth)) or len(endpoint) > MAX_ENDPOINT_LEN:
        return jsonify({"error": "Некорректная подписка"}), 400
    if not endpoint.startswith("https://"):
        return jsonify({"error": "Некорректная подписка"}), 400
    # устройство одно: подписка переходит к тому, кто вошёл сейчас
    db.execute(
        "INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(endpoint) DO UPDATE SET user_id = excluded.user_id, p256dh = excluded.p256dh, auth = excluded.auth",
        (user["id"], endpoint, p256dh, auth),
    )
    # старые подписки сверх лимита уходят
    db.execute(
        "DELETE FROM push_subscriptions WHERE user_id = ? AND id NOT IN "
        "(SELECT id FROM push_subscriptions WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
        (user["id"], user["id"], MAX_SUBS_PER_USER),
    )
    db.commit()
    return jsonify({"ok": True})


@push_bp.route("/unsubscribe", methods=["POST"])
def unsubscribe():
    db = get_db()
    user = get_current_user(db)
    if not user:
        return jsonify({"error": "Требуется вход"}), 401
    endpoint = (request.get_json(silent=True) or {}).get("endpoint")
    if isinstance(endpoint, str):
        db.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (endpoint, user["id"]))
        db.commit()
    return jsonify({"ok": True})


@push_bp.route("/status", methods=["GET"])
def status():
    """Подписано ли это устройство (endpoint) на пуши для текущего человека: нужно переключателю в «Настройках»."""
    db = get_db()
    user = get_current_user(db)
    if not user:
        return jsonify({"subscribed": False})
    endpoint = request.args.get("endpoint", "")
    row = db.execute(
        "SELECT 1 FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (endpoint, user["id"])
    ).fetchone()
    return jsonify({"subscribed": bool(row)})
