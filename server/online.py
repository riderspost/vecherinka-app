"""Онлайн: открытые игры, кто может зайти, блокировки, приватность и реванш.

Игра по-прежнему одна комната с кодом. Открытая игра — это комната с visibility = 'open':
она ещё и показывается в списке «Онлайн». Все запросы здесь лёгкие (индексы, лимиты),
потому что сервер один процесс.
"""

import time

from flask import Blueprint, jsonify, request, session

from . import friends
from .db import get_db
from .friends import friend_ids
from .rooms_common import RoomError, add_player, create_room_and_host, get_player_or_404, get_room_or_404

VISIBILITIES = ("code", "friends", "open")
# Играть с незнакомыми можно в игры на своих телефонах и только в эти.
ONLINE_GAMES = ("sentence", "reverse", "mirage")
OPEN_MAX_PLAYERS = 8
# Открытая игра в списке, пока кто-то в ней опрашивает сервер (иначе это «призрак» закрытой вкладки).
LIST_FRESH_SECONDS = 300
LIST_LIMIT = 60
INVITE_POLICIES = ("friends", "nobody")

online_bp = Blueprint("online", __name__, url_prefix="/api")


def _error(message, status=400):
    return jsonify({"error": message}), status


def normalize_visibility(raw):
    return raw if raw in VISIBILITIES else "code"


# ---------- бан (чужой модуль, может ещё не быть) ----------


def ban_info(db, user_id):
    try:
        from . import moderation
    except ImportError:
        return None
    try:
        return moderation.ban_info(db, user_id) if moderation.is_banned(db, user_id) else None
    except Exception:
        return None


def is_banned(db, user_id):
    return bool(user_id) and ban_info(db, user_id) is not None


# ---------- блокировки ----------


def is_blocked_pair(db, a, b):
    if not a or not b:
        return False
    return (
        db.execute(
            "SELECT 1 FROM user_blocks WHERE (user_id = ? AND blocked_id = ?) OR (user_id = ? AND blocked_id = ?) LIMIT 1",
            (a, b, b, a),
        ).fetchone()
        is not None
    )


def blocked_by(db, user_id):
    """Кого заблокировал сам человек (в одну сторону)."""
    if not user_id:
        return set()
    rows = db.execute("SELECT blocked_id FROM user_blocks WHERE user_id = ?", (user_id,)).fetchall()
    return {r["blocked_id"] for r in rows}


def blocked_with(db, user_id):
    """Все, с кем у человека блок в любую сторону."""
    rows = db.execute(
        "SELECT blocked_id AS x FROM user_blocks WHERE user_id = ? UNION SELECT user_id AS x FROM user_blocks WHERE blocked_id = ?",
        (user_id, user_id),
    ).fetchall()
    return {r["x"] for r in rows}


# ---------- создание и вход ----------


def check_can_create(db, game_type, device_mode, user_id, visibility):
    """Для create_room_and_host: кто и какую игру может открыть не по коду."""
    if visibility == "code":
        return
    if not user_id:
        raise RoomError("Чтобы создать игру для друзей или открытую, войдите в аккаунт", 401)
    if game_type not in ONLINE_GAMES or device_mode != "remote":
        raise RoomError("В эту игру можно играть только по коду", 400)
    if visibility == "open" and is_banned(db, user_id):
        raise RoomError("Открытые игры для вас сейчас закрыты", 403)


def seated_count(db, room_id):
    return db.execute(
        "SELECT COUNT(*) AS n FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL", (room_id,)
    ).fetchone()["n"]


def check_join(db, room, user_id, is_display=False):
    """Пускает ли игра этого человека. Для игр по коду не мешает ничему."""
    vis = room["visibility"]
    if vis == "code":
        return
    if is_display:
        raise RoomError("Экран подключить нельзя: игра не по коду", 400)
    if not user_id:
        raise RoomError("Чтобы войти в эту игру, войдите в аккаунт", 401)
    host_uid = room["created_by_user_id"]
    if user_id == host_uid:
        return
    if vis == "friends":
        if not host_uid or not friends.are_friends(db, host_uid, user_id) or is_blocked_pair(db, host_uid, user_id):
            raise RoomError("Эта игра только для друзей ведущего", 403)
        return
    if is_banned(db, user_id):
        raise RoomError("Открытые игры для вас сейчас закрыты", 403)
    if seated_count(db, room["id"]) >= OPEN_MAX_PLAYERS:
        raise RoomError("В игре уже нет мест", 409)
    others = blocked_with(db, user_id)
    if others:
        marks = ",".join("?" for _ in others)
        hit = db.execute(
            f"SELECT 1 FROM players WHERE room_id = ? AND left_at IS NULL AND user_id IN ({marks}) LIMIT 1",
            (room["id"], *others),
        ).fetchone()
        if hit:
            raise RoomError("В эту игру войти нельзя", 403)


def room_extras(room):
    """Что видит клиент про видимость игры (кладётся в state.room)."""
    vis = room["visibility"]
    return {"visibility": vis, "maxPlayers": OPEN_MAX_PLAYERS if vis == "open" else None}


def games_played(db, user_ids):
    """user_id -> сколько игр сыграно (из истории)."""
    ids = [u for u in set(user_ids) if u]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT user_id, COUNT(*) AS n FROM game_history_players WHERE user_id IN ({marks}) GROUP BY user_id", ids
    ).fetchall()
    return {r["user_id"]: r["n"] for r in rows}


# ---------- список открытых игр ----------


def _waiting_seconds(created_at):
    """created_at комнаты лежит как 'YYYY-MM-DD HH:MM:SS' по UTC."""
    try:
        t = time.mktime(time.strptime(created_at, "%Y-%m-%d %H:%M:%S")) - time.timezone
    except (TypeError, ValueError):
        return 0
    return max(0, int(time.time() - t))


@online_bp.route("/online/games", methods=["GET"])
def open_games():
    uid = session.get("user_id")
    if not uid:
        return _error("Нужно войти в аккаунт", 401)
    db = get_db()
    ban = ban_info(db, uid)
    if ban:
        return jsonify({"games": [], "counts": {}, "banned": {"until": ban.get("until"), "permanent": bool(ban.get("permanent"))}})
    game = request.args.get("game")
    args = [LIST_FRESH_SECONDS, uid]
    sql = """SELECT r.id, r.code, r.game_type, r.created_at, r.visibility,
                    h.name AS host_name, h.avatar_type, h.avatar_value, h.user_id AS host_uid
             FROM rooms r JOIN players h ON h.room_id = r.id AND h.is_host = 1
             WHERE r.visibility IN ('open', 'friends') AND r.status = 'lobby' AND r.device_mode = 'remote'
               AND (r.last_active_at >= datetime('now', '-' || ? || ' seconds') OR r.created_by_user_id = ?)"""
    sql += " ORDER BY r.created_at DESC LIMIT ?"
    args.append(LIST_LIMIT)
    rows = db.execute(sql, args).fetchall()
    if not rows:
        return jsonify({"games": [], "counts": {}})
    ids = [r["id"] for r in rows]
    marks = ",".join("?" for _ in ids)
    seated = db.execute(
        f"SELECT room_id, user_id FROM players WHERE room_id IN ({marks}) AND is_display = 0 AND left_at IS NULL", ids
    ).fetchall()
    by_room = {}
    for p in seated:
        by_room.setdefault(p["room_id"], []).append(p["user_id"])
    mine = {rid for rid, uids in by_room.items() if uid in uids}
    hidden = blocked_with(db, uid)
    my_friends = friend_ids(db, uid)
    games, counts = [], {}
    for r in rows:
        members = by_room.get(r["id"], [])
        is_mine = r["id"] in mine or r["host_uid"] == uid
        # игры «для друзей» видны только создателю и его друзьям
        if r["visibility"] == "friends" and not is_mine and r["host_uid"] not in my_friends:
            continue
        if not is_mine and r["host_uid"] in hidden:
            continue
        # свою игру человек видит всегда (с пометкой), чужие полные не показываем
        if not is_mine and len(members) >= OPEN_MAX_PLAYERS:
            continue
        if not is_mine and hidden and any(m in hidden for m in members):
            continue
        counts[r["game_type"]] = counts.get(r["game_type"], 0) + 1
        if game and r["game_type"] != game:
            continue
        inside = [m for m in members if m in my_friends]
        games.append(
            {
                "code": r["code"],
                "gameType": r["game_type"],
                "hostName": r["host_name"],
                "hostAvatarType": r["avatar_type"],
                "hostAvatarValue": r["avatar_value"],
                "hostIsFriend": r["host_uid"] in my_friends,
                "players": len(members),
                "maxPlayers": OPEN_MAX_PLAYERS,
                "waitingSeconds": _waiting_seconds(r["created_at"]),
                "friendsInside": len(inside),
                "mine": is_mine,
                "visibility": r["visibility"],
            }
        )
    games.sort(key=lambda g: not g["mine"])
    return jsonify({"games": games, "counts": counts})


# ---------- блокировки: API ----------


@online_bp.route("/blocks", methods=["GET"])
def my_blocks():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"blocks": []})
    rows = get_db().execute(
        """SELECT b.id, u.name, u.avatar_type, u.avatar_value FROM user_blocks b
           JOIN users u ON u.id = b.blocked_id WHERE b.user_id = ? ORDER BY b.id DESC LIMIT 200""",
        (uid,),
    ).fetchall()
    return jsonify(
        {
            "blocks": [
                {
                    "id": r["id"],
                    "name": r["name"] or "Игрок",
                    "avatarType": r["avatar_type"] or "emoji",
                    "avatarValue": r["avatar_value"] or "🙂",
                }
                for r in rows
            ]
        }
    )


@online_bp.route("/blocks/<int:block_id>/remove", methods=["POST"])
def unblock(block_id):
    uid = session.get("user_id")
    if not uid:
        return _error("Нужно войти в аккаунт", 401)
    db = get_db()
    db.execute("DELETE FROM user_blocks WHERE id = ? AND user_id = ?", (block_id, uid))
    db.commit()
    return jsonify({"ok": True})


@online_bp.route("/rooms/<code>/players/<player_id>/block", methods=["POST"])
def block_player(code, player_id):
    """«Заблокировать» из шторки игрока. Блок тихий: человек о нём не узнаёт."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return _error("Игра закрыта", 404)
    me = get_player_or_404(db, room["id"], data.get("token"))
    if not me:
        return _error("Вы не участвуете в этой игре", 403)
    if not me["user_id"]:
        return _error("Чтобы блокировать, войдите в аккаунт", 403)
    target = db.execute(
        "SELECT user_id FROM players WHERE id = ? AND room_id = ? AND is_display = 0", (player_id, room["id"])
    ).fetchone()
    if not target:
        return _error("Игрок не найден", 404)
    if not target["user_id"]:
        return _error("Без аккаунта заблокировать нельзя", 400)
    if target["user_id"] == me["user_id"]:
        return _error("Это вы", 400)
    block_user(db, me["user_id"], target["user_id"])
    return jsonify({"ok": True})


@online_bp.route("/rooms/<code>/players/<player_id>/unblock", methods=["POST"])
def unblock_player(code, player_id):
    """«Разблокировать» из карточки игрока: id людей клиенту не отдаём, поэтому по игроку комнаты."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return _error("Игра закрыта", 404)
    me = get_player_or_404(db, room["id"], data.get("token"))
    if not me or not me["user_id"]:
        return _error("Нужно войти в аккаунт", 403)
    target = db.execute(
        "SELECT user_id FROM players WHERE id = ? AND room_id = ? AND is_display = 0", (player_id, room["id"])
    ).fetchone()
    if not target or not target["user_id"]:
        return _error("Игрок не найден", 404)
    db.execute("DELETE FROM user_blocks WHERE user_id = ? AND blocked_id = ?", (me["user_id"], target["user_id"]))
    db.commit()
    return jsonify({"ok": True})


def block_user(db, user_id, blocked_id):
    db.execute("INSERT OR IGNORE INTO user_blocks (user_id, blocked_id) VALUES (?, ?)", (user_id, blocked_id))
    # дружба остаётся (друг в списке с пометкой «заблокирован»), снимаются только запросы в друзья
    db.execute(
        "DELETE FROM friend_requests WHERE (from_user_id = ? AND to_user_id = ?) OR (from_user_id = ? AND to_user_id = ?)",
        (user_id, blocked_id, blocked_id, user_id),
    )
    db.commit()


# ---------- приватность ----------


@online_bp.route("/privacy", methods=["GET", "POST"])
def privacy():
    uid = session.get("user_id")
    if not uid:
        return _error("Нужно войти в аккаунт", 401)
    db = get_db()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        policy = data.get("invitePolicy")
        if policy not in INVITE_POLICIES:
            return _error("Неизвестная настройка")
        db.execute("UPDATE users SET invite_policy = ? WHERE id = ?", (policy, uid))
        db.commit()
    row = db.execute("SELECT invite_policy FROM users WHERE id = ?", (uid,)).fetchone()
    return jsonify({"invitePolicy": (row["invite_policy"] if row else None) or "friends"})


def accepts_invites(db, user_id):
    row = db.execute("SELECT invite_policy FROM users WHERE id = ?", (user_id,)).fetchone()
    return not row or (row["invite_policy"] or "friends") != "nobody"


# ---------- «Сыграть ещё раз» ----------


@online_bp.route("/rooms/<code>/rematch", methods=["POST"])
def rematch(code):
    """Первый нажавший открывает такую же игру и становится ведущим, остальные заходят в неё."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return _error("Игра закрыта", 404)
    me = get_player_or_404(db, room["id"], data.get("token"))
    if not me or me["is_display"]:
        return _error("Вы не участвуете в этой игре", 403)
    if room["status"] not in ("finished", "final_results"):
        return _error("Игра ещё идёт", 409)
    if room["device_mode"] != "remote" or room["game_type"] not in ONLINE_GAMES:
        return _error("Эту игру повторить нельзя", 400)
    uid = me["user_id"]

    existing = None
    if room["rematch_code"]:
        existing = db.execute(
            "SELECT * FROM rooms WHERE code = ? AND status = 'lobby'", (room["rematch_code"],)
        ).fetchone()
    try:
        if existing:
            check_join(db, existing, uid)
            already = db.execute(
                "SELECT token, id FROM players WHERE room_id = ? AND left_at IS NULL AND is_display = 0 AND "
                "((user_id IS NOT NULL AND user_id = ?) OR device_id = ?)",
                (existing["id"], uid, me["device_id"]),
            ).fetchone()
            if already:
                return jsonify({"code": existing["code"], "token": already["token"], "playerId": already["id"]})
            token, player_id = add_player(
                db,
                existing,
                me["name"],
                me["avatar_type"],
                me["avatar_value"],
                gender=me["gender"],
                user_id=uid,
                device_id=me["device_id"],
            )
            db.commit()
            return jsonify({"code": existing["code"], "token": token, "playerId": player_id})
        vis = room["visibility"]
        one_room = False
        if room["game_type"] == "mirage":
            st = db.execute("SELECT one_room FROM mirage_state WHERE room_id = ?", (room["id"],)).fetchone()
            one_room = bool(st and st["one_room"])
            if one_room:
                vis = "code"  # «сидим рядом» бывает только по коду
        _rid, new_code, token, player_id = create_room_and_host(
            db,
            room["game_type"],
            me["name"],
            me["avatar_type"],
            me["avatar_value"],
            created_by_user_id=uid,
            gender=me["gender"],
            device_id=me["device_id"],
            visibility=vis,
        )
    except RoomError as e:
        return _error(e.message, e.status)
    if room["game_type"] == "reverse":
        db.execute("UPDATE rooms SET reverse_mode = ? WHERE id = ?", (room["reverse_mode"], _rid))
    elif room["game_type"] == "mirage":
        from . import mirage_game as mg

        mg.ensure_state(db, _rid, one_room=one_room)
    db.execute("UPDATE rooms SET rematch_code = ? WHERE id = ?", (new_code, room["id"]))
    db.commit()
    return jsonify({"code": new_code, "token": token, "playerId": player_id})
