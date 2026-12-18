"""«Одна активная игра на игрока»: короткие сводки для мини-панели на главном экране
и для шторок «вы выйдете из текущей игры».

Важно: эти запросы НЕ считаются активностью игры (не трогают last_active_at), иначе
панель, которая спрашивает про игру раз в несколько секунд, не дала бы брошенной игре
закрыться по таймауту.
"""

from flask import Blueprint, jsonify, request

from . import game
from . import hat_game as hg
from . import reverse_game as rg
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


def _your_turn(db, room, player):
    """Ждут ли сейчас именно этого игрока (кнопка игры в меню светится «ваш ход»)."""
    if _status(room) != "playing":
        return False
    rid, pid, kind = room["id"], player["id"], room["game_type"]
    if kind == "sentence":
        if room["status"] == "answering":
            row = db.execute(
                """SELECT COUNT(*) AS n FROM round_prompts rp
                   JOIN round_group_members m ON m.group_id = rp.group_id AND m.player_id = ?
                   WHERE rp.room_id = ? AND rp.round_number = ?
                     AND NOT EXISTS (SELECT 1 FROM submissions s WHERE s.round_prompt_id = rp.id AND s.player_id = ?)""",
                (pid, rid, room["current_round"], pid),
            ).fetchone()
            return row["n"] > 0
        if room["status"] == "voting":
            rp, _total = game.current_voting_round_prompt(db, room)
            if not rp or pid not in game.eligible_voter_ids(db, rid, rp["group_id"]):
                return False
            voted = db.execute(
                "SELECT 1 FROM votes WHERE round_prompt_id = ? AND voter_player_id = ?", (rp["id"], pid)
            ).fetchone()
            return not voted
        return False
    if kind == "hat":
        st = db.execute("SELECT phase, explainer_id, guesser_id FROM hat_state WHERE room_id = ?", (rid,)).fetchone()
        return bool(st and st["phase"] in ("turn_ready", "turn_running") and pid in (st["explainer_id"], st["guesser_id"]))
    if kind == "mirage":
        st = db.execute("SELECT phase, storyteller_id, round_number FROM mirage_state WHERE room_id = ?", (rid,)).fetchone()
        if not st:
            return False
        if st["phase"] == "clue":
            return st["storyteller_id"] == pid
        if st["phase"] == "pick":
            if st["storyteller_id"] == pid:
                return False
            placed = db.execute(
                "SELECT 1 FROM mirage_deck WHERE room_id = ? AND state = 'table' AND player_id = ?", (rid, pid)
            ).fetchone()
            return not placed
        if st["phase"] == "vote":
            if st["storyteller_id"] == pid:
                return False
            voted = db.execute(
                "SELECT 1 FROM mirage_votes WHERE room_id = ? AND round_number = ? AND voter_id = ?",
                (rid, st["round_number"], pid),
            ).fetchone()
            return not voted
        return False
    if kind == "reverse":
        rnd = db.execute(
            "SELECT * FROM reverse_rounds WHERE room_id = ? ORDER BY round_number DESC LIMIT 1", (rid,)
        ).fetchone()
        if not rnd:
            return False
        phase = rnd["phase"]
        if phase == "recording_original":
            return pid in (rnd["speaker_id"], rnd["imitator_id"])
        if phase in ("recording_imitation", "recording_guess"):
            return pid == rnd["imitator_id"]
        if phase == "voting":
            if pid not in {p["id"] for p in rg.voters_for_round(db, rnd)}:
                return False
            return not db.execute(
                "SELECT 1 FROM reverse_votes WHERE round_id = ? AND player_id = ?", (rnd["id"], pid)
            ).fetchone()
        if phase == "guessing":
            if pid == rnd["speaker_id"]:
                return False
            return not db.execute(
                "SELECT 1 FROM reverse_answers WHERE round_id = ? AND player_id = ?", (rnd["id"], pid)
            ).fetchone()
        return False
    return False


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
            "yourTurn": bool(_your_turn(db, room, player)) if status == "playing" else False,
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
