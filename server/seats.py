"""Getting a lost seat back, and removing a player who is gone.

Both are for the sentence and reverse games, where every player is one real
device and the game waits for each of them. (Fanty has its own player
handling.)

* A player whose browser lost the room session picks their name from the list
  and asks for the seat; the host says yes, and the seat gets a fresh token.
* The host can remove a player so the game stops waiting for them — as long as
  enough players stay to carry on.
"""

import uuid

from flask import Blueprint, jsonify, request

from . import game
from .history import record_room
from . import reverse_game as rg
from . import hat_game as hg
from . import mirage_game as mg
from .db import get_db
from .rooms_common import (
    MAX_NAME_LEN,
    clean_str,
    get_player_or_404,
    get_room_or_404,
    split_avatar_value,
    validate_avatar,
    gone_response,
    mark_left,
    players_with_presence,
    set_end_reason,
)

seats_bp = Blueprint("seats", __name__, url_prefix="/api/rooms")

SEAT_GAMES = ("sentence", "reverse", "hat", "mirage")
MAX_PENDING_CLAIMS = 20


def error(message, status=400):
    return jsonify({"error": message}), status


def players_word(n):
    last, tens = n % 10, n % 100
    if 11 <= tens <= 14:
        return f"{n} игроков"
    if last == 1:
        return f"{n} игрок"
    if 2 <= last <= 4:
        return f"{n} игрока"
    return f"{n} игроков"


def min_players(game_type):
    if game_type == "sentence":
        return game.MIN_PLAYERS
    if game_type == "mirage":
        return mg.MIN_PLAYERS
    return hg.MIN_PLAYERS if game_type == "hat" else rg.MIN_PLAYERS


def _room(db, code):
    room = get_room_or_404(db, code)
    if not room or room["game_type"] not in SEAT_GAMES:
        return None
    return room


def _seats(db, room_id):
    return db.execute(
        "SELECT * FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL ORDER BY joined_at",
        (room_id,),
    ).fetchall()


@seats_bp.route("/<code>/seats", methods=["GET"])
def list_seats(code):
    """Who is in the room — for someone who lost their session to pick themselves from."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    return jsonify(
        {
            "status": room["status"],
            "gameType": room["game_type"],
            # who can be taken back: someone still connected can't be, and neither can the host
            # (the host is the one who says yes)
            "seats": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "avatarType": p["avatar_type"],
                    "avatarValue": p["avatar_value"],
                    "online": item["online"],
                    "isHost": item["isHost"],
                }
                for p, item in zip(_seats(db, room["id"]), players_with_presence(_seats(db, room["id"])))
            ],
        }
    )


@seats_bp.route("/<code>/claims", methods=["POST"])
def create_claim(code):
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    if room["status"] == "lobby":
        return error("Игра ещё не началась — просто присоединитесь к игре")
    if room["status"] in ("finished", "final_results"):
        return error("Игра уже завершена")
    data = request.get_json(silent=True) or {}
    seat = next((p for p in _seats(db, room["id"]) if p["id"] == data.get("playerId")), None)
    if not seat:
        return error("Этого игрока в игре нет", 404)
    if seat["is_host"]:
        return error("Место хоста вернуть нельзя: подтверждает хост")
    if players_with_presence([seat])[0]["online"]:
        return error("Этот игрок сейчас в сети. Если это вы, подождите минуту и попробуйте снова")
    if db.execute(
        "SELECT COUNT(*) AS c FROM seat_claims WHERE room_id = ? AND status = 'pending'", (room["id"],)
    ).fetchone()["c"] >= MAX_PENDING_CLAIMS:
        return error("Слишком много запросов — попросите хоста подтвердить предыдущие")

    # one open request per seat: a newer one replaces the older
    db.execute(
        "UPDATE seat_claims SET status = 'denied' WHERE player_id = ? AND status = 'pending'", (seat["id"],)
    )
    claim_id = str(uuid.uuid4())
    secret = uuid.uuid4().hex
    db.execute(
        "INSERT INTO seat_claims (id, room_id, player_id, secret, device_id) VALUES (?, ?, ?, ?, ?)",
        (claim_id, room["id"], seat["id"], secret, data.get("deviceId")),
    )
    db.commit()
    return jsonify({"claimId": claim_id, "secret": secret})


@seats_bp.route("/<code>/claims/<claim_id>", methods=["GET"])
def get_claim(code, claim_id):
    """The requester polls this. An approved claim hands over the new token once."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    claim = db.execute(
        "SELECT * FROM seat_claims WHERE id = ? AND room_id = ? AND secret = ?",
        (claim_id, room["id"], request.args.get("secret") or ""),
    ).fetchone()
    if not claim:
        return error("Запрос не найден", 404)
    if claim["status"] == "approved" and claim["new_token"]:
        token = claim["new_token"]
        db.execute("UPDATE seat_claims SET new_token = NULL WHERE id = ?", (claim["id"],))
        db.commit()
        return jsonify({"status": "approved", "token": token, "playerId": claim["player_id"]})
    if claim["status"] == "approved":
        return jsonify({"status": "delivered"})
    return jsonify({"status": claim["status"]})


@seats_bp.route("/<code>/claims/<claim_id>/resolve", methods=["POST"])
def resolve_claim(code, claim_id):
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    host = get_player_or_404(db, room["id"], data.get("token"))
    if not host or not host["is_host"]:
        return error("Только хост может ответить на запрос", 403)
    claim = db.execute(
        "SELECT * FROM seat_claims WHERE id = ? AND room_id = ? AND status = 'pending'", (claim_id, room["id"])
    ).fetchone()
    if not claim:
        return error("Запрос уже обработан", 404)
    if data.get("approve"):
        seat = db.execute(
            "SELECT * FROM players WHERE id = ? AND left_at IS NULL", (claim["player_id"],)
        ).fetchone()
        if not seat:
            db.execute("UPDATE seat_claims SET status = 'denied' WHERE id = ?", (claim["id"],))
            db.commit()
            return error("Этого игрока уже нет в игре", 404)
        new_token = uuid.uuid4().hex
        # the old token stops working: whoever held it is out, the seat has one owner
        db.execute(
            "UPDATE players SET token = ?, device_id = ? WHERE id = ?", (new_token, claim["device_id"], seat["id"])
        )
        db.execute("UPDATE seat_claims SET status = 'approved', new_token = ? WHERE id = ?", (new_token, claim["id"]))
    else:
        db.execute("UPDATE seat_claims SET status = 'denied' WHERE id = ?", (claim["id"],))
    db.commit()
    return jsonify({"ok": True})


@seats_bp.route("/<code>/profile", methods=["POST"])
def change_profile(code):
    """A player changes their own name and avatar while the game is still in the
    lobby. Only for this game: the account's own name and photo stay as they are."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    me = get_player_or_404(db, room["id"], data.get("token"))
    if not me:
        return error("Вы не в этой игре", 403)
    if me["is_display"]:
        return error("У экрана нельзя менять имя и фото", 403)
    if room["status"] != "lobby":
        return error("Игра уже началась: имя и фото поменять нельзя")
    name = clean_str(data.get("name"), MAX_NAME_LEN)
    if not name:
        return error("Введите имя")
    avatar_type, avatar_value = validate_avatar(data.get("avatarType"), data.get("avatarValue"))
    if avatar_type == "emoji":
        emoji = split_avatar_value(avatar_value)[0]
        taken = db.execute(
            """SELECT 1 FROM players
               WHERE room_id = ? AND is_display = 0 AND left_at IS NULL AND id != ? AND avatar_type = 'emoji'
                 AND (avatar_value = ? OR avatar_value LIKE ?)""",
            (room["id"], me["id"], emoji, emoji + "|%"),
        ).fetchone()
        if taken:
            return error("Этот эмодзи уже выбрал другой игрок, выберите другой")
    db.execute(
        "UPDATE players SET name = ?, avatar_type = ?, avatar_value = ? WHERE id = ?",
        (name, avatar_type, avatar_value, me["id"]),
    )
    db.commit()
    return jsonify({"ok": True, "name": name, "avatarType": avatar_type, "avatarValue": avatar_value})


@seats_bp.route("/<code>/kick", methods=["POST"])
def kick_player(code):
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    host = get_player_or_404(db, room["id"], data.get("token"))
    if not host or not host["is_host"]:
        return error("Только хост может исключать игроков", 403)
    if room["status"] in ("finished", "final_results"):
        return error("Игра уже завершена")
    target = next((p for p in _seats(db, room["id"]) if p["id"] == data.get("playerId")), None)
    if not target:
        return error("Этого игрока в игре нет", 404)
    if target["is_host"]:
        return error("Хоста исключить нельзя")

    if room["game_type"] == "mirage" and room["status"] != "lobby":
        return error("В «Миражах» убрать игрока после начала нельзя")
    if room["game_type"] == "hat" and room["status"] != "lobby":
        st = hg.get_state(db, room["id"])
        if st and st["phase"] != hg.PHASE_WRITING:
            return error("В «Шляпе» убрать игрока можно только пока все пишут слова")

    # In the lobby anyone can be removed; once the game runs it has to keep its minimum.
    need = min_players(room["game_type"])
    if room["status"] != "lobby" and len(_seats(db, room["id"])) - 1 < need:
        return error(f"Нельзя исключить: для игры нужно минимум {players_word(need)}")

    remove_from_game(db, room, target, "kicked")
    return jsonify({"ok": True})


def finish_room(db, room, reason):
    """Ends the game for everybody and shows the results of what was played."""
    if room["status"] in ("finished", "final_results"):
        return
    if room["game_type"] == "sentence":
        db.execute("UPDATE rooms SET status = 'final_results', end_reason = ? WHERE id = ?", (reason, room["id"]))
        db.commit()
        record_room(db, room)
    elif room["game_type"] == "hat":
        hg.finish_game(db, room, reason)
    elif room["game_type"] == "mirage":
        mg.finish_game(db, room, reason)
    else:
        db.execute("UPDATE rooms SET status = 'finished', end_reason = ? WHERE id = ?", (reason, room["id"]))
        db.commit()
        record_room(db, room)


def remove_from_game(db, room, target, reason):
    """The player is gone for good — the host removed them ('kicked') or they left
    themselves ('left'). The game stops waiting for them; when too few players are
    left to carry on, it ends with the results."""
    in_game = room["status"] != "lobby"
    mark_left(db, target["id"], reason, in_game)
    if not in_game:
        return
    room = db.execute("SELECT * FROM rooms WHERE id = ?", (room["id"],)).fetchone()

    kind = room["game_type"]
    if len(_seats(db, room["id"])) < min_players(kind):
        # too few players to carry on: nothing to wait for any more, everybody sees the results
        finish_room(db, room, "min_players")
        return
    if kind == "hat":
        st = hg.get_state(db, room["id"])
        if st and st["phase"] == hg.PHASE_WRITING:
            # teams are not drawn yet: their words go with them, and the game may be ready to begin
            hg.remove_player_words(db, room, target["id"])
        else:
            hg.player_left(db, room, target["id"])
    elif kind == "mirage":
        mg.player_left(db, room, target["id"])
    elif kind == "sentence":
        game.tick(db, room)
    elif room["status"] == "playing":
        rg.player_left(db, room, target["id"])


@seats_bp.route("/<code>/leave", methods=["POST"])
def leave_game(code):
    """A player leaves the game for good. The host can't: the host can only end the game."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    token = data.get("token")
    player = get_player_or_404(db, room["id"], token)
    if not player:
        if gone_response(db, room["id"], token):
            return jsonify({"ok": True})  # already out
        return error("Игрок не найден", 404)
    if player["is_host"]:
        return error("Хост может только завершить игру для всех", 403)
    if room["status"] in ("finished", "final_results"):
        return jsonify({"ok": True})  # the results are on screen: nothing to leave
    remove_from_game(db, room, player, "left")
    return jsonify({"ok": True})
