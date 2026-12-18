"""Друзья: запросы, дружба (взаимная), «в сети», личная ссылка-приглашение в приложение.

Дружба хранится двумя строками на пару (A,B) и (B,A). Запрос живёт в friend_requests,
пока его не приняли, не отклонили и не отозвали (после этого строка удаляется).
«В сети» = человек что-то делал в приложении в последние ONLINE_WINDOW секунд
(users.last_seen_at, обновляется не чаще раза в TOUCH_EVERY секунд, без записи на каждый запрос).

Нагрузка: всё считается по индексам (PK friendships, idx_friend_requests_to), без опросов
всей таблицы; приложение крутится в одном процессе, поэтому ответы лёгкие.
"""
import secrets
import time

from flask import Blueprint, Response, jsonify, request, session

from . import push
from .auth import get_current_user
from .db import get_db

friends_bp = Blueprint("friends", __name__, url_prefix="/api/friends")

ONLINE_WINDOW = 150  # секунд: «в сети», если активность была недавно (2–3 минуты)
TOUCH_EVERY = 30  # как часто обновляем last_seen_at одного человека
MAX_FRIENDS = 500
MAX_OUTGOING = 50  # запросов «в ожидании» от одного человека
NEW_ACCOUNT_AGE = 2 * 24 * 3600  # приглашение по ссылке работает только для нового аккаунта
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
LINK_MODE_KEY = "friend_link_mode"
LINK_MODES = ("request", "auto")


def _err(message, status=400):
    return jsonify({"error": message}), status


# ---------- настройки ----------


def get_link_mode(db):
    """Что происходит при регистрации по ссылке: 'request' — запрос, который надо принять; 'auto' — сразу друзья."""
    row = db.execute("SELECT value FROM app_settings WHERE key = ?", (LINK_MODE_KEY,)).fetchone()
    return row["value"] if row and row["value"] in LINK_MODES else "request"


def set_link_mode(db, mode):
    if mode not in LINK_MODES:
        raise ValueError("bad mode")
    db.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (LINK_MODE_KEY, mode),
    )


# ---------- «в сети» ----------


def touch_user(db, user_id, now=None):
    """Отметить, что человек сейчас в приложении. Пишет в БД только если прошло больше TOUCH_EVERY."""
    now = now or time.time()
    cur = db.execute(
        "UPDATE users SET last_seen_at = ? WHERE id = ? AND (last_seen_at IS NULL OR last_seen_at < ?)",
        (now, user_id, now - TOUCH_EVERY),
    )
    if cur.rowcount:
        db.commit()


@friends_bp.before_app_request
def _touch_current_user():
    # Любое обращение к API вошедшего человека = он сейчас в сети. Чтобы не лезть в БД на каждый
    # опрос игры, время последней отметки помним в его cookie-сессии.
    if not request.path.startswith("/api/"):
        return
    user_id = session.get("user_id")
    if not user_id:
        return
    now = time.time()
    if now - session.get("seen", 0) < TOUCH_EVERY:
        return
    session["seen"] = now
    touch_user(get_db(), user_id, now)


def is_online(db, user_id, now=None):
    now = now or time.time()
    row = db.execute("SELECT last_seen_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row and row["last_seen_at"] and row["last_seen_at"] >= now - ONLINE_WINDOW)


def online_ids(db, ids, now=None):
    """Кто из переданных user_id сейчас в сети."""
    ids = [i for i in set(ids) if i]
    if not ids:
        return set()
    now = now or time.time()
    out = set()
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        marks = ",".join("?" * len(chunk))
        rows = db.execute(
            f"SELECT id FROM users WHERE id IN ({marks}) AND last_seen_at >= ?", (*chunk, now - ONLINE_WINDOW)
        ).fetchall()
        out.update(r["id"] for r in rows)
    return out


# ---------- дружба ----------


def friend_ids(db, user_id):
    rows = db.execute("SELECT friend_id FROM friendships WHERE user_id = ?", (user_id,)).fetchall()
    return {r["friend_id"] for r in rows}


def are_friends(db, a, b):
    return bool(db.execute("SELECT 1 FROM friendships WHERE user_id = ? AND friend_id = ?", (a, b)).fetchone())


def blocked_between(db, a, b):
    """Есть ли блок между людьми в любую сторону."""
    return bool(
        db.execute(
            "SELECT 1 FROM user_blocks WHERE (user_id = ? AND blocked_id = ?) OR (user_id = ? AND blocked_id = ?) LIMIT 1",
            (a, b, b, a),
        ).fetchone()
    )


def relation(db, user_id, other_id):
    """'self' | 'friend' | 'incoming' (он просит меня) | 'outgoing' (я его прошу) | 'none'."""
    if user_id == other_id:
        return "self"
    if are_friends(db, user_id, other_id):
        return "friend"
    row = db.execute(
        "SELECT from_user_id FROM friend_requests WHERE status = 'pending' AND "
        "((from_user_id = ? AND to_user_id = ?) OR (from_user_id = ? AND to_user_id = ?))",
        (user_id, other_id, other_id, user_id),
    ).fetchone()
    if row:
        return "outgoing" if row["from_user_id"] == user_id else "incoming"
    return "none"


def _make_friends(db, a, b):
    db.execute("INSERT OR IGNORE INTO friendships (user_id, friend_id) VALUES (?, ?)", (a, b))
    db.execute("INSERT OR IGNORE INTO friendships (user_id, friend_id) VALUES (?, ?)", (b, a))
    db.execute(
        "DELETE FROM friend_requests WHERE (from_user_id = ? AND to_user_id = ?) OR (from_user_id = ? AND to_user_id = ?)",
        (a, b, b, a),
    )


def _display_name(db, user_id):
    row = db.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
    return (row["name"] if row and row["name"] else "Игрок")


def send_request(db, from_id, to_id, source="manual", notify=True):
    """Запрос в друзья. Возвращает 'sent' | 'friends' (уже друзья) | 'accepted' (он уже просил нас,
    стали друзьями) | 'exists' (уже отправлен) | 'limit' | 'no_user' | 'self'."""
    if from_id == to_id:
        return "self"
    target = db.execute("SELECT id, email_verified FROM users WHERE id = ?", (to_id,)).fetchone()
    if not target or not target["email_verified"]:
        return "no_user"
    if blocked_between(db, from_id, to_id):
        return "no_user"  # снаружи неотличимо от «человека нет»: блок тихий
    state = relation(db, from_id, to_id)
    if state == "friend":
        return "friends"
    if state == "outgoing":
        return "exists"
    if state == "incoming":  # он уже просил нас: встречный запрос = согласие
        _make_friends(db, from_id, to_id)
        db.commit()
        if notify:
            push.notify_user(to_id, f"{_display_name(db, from_id)} принял(а) запрос", "Теперь вы друзья, можно звать в игру", "/friends")
        return "accepted"
    if db.execute(
        "SELECT COUNT(*) AS n FROM friend_requests WHERE from_user_id = ? AND status = 'pending'", (from_id,)
    ).fetchone()["n"] >= MAX_OUTGOING:
        return "limit"
    if len(friend_ids(db, from_id)) >= MAX_FRIENDS:
        return "limit"
    db.execute(
        "INSERT INTO friend_requests (from_user_id, to_user_id, source) VALUES (?, ?, ?)", (from_id, to_id, source)
    )
    db.commit()
    if notify:
        if source == "invite":
            body = "Пригласил(а) вас по ссылке"
        else:
            body = "Нажмите, чтобы принять"
        push.notify_user(to_id, f"{_display_name(db, from_id)} хочет добавить вас в друзья", body, "/friends?tab=requests", tag="friend-request")
    return "sent"


def accept_request(db, request_id, user_id):
    """Принять входящий запрос. Возвращает friend_id или None, если такого запроса у человека нет."""
    row = db.execute(
        "SELECT from_user_id FROM friend_requests WHERE id = ? AND to_user_id = ? AND status = 'pending'",
        (request_id, user_id),
    ).fetchone()
    if not row:
        return None
    _make_friends(db, user_id, row["from_user_id"])
    db.commit()
    push.notify_user(
        row["from_user_id"],
        f"{_display_name(db, user_id)} принял(а) запрос",
        "Теперь вы друзья, можно звать в игру",
        "/friends",
        tag="friend-accepted",
    )
    return row["from_user_id"]


def decline_or_withdraw(db, request_id, user_id):
    """Отклонить входящий или отозвать свой исходящий. True, если что-то удалили."""
    cur = db.execute(
        "DELETE FROM friend_requests WHERE id = ? AND (to_user_id = ? OR from_user_id = ?)",
        (request_id, user_id, user_id),
    )
    db.commit()
    return cur.rowcount > 0


def remove_friend(db, user_id, friend_id):
    cur = db.execute(
        "DELETE FROM friendships WHERE (user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?)",
        (user_id, friend_id, friend_id, user_id),
    )
    db.commit()
    return cur.rowcount > 0


# ---------- личная ссылка ----------


def ensure_friend_code(db, user_id):
    row = db.execute("SELECT friend_code FROM users WHERE id = ?", (user_id,)).fetchone()
    if row and row["friend_code"]:
        return row["friend_code"]
    for _ in range(10):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        cur = db.execute(
            "UPDATE users SET friend_code = ? WHERE id = ? AND friend_code IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM users WHERE friend_code = ?)",
            (code, user_id, code),
        )
        db.commit()
        if cur.rowcount:
            return code
        again = db.execute("SELECT friend_code FROM users WHERE id = ?", (user_id,)).fetchone()
        if again and again["friend_code"]:
            return again["friend_code"]
    raise RuntimeError("cannot make friend code")


def invite_url(code):
    return f"{request.url_root}i/{code}"


def user_by_code(db, code):
    code = (code or "").strip().lower()
    if not code:
        return None
    return db.execute(
        "SELECT id, name, avatar_type, avatar_value FROM users WHERE friend_code = ? AND email_verified = 1", (code,)
    ).fetchone()


def _person(row, prefix=""):
    return {
        "id": row[prefix + "id"],
        "name": row[prefix + "name"] or "Игрок",
        "avatarType": row[prefix + "avatar_type"] or "emoji",
        "avatarValue": row[prefix + "avatar_value"] or "🙂",
    }


# ---------- ручки ----------


def _need_user():
    user = get_current_user(get_db())
    if not user:
        return None, _err("Требуется вход", 401)
    return user, None


@friends_bp.route("", methods=["GET"])
def list_friends():
    user, bad = _need_user()
    if bad:
        return bad
    db = get_db()
    now = time.time()
    friends = []
    # кого я заблокировал: такой друг остаётся в списке с пометкой (блок тихий, он у другого не виден)
    my_blocks = {
        r["blocked_id"]: r["id"]
        for r in db.execute("SELECT id, blocked_id FROM user_blocks WHERE user_id = ?", (user["id"],)).fetchall()
    }
    for r in db.execute(
        "SELECT u.id, u.name, u.avatar_type, u.avatar_value, u.last_seen_at FROM friendships f "
        "JOIN users u ON u.id = f.friend_id WHERE f.user_id = ? ORDER BY u.name COLLATE NOCASE LIMIT ?",
        (user["id"], MAX_FRIENDS),
    ).fetchall():
        item = _person(r)
        item["blocked"] = r["id"] in my_blocks
        if item["blocked"]:
            item["blockId"] = my_blocks[r["id"]]
        item["online"] = bool(r["last_seen_at"] and r["last_seen_at"] >= now - ONLINE_WINDOW)
        item["lastSeenAt"] = r["last_seen_at"]
        friends.append(item)
    incoming = []
    for r in db.execute(
        "SELECT q.id AS rid, q.source, q.created_at, u.id, u.name, u.avatar_type, u.avatar_value FROM friend_requests q "
        "JOIN users u ON u.id = q.from_user_id WHERE q.to_user_id = ? AND q.status = 'pending' ORDER BY q.id DESC LIMIT 100",
        (user["id"],),
    ).fetchall():
        item = _person(r)
        item.update(requestId=r["rid"], source=r["source"], createdAt=r["created_at"])
        incoming.append(item)
    outgoing = []
    for r in db.execute(
        "SELECT q.id AS rid, q.source, q.created_at, u.id, u.name, u.avatar_type, u.avatar_value FROM friend_requests q "
        "JOIN users u ON u.id = q.to_user_id WHERE q.from_user_id = ? AND q.status = 'pending' ORDER BY q.id DESC LIMIT 100",
        (user["id"],),
    ).fetchall():
        item = _person(r)
        item.update(requestId=r["rid"], source=r["source"], createdAt=r["created_at"])
        outgoing.append(item)
    touch_user(db, user["id"], now)
    return jsonify({"friends": friends, "incoming": incoming, "outgoing": outgoing, "now": now, "onlineWindow": ONLINE_WINDOW})


@friends_bp.route("/summary", methods=["GET"])
def summary():
    """Лёгкий опрос для значка на вкладке и плашки на главной: сколько запросов ждут и кто первый."""
    db = get_db()
    user = get_current_user(db)
    if not user:
        return jsonify({"authenticated": False, "incoming": 0})
    count = db.execute(
        "SELECT COUNT(*) AS n FROM friend_requests WHERE to_user_id = ? AND status = 'pending'", (user["id"],)
    ).fetchone()["n"]
    first = None
    if count:
        r = db.execute(
            "SELECT q.id AS rid, u.id, u.name, u.avatar_type, u.avatar_value FROM friend_requests q "
            "JOIN users u ON u.id = q.from_user_id WHERE q.to_user_id = ? AND q.status = 'pending' ORDER BY q.id DESC LIMIT 1",
            (user["id"],),
        ).fetchone()
        first = _person(r)
        first["requestId"] = r["rid"]
    return jsonify({"authenticated": True, "incoming": count, "first": first})


@friends_bp.route("/invite", methods=["GET"])
def my_invite():
    user, bad = _need_user()
    if bad:
        return bad
    code = ensure_friend_code(get_db(), user["id"])
    return jsonify({"code": code, "url": invite_url(code)})


@friends_bp.route("/invite-qr.svg", methods=["GET"])
def my_invite_qr():
    import io

    import segno

    user, bad = _need_user()
    if bad:
        return bad
    code = ensure_friend_code(get_db(), user["id"])
    out = io.BytesIO()
    segno.make(invite_url(code), error="m").save(out, kind="svg", scale=8, border=2, xmldecl=False, svgns=True)
    resp = Response(out.getvalue(), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@friends_bp.route("/invite/<code>", methods=["GET"])
def invite_info(code):
    """Кто приглашает (для страницы по ссылке); без входа видно только имя и аватар."""
    db = get_db()
    inviter = user_by_code(db, code)
    if not inviter:
        return _err("Ссылка недействительна", 404)
    user = get_current_user(db)
    info = {"inviter": _person(inviter), "authenticated": bool(user)}
    info["relation"] = relation(db, user["id"], inviter["id"]) if user else None
    return jsonify(info)


@friends_bp.route("/requests", methods=["POST"])
def create_request():
    user, bad = _need_user()
    if bad:
        return bad
    db = get_db()
    data = request.get_json(silent=True) or {}
    target_id = data.get("userId")
    source = "manual"
    if data.get("inviteCode"):
        target = user_by_code(db, data["inviteCode"])
        target_id = target["id"] if target else None
        source = "invite"
    if not isinstance(target_id, str) or not target_id:
        return _err("Не нашли такого человека", 404)
    status = send_request(db, user["id"], target_id, source)
    if status == "no_user":
        return _err("Не нашли такого человека", 404)
    if status == "self":
        return _err("Это вы")
    if status == "limit":
        return _err("Слишком много запросов или друзей", 429)
    return jsonify({"ok": True, "status": status})


@friends_bp.route("/requests/<int:request_id>/accept", methods=["POST"])
def accept(request_id):
    user, bad = _need_user()
    if bad:
        return bad
    friend_id = accept_request(get_db(), request_id, user["id"])
    if friend_id is None:
        return _err("Запрос уже не нужен", 404)
    return jsonify({"ok": True, "friendId": friend_id})


@friends_bp.route("/requests/<int:request_id>", methods=["DELETE"])
def drop_request(request_id):
    """Отклонить входящий запрос или отозвать свой."""
    user, bad = _need_user()
    if bad:
        return bad
    decline_or_withdraw(get_db(), request_id, user["id"])
    return jsonify({"ok": True})


@friends_bp.route("/<friend_id>", methods=["DELETE"])
def delete_friend(friend_id):
    user, bad = _need_user()
    if bad:
        return bad
    remove_friend(get_db(), user["id"], friend_id)
    return jsonify({"ok": True})


@friends_bp.route("/invite-claim", methods=["POST"])
def invite_claim():
    """Новый аккаунт зарегистрировался по чужой ссылке: приглашающий становится отправителем запроса
    (или сразу другом, если так включено в админке). Работает один раз и только для свежего аккаунта."""
    user, bad = _need_user()
    if bad:
        return bad
    db = get_db()
    data = request.get_json(silent=True) or {}
    inviter = user_by_code(db, data.get("code"))
    if not inviter or inviter["id"] == user["id"]:
        return jsonify({"ok": True, "status": "ignored"})
    if user["invited_by"]:
        return jsonify({"ok": True, "status": "ignored"})
    age = db.execute(
        "SELECT CAST(strftime('%s','now') AS INTEGER) - CAST(strftime('%s', created_at) AS INTEGER) AS age FROM users WHERE id = ?",
        (user["id"],),
    ).fetchone()["age"]
    if age is None or age > NEW_ACCOUNT_AGE:
        return jsonify({"ok": True, "status": "ignored"})
    db.execute("UPDATE users SET invited_by = ? WHERE id = ?", (inviter["id"], user["id"]))
    db.commit()
    if get_link_mode(db) == "auto":
        _make_friends(db, user["id"], inviter["id"])
        db.commit()
        push.notify_user(
            inviter["id"], f"{user['name'] or 'Новый игрок'} пришёл(а) по вашей ссылке", "Теперь вы друзья", "/friends", tag="friend-accepted"
        )
        return jsonify({"ok": True, "status": "friends", "inviter": _person(inviter)})
    status = send_request(db, inviter["id"], user["id"], "invite")
    return jsonify({"ok": True, "status": status, "inviter": _person(inviter)})
