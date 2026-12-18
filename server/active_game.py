"""«Одна активная игра на игрока»: короткие сводки для мини-панели на главном экране
и для шторок «вы выйдете из текущей игры».

Важно: эти запросы НЕ считаются активностью игры (не трогают last_active_at), иначе
панель, которая спрашивает про игру раз в несколько секунд, не дала бы брошенной игре
закрыться по таймауту.
"""

from flask import Blueprint, jsonify, request

from . import game
from . import hat_game as hg
from .db import get_db
from .rooms_common import get_player_or_404, gone_response

active_bp = Blueprint("active_game", __name__, url_prefix="/api/rooms")

FINISHED = ("finished", "final_results")


def _error(message, status):
    return jsonify({"error": message}), status


def _room(db, code):
    return db.execute("SELECT * FROM rooms WHERE code = ?", ((code or "").upper(),)).fetchone()


def _status(room):
    if room["status"] in FINISHED:
        return "finished"
    return "lobby" if room["status"] == "lobby" else "playing"


def _rounds(db, room):
    """(текущий раунд, всего раундов или None) для игры, которая идёт."""
    rid = room["id"]
    kind = room["game_type"]
    if kind == "sentence":
        return room["current_round"] or None, game.TOTAL_ROUNDS
    if kind == "hat":
        st = db.execute("SELECT round_number FROM hat_state WHERE room_id = ?", (rid,)).fetchone()
        return (st["round_number"] or None) if st else None, hg.TOTAL_ROUNDS
    if kind == "mirage":
        st = db.execute("SELECT round_number FROM mirage_state WHERE room_id = ?", (rid,)).fetchone()
        return (st["round_number"] or None) if st else None, None
    if kind == "reverse":
        st = db.execute("SELECT round_number, total_rounds FROM reverse_state WHERE room_id = ?", (rid,)).fetchone()
        if not st:
            return None, None
        return st["round_number"] or None, st["total_rounds"] or None
    return None, None  # «Слабо?!» не делится на раунды для игрока


def _players(db, room):
    return db.execute(
        "SELECT COUNT(*) AS n FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL", (room["id"],)
    ).fetchone()["n"]


@active_bp.route("/<code>/summary", methods=["GET"])
def summary(code):
    """Сводка игры для её участника (по токену): что за игра, на каком она этапе, кто ведёт."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return _error("Игра закрыта", 404)
    token = request.args.get("token")
    player = get_player_or_404(db, room["id"], token)
    if not player:
        gone = gone_response(db, room["id"], token)
        return gone if gone else _error("Вы не участвуете в этой игре", 404)
    status = _status(room)
    rnd, total = _rounds(db, room) if status == "playing" else (None, None)
    return jsonify(
        {
            "code": room["code"],
            "gameType": room["game_type"],
            "status": status,
            "isHost": bool(player["is_host"]),
            "playerCount": _players(db, room),
            "round": rnd,
            "totalRounds": total,
            "endReason": room["end_reason"] if "end_reason" in room.keys() else None,
        }
    )


@active_bp.route("/<code>/preview", methods=["GET"])
def preview(code):
    """Что за игра по этому коду (для шторки «Войти в другую игру?»): без токена, без личных данных."""
    db = get_db()
    room = _room(db, code)
    if not room:
        return _error("Игра не найдена", 404)
    host = db.execute(
        "SELECT name FROM players WHERE room_id = ? AND is_host = 1 AND is_display = 0 LIMIT 1", (room["id"],)
    ).fetchone()
    return jsonify(
        {
            "code": room["code"],
            "gameType": room["game_type"],
            "status": _status(room),
            "hostName": host["name"] if host else None,
            "playerCount": _players(db, room),
        }
    )
