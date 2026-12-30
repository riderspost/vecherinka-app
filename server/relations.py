"""Друзья в играх: значки (друг / аккаунт / гость) и приглашения друзей «в сети» в лобби.

Схема друзей общая с потоком «друзья/запросы» (таблицы friendships, friend_requests,
users.last_seen_at). Здесь только лёгкие запросы по индексам: никаких обходов всех пользователей.
"""

import time

from flask import Blueprint, jsonify, request, session

from . import friends, online, push
from .db import get_db
from .friends import friend_ids
from .rooms_common import get_player_or_404, get_room_or_404

INVITE_TTL_SECONDS = 15 * 60  # приглашение живёт 15 минут
MAX_INVITED_AT_ONCE = 8
MAX_INVITES_PER_GAME = 2  # одного человека в одну игру зовём не больше двух раз
# Звать друзей можно только в игры на своих телефонах и только пока идёт лобби.
REMOTE_GAMES = ("sentence", "reverse", "mirage")

relations_bp = Blueprint("relations", __name__, url_prefix="/api")


def _error(message, status=400):
    return jsonify({"error": message}), status


def is_online(last_seen_at, now=None):
    now = time.time() if now is None else now
    return bool(last_seen_at is not None and now - last_seen_at <= friends.ONLINE_WINDOW)


def pending_request_targets(db, user_id):
    """Кому этот человек уже отправил запрос (ждёт ответа)."""
    if not user_id:
        return set()
    rows = db.execute(
        "SELECT to_user_id FROM friend_requests WHERE from_user_id = ? AND status = 'pending'", (user_id,)
    ).fetchall()
    return {r["to_user_id"] for r in rows}


def add_relations(db, items, rows, viewer, with_games=False):
    """Каждому игроку из списка добавляет relation (глазами `viewer`, его строки в players):
    'me' — это сам зритель, 'friend' — друг, 'account' — вошёл с аккаунтом (можно добавить),
    'guest' — гость. Для аккаунта ещё requested: запрос уже отправлен. Чужие user_id клиенту не уходят."""
    viewer_uid = viewer["user_id"] if viewer is not None else None
    friends = friend_ids(db, viewer_uid)
    asked = pending_request_targets(db, viewer_uid) if viewer_uid else set()
    my_blocks = online.blocked_by(db, viewer_uid)
    played = online.games_played(db, [r["user_id"] for r in rows]) if with_games else {}
    for item, row in zip(items, rows):
        uid = row["user_id"]
        if row["id"] == (viewer["id"] if viewer is not None else None) or (uid and uid == viewer_uid):
            item["relation"] = "me"
            item["hasAccount"] = bool(viewer_uid)
        elif uid and uid in friends:
            item["relation"] = "friend"
        elif uid:
            item["relation"] = "account"
            item["requested"] = uid in asked
        else:
            item["relation"] = "guest"
        if uid and uid in my_blocks and item["relation"] != "me":
            item["blocked"] = True  # виден только тому, кто заблокировал
        if with_games and uid:
            item["games"] = played.get(uid, 0)
    return items


def _room_player_for_invite(db, code, token):
    room = get_room_or_404(db, code)
    if not room:
        return None, None, _error("Игра закрыта", 404)
    player = get_player_or_404(db, room["id"], token)
    if not player:
        return None, None, _error("Вы не участвуете в этой игре", 403)
    if not player["is_host"]:
        return None, None, _error("Звать в игру может только ведущий", 403)
    if not player["user_id"]:
        return None, None, _error("Звать друзей можно после входа в аккаунт", 403)
    if room["game_type"] not in REMOTE_GAMES or room["device_mode"] != "remote":
        return None, None, _error("В эту игру друзей позвать нельзя: она на одном телефоне", 400)
    if room["status"] != "lobby":
        return None, None, _error("Игра уже началась", 409)
    cap = online.effective_max(room)
    if cap and online.seated_count(db, room["id"]) >= cap:
        return None, None, _error("В игре уже нет мест", 409)
    if room["together"]:
        return None, None, _error("Все сидят рядом: заходят по коду или QR", 400)
    return room, player, None


def _invitable_item(r, now):
    """Состояние приглашения для хоста: none | pending (ждём) | noanswer (15 минут тишины) | declined (отказ)."""
    state, can = "none", True
    if r["invite_status"] == "declined":
        state, can = "declined", False
    elif r["invite_status"] is not None:
        if r["invited_at"] and now - r["invited_at"] <= INVITE_TTL_SECONDS:
            state, can = "pending", False
        else:
            state = "noanswer"
            can = (r["sent_count"] or 1) < MAX_INVITES_PER_GAME
    return {
        "userId": r["id"],
        "name": r["name"] or "Игрок",
        "avatarType": r["avatar_type"] or "emoji",
        "avatarValue": r["avatar_value"] or "🙂",
        "online": is_online(r["last_seen_at"], now),
        "invited": state == "pending",
        "inviteState": state,
        "canInvite": can,
    }


@relations_bp.route("/rooms/<code>/invitable", methods=["GET"])
def invitable(code):
    """Друзья этого игрока, которых можно позвать: онлайн сверху, кто уже в игре, не показываем."""
    db = get_db()
    room, player, err = _room_player_for_invite(db, code, request.args.get("token"))
    if err:
        return err
    now = time.time()
    rows = db.execute(
        """SELECT u.id, u.name, u.avatar_type, u.avatar_value, u.last_seen_at,
                  (SELECT gi.created_at FROM game_invites gi
                    WHERE gi.room_id = ? AND gi.to_user_id = u.id) AS invited_at,
                  (SELECT gi.status FROM game_invites gi
                    WHERE gi.room_id = ? AND gi.to_user_id = u.id) AS invite_status,
                  (SELECT gi.sent_count FROM game_invites gi
                    WHERE gi.room_id = ? AND gi.to_user_id = u.id) AS sent_count
           FROM friendships f JOIN users u ON u.id = f.friend_id
           WHERE f.user_id = ?
             AND u.id NOT IN (SELECT blocked_id FROM user_blocks WHERE user_id = f.user_id
                              UNION SELECT user_id FROM user_blocks WHERE blocked_id = f.user_id)
             AND u.id NOT IN (SELECT user_id FROM players
                               WHERE room_id = ? AND user_id IS NOT NULL AND left_at IS NULL)""",
        (room["id"], room["id"], room["id"], player["user_id"], room["id"]),
    ).fetchall()
    friends = [
        _invitable_item(r, now)
        for r in rows
    ]
    friends.sort(key=lambda f: (not f["online"], f["name"].lower()))
    return jsonify({"friends": friends})


@relations_bp.route("/rooms/<code>/invite", methods=["POST"])
def invite(code):
    data = request.get_json(silent=True) or {}
    db = get_db()
    room, player, err = _room_player_for_invite(db, code, data.get("token"))
    if err:
        return err
    wanted = [u for u in (data.get("userIds") or []) if isinstance(u, str)][:MAX_INVITED_AT_ONCE]
    if not wanted:
        return _error("Выберите, кого позвать")
    me = db.execute("SELECT name, avatar_type, avatar_value FROM users WHERE id = ?", (player["user_id"],)).fetchone()
    now = time.time()
    invited = 0
    for uid in dict.fromkeys(wanted):
        ok = db.execute(
            "SELECT u.last_seen_at FROM friendships f JOIN users u ON u.id = f.friend_id "
            "WHERE f.user_id = ? AND f.friend_id = ?",
            (player["user_id"], uid),
        ).fetchone()
        if not ok or not is_online(ok["last_seen_at"], now):
            continue  # звать можно только друзей и только тех, кто сейчас в сети
        if online.is_blocked_pair(db, player["user_id"], uid):
            continue  # блок: приглашения не доходят в обе стороны
        if not online.accepts_invites(db, uid):
            continue  # человек в «Приватности» закрыл приглашения
        inside = db.execute(
            "SELECT 1 FROM players WHERE room_id = ? AND user_id = ? AND left_at IS NULL", (room["id"], uid)
        ).fetchone()
        if inside:
            continue
        prev = db.execute(
            "SELECT status, sent_count FROM game_invites WHERE room_id = ? AND to_user_id = ?", (room["id"], uid)
        ).fetchone()
        if prev and (prev["status"] == "declined" or (prev["sent_count"] or 1) >= MAX_INVITES_PER_GAME):
            continue  # отказался от этой игры или уже звали два раза: больше не зовём
        db.execute(
            """INSERT INTO game_invites (room_id, from_user_id, to_user_id, from_name, from_avatar_type,
                                         from_avatar_value, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
               ON CONFLICT (room_id, to_user_id) DO UPDATE SET
                 status = 'pending', created_at = excluded.created_at, sent_count = sent_count + 1,
                 responded_at = NULL, from_user_id = excluded.from_user_id,
                 from_name = excluded.from_name, from_avatar_type = excluded.from_avatar_type,
                 from_avatar_value = excluded.from_avatar_value""",
            (
                room["id"],
                player["user_id"],
                uid,
                player["name"] or (me["name"] if me else "Друг"),
                player["avatar_type"],
                player["avatar_value"],
                now,
            ),
        )
        invited += 1
        notify_invited(db, uid, room, player)
    db.commit()
    if not invited:
        return _error("Этих друзей сейчас позвать нельзя: нет в сети, отказались или уже звали два раза", 409)
    return jsonify({"invited": invited})


def notify_invited(db, user_id, room, player):
    """Пуш «Анатолий зовёт в игру» тем, у кого включены уведомления. Фоном, ошибки наружу не идут."""
    try:
        push.notify_user(user_id, f"{player['name']} зовёт в игру", "Нажмите, чтобы войти", f"/r/{room['code']}", tag="game-invite")
    except Exception:
        return None


@relations_bp.route("/invites", methods=["GET"])
def my_invites():
    """Приглашения в игру для вошедшего человека. Живые: игра ещё в лобби, человек в ней не сидит."""
    uid = session.get("user_id")
    if not uid:
        return jsonify({"invites": []})
    db = get_db()
    friends.touch_user(db, uid)
    now = time.time()
    rows = db.execute(
        """SELECT gi.id, gi.from_name, gi.from_avatar_type, gi.from_avatar_value, gi.created_at,
                  r.code, r.game_type,
                  (SELECT COUNT(*) FROM players p
                    WHERE p.room_id = r.id AND p.is_display = 0 AND p.left_at IS NULL) AS player_count
           FROM game_invites gi JOIN rooms r ON r.id = gi.room_id
           WHERE gi.to_user_id = ? AND gi.status = 'pending' AND gi.created_at >= ? AND r.status = 'lobby'
             AND NOT EXISTS (SELECT 1 FROM players p
                              WHERE p.room_id = r.id AND p.user_id = gi.to_user_id AND p.left_at IS NULL)
             AND NOT EXISTS (SELECT 1 FROM user_blocks b
                              WHERE (b.user_id = gi.to_user_id AND b.blocked_id = gi.from_user_id)
                                 OR (b.user_id = gi.from_user_id AND b.blocked_id = gi.to_user_id))
           ORDER BY gi.created_at DESC LIMIT 5""",
        (uid, now - INVITE_TTL_SECONDS),
    ).fetchall()
    return jsonify(
        {
            "invites": [
                {
                    "id": r["id"],
                    "code": r["code"],
                    "gameType": r["game_type"],
                    "fromName": r["from_name"],
                    "fromAvatarType": r["from_avatar_type"],
                    "fromAvatarValue": r["from_avatar_value"],
                    "playerCount": r["player_count"],
                }
                for r in rows
            ]
        }
    )


@relations_bp.route("/invites/<int:invite_id>/dismiss", methods=["POST"])
def dismiss_invite(invite_id):
    uid = session.get("user_id")
    if not uid:
        return _error("Нужно войти", 401)
    db = get_db()
    db.execute(
        "UPDATE game_invites SET status = 'dismissed' WHERE id = ? AND to_user_id = ?", (invite_id, uid)
    )
    db.commit()
    return jsonify({"ok": True})


@relations_bp.route("/invites/<int:invite_id>/decline", methods=["POST"])
def decline_invite(invite_id):
    """«Отказаться»: хост увидит отказ и больше не сможет позвать этого человека в эту игру."""
    uid = session.get("user_id")
    if not uid:
        return _error("Нужно войти", 401)
    db = get_db()
    cur = db.execute(
        "UPDATE game_invites SET status = 'declined', responded_at = ? "
        "WHERE id = ? AND to_user_id = ? AND status != 'declined'",
        (time.time(), invite_id, uid),
    )
    db.commit()
    return jsonify({"ok": True, "changed": cur.rowcount > 0})


@relations_bp.route("/rooms/<code>/invite-declines", methods=["GET"])
def invite_declines(code):
    """Кто отказался от приглашений этого хоста: фронт показывает тост «Олег отказался»."""
    db = get_db()
    room, player, err = _room_player_for_invite(db, code, request.args.get("token"))
    if err:
        return err
    rows = db.execute(
        """SELECT gi.id, gi.responded_at, u.name FROM game_invites gi JOIN users u ON u.id = gi.to_user_id
           WHERE gi.room_id = ? AND gi.from_user_id = ? AND gi.status = 'declined'""",
        (room["id"], player["user_id"]),
    ).fetchall()
    return jsonify({"declines": [{"id": r["id"], "name": r["name"] or "Игрок"} for r in rows]})


@relations_bp.route("/rooms/<code>/players/<player_id>/befriend", methods=["POST"])
def befriend(code, player_id):
    """«＋ В друзья» из лобби и итогов: запрос тому, кто сидит в игре с аккаунтом."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return _error("Игра закрыта", 404)
    me = get_player_or_404(db, room["id"], data.get("token"))
    if not me:
        return _error("Вы не участвуете в этой игре", 403)
    if not me["user_id"]:
        return _error("Чтобы добавлять в друзья, войдите в аккаунт", 403)
    target = db.execute(
        "SELECT user_id FROM players WHERE id = ? AND room_id = ? AND is_display = 0", (player_id, room["id"])
    ).fetchone()
    if not target:
        return _error("Игрок не найден", 404)
    if not target["user_id"]:
        return _error("Без аккаунта добавить в друзья нельзя", 400)
    if target["user_id"] == me["user_id"]:
        return _error("Это вы", 400)
    if online.is_blocked_pair(db, me["user_id"], target["user_id"]):
        return _error("Этого человека добавить нельзя", 400)
    return _send_request(db, me["user_id"], target["user_id"])


def _send_request(db, from_id, to_id):
    """Запрос в друзья делает общий модуль друзей (он же шлёт пуши)."""
    result = friends.send_request(db, from_id, to_id)
    if result in ("friends", "accepted"):
        return jsonify({"status": "friend"})
    if result in ("sent", "exists"):
        return jsonify({"status": "requested"})
    if result == "limit":
        return _error("Слишком много запросов в друзья, подождите ответов", 429)
    return _error("Этого человека добавить нельзя", 400)
