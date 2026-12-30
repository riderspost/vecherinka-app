import json

from flask import Blueprint, request, jsonify, session

from . import reverse_game as rg
from .db import get_db
from .history import record_room
from . import online
from .relations import add_relations
from .rooms_common import (
    RoomError,
    get_room_or_404,
    get_player_or_404,
    gone_response,
    results_extras,
    player_public,
    players_with_presence,
    pending_claims,
    touch_player,
    create_room_and_host,
    gen_id,
)

reverse_bp = Blueprint("reverse", __name__, url_prefix="/api/reverse")


def error(message, status=400):
    return jsonify({"error": message}), status


def _room_or_404(db, code):
    room = get_room_or_404(db, code)
    if not room or room["game_type"] != "reverse":
        return None
    return room


def _auth(db, code, token):
    """Returns (room, player, error_response) — exactly one of the last two is set."""
    room = _room_or_404(db, code)
    if not room:
        return None, None, error("Игра не найдена", 404)
    player = get_player_or_404(db, room["id"], token)
    if not player:
        return room, None, gone_response(db, room["id"], token) or error("Игрок не найден", 404)
    return room, player, None


@reverse_bp.route("/rooms", methods=["POST"])
def create_room():
    data = request.get_json(silent=True) or {}
    mode = data.get("mode") or rg.MODE_COMPUTER
    if mode not in rg.MODES:
        return error("Неизвестный режим игры")
    db = get_db()
    try:
        room_id, code, token, player_id = create_room_and_host(
            db,
            "reverse",
            data.get("name"),
            data.get("avatarType"),
            data.get("avatarValue"),
            created_by_user_id=session.get("user_id"),
            device_id=data.get("deviceId"),
            visibility=data.get("visibility"),
            together=bool(data.get("together")),
            max_players=data.get("maxPlayers"),
        )
    except RoomError as e:
        return error(e.message, e.status)
    db.execute("UPDATE rooms SET reverse_mode = ? WHERE id = ?", (mode, room_id))
    db.commit()
    return jsonify({"code": code, "token": token, "playerId": player_id})


@reverse_bp.route("/rooms/<code>/start", methods=["POST"])
def start_game(code):
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if not player["is_host"]:
        return error("Только хост может начать игру")
    if room["status"] != "lobby":
        return error("Игра уже началась")
    if len(rg.get_active_players(db, room["id"])) < rg.MIN_PLAYERS:
        return error(f"Нужно минимум {rg.MIN_PLAYERS} игрока(ов)")
    if room["reverse_mode"] != rg.MODE_OWN and not rg.has_playable_blocks(db):
        return error("В базе нет подходящих блоков фраз — их нужно добавить в админке")
    rg.start_game(db, room)
    return jsonify({"ok": True})


def _read_upload():
    file = request.files.get("file")
    if not file:
        return None, error("Файл не передан")
    return file.read(rg.MAX_AUDIO_BYTES + 1), None


def _chunk_index():
    raw = request.form.get("index")
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return -1


def _chunk_count(db, rnd):
    phrase = db.execute("SELECT text FROM reverse_phrases WHERE id = ?", (rnd["phrase_id"],)).fetchone()
    return len(rg.round_chunks(rnd, phrase["text"] if phrase else ""))


def _upload_chunk(code, kind, expected_phase, who_key, wrong_phase_msg, wrong_player_msg):
    db = get_db()
    room, player, err = _auth(db, code, request.form.get("token"))
    if err:
        return err
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != expected_phase:
        return error(wrong_phase_msg)
    if rnd[who_key] != player["id"]:
        return error(wrong_player_msg)
    data, err = _read_upload()
    if err:
        return err
    try:
        if kind == rg.KIND_ORIGINAL:
            phrase = db.execute("SELECT text FROM reverse_phrases WHERE id = ?", (rnd["phrase_id"],)).fetchone()
            rg.store_original(
                db, rnd, data, rg.round_chunks(rnd, phrase["text"] if phrase else ""), own=rg.is_own_round(db, rnd)
            )
        else:
            rg.store_chunk(db, rnd, kind, _chunk_index(), data, _chunk_count(db, rnd))
    except rg.AudioError as e:
        db.rollback()
        return error(str(e))
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/original", methods=["POST"])
def upload_original(code):
    return _upload_chunk(
        code,
        rg.KIND_ORIGINAL,
        rg.PHASE_RECORDING_ORIGINAL,
        "speaker_id",
        "Сейчас запись фразы не нужна",
        "Фразу сейчас записывает другой игрок",
    )


@reverse_bp.route("/rooms/<code>/imitation", methods=["POST"])
def upload_imitation(code):
    return _upload_chunk(
        code,
        rg.KIND_IMITATION,
        rg.PHASE_RECORDING_IMITATION,
        "imitator_id",
        "Сейчас повторять запись не нужно",
        "Запись сейчас повторяет другой игрок",
    )


@reverse_bp.route("/rooms/<code>/guess", methods=["POST"])
def upload_guess(code):
    """«Свои фразы»: the one who repeated the recording says what they think was said."""
    db = get_db()
    room, player, err = _auth(db, code, request.form.get("token"))
    if err:
        return err
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != rg.PHASE_RECORDING_GUESS:
        return error("Сейчас отгадку записывать не нужно")
    if rnd["imitator_id"] != player["id"]:
        return error("Отгадку сейчас записывает другой игрок")
    data, err = _read_upload()
    if err:
        return err
    try:
        rg.store_guess(db, rnd, data)
    except rg.AudioError as e:
        db.rollback()
        return error(str(e))
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/giveup", methods=["POST"])
def give_up(code):
    """«Не могу угадать»: the one who repeated the recording gives up before saying a guess."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != rg.PHASE_RECORDING_GUESS:
        return error("Сейчас сдаваться не нужно")
    if rnd["imitator_id"] != player["id"]:
        return error("Сдаться может только тот, кто отгадывает")
    try:
        rg.give_up(db, rnd)
    except rg.AudioError as e:
        return error(str(e))
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/vote", methods=["POST"])
def submit_vote(code):
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != rg.PHASE_VOTING:
        return error("Сейчас не время голосовать")
    if rnd["imitator_id"] == player["id"]:
        return error("Отгадавший не голосует")
    if rnd["gave_up"] and rnd["speaker_id"] == player["id"]:
        return error("Загадывающий не голосует за свою загадку")
    vote = data.get("accept")
    if not isinstance(vote, bool):
        return error("Выберите один из вариантов")
    if db.execute(
        "SELECT 1 FROM reverse_votes WHERE round_id = ? AND player_id = ?", (rnd["id"], player["id"])
    ).fetchone():
        return error("Вы уже проголосовали")
    db.execute(
        "INSERT INTO reverse_votes (id, round_id, player_id, vote) VALUES (?, ?, ?, ?)",
        (gen_id(), rnd["id"], player["id"], 1 if vote else 0),
    )
    db.commit()
    rg.finish_voting_if_everyone_voted(db, rnd)
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/answer", methods=["POST"])
def submit_answer(code):
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != rg.PHASE_GUESSING:
        return error("Сейчас не время отвечать")
    if rnd["speaker_id"] == player["id"]:
        return error("Загадавший не отвечает")
    options = json.loads(rnd["options_json"])
    index = data.get("optionIndex")
    if not isinstance(index, int) or isinstance(index, bool) or not (0 <= index < len(options)):
        return error("Выберите вариант ответа")
    already = db.execute(
        "SELECT 1 FROM reverse_answers WHERE round_id = ? AND player_id = ?", (rnd["id"], player["id"])
    ).fetchone()
    if already:
        return error("Вы уже ответили")
    db.execute(
        "INSERT INTO reverse_answers (id, round_id, player_id, option_index) VALUES (?, ?, ?, ?)",
        (gen_id(), rnd["id"], player["id"], index),
    )
    db.commit()

    rg.reveal_if_everyone_answered(db, rnd)
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/reveal", methods=["POST"])
def force_reveal(code):
    """Host shortcut: stop waiting for stragglers and show the answer (guessing only; a vote cannot be cut short)."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if not player["is_host"]:
        return error("Только хост может показать ответ")
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if rnd and rnd["phase"] == rg.PHASE_VOTING:
        return error("Голосование нельзя завершить досрочно: дождитесь всех или уберите зависшего игрока")
    if not rnd or rnd["phase"] != rg.PHASE_GUESSING:
        return error("Сейчас нечего показывать")
    rg.score_and_reveal(db, rnd)
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/next", methods=["POST"])
def next_round(code):
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if not player["is_host"]:
        return error("Только хост может продолжить игру")
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd or rnd["phase"] != rg.PHASE_REVEAL:
        return error("Сейчас нет действия «далее»")
    rg.start_next_round(db, room)
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/end", methods=["POST"])
def end_game(code):
    """Host button: rounds are endless, so this is how a game ends — stop and show the results."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if not player["is_host"]:
        return error("Только хост может завершить игру")
    if room["status"] != "playing":
        return error("Игра сейчас не идёт")
    db.execute("UPDATE rooms SET status = 'finished', end_reason = 'host' WHERE id = ?", (room["id"],))
    db.commit()
    record_room(db, room)
    db.commit()
    return jsonify({"ok": True})


@reverse_bp.route("/rooms/<code>/skip", methods=["POST"])
def skip_round(code):
    """Host escape hatch: a player wandered off mid-round, move on without points."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if not player["is_host"]:
        return error("Только хост может пропустить раунд")
    rnd = rg.get_current_round(db, room["id"]) if room["status"] == "playing" else None
    if not rnd:
        return error("Сейчас нечего пропускать")
    rg.start_next_round(db, room)
    return jsonify({"ok": True})


def _upload_url(filename):
    return f"/uploads/{filename}" if filename else None


def _build_summary(db, room):
    players = {p["id"]: p for p in db.execute("SELECT * FROM players WHERE room_id = ?", (room["id"],)).fetchall()}
    rounds = db.execute(
        "SELECT r.*, ph.text AS phrase_text FROM reverse_rounds r JOIN reverse_phrases ph ON ph.id = r.phrase_id "
        "WHERE r.room_id = ? AND r.phase = ? ORDER BY r.round_number",
        (room["id"], rg.PHASE_REVEAL),
    ).fetchall()
    result = []
    own = room["reverse_mode"] == rg.MODE_OWN
    for r in rounds:
        funny = _upload_url(r["imitation_back_file"])
        if own:
            accepted = bool(r["guess_accepted"])
            guesser = players.get(r["imitator_id"])
            result.append(
                {
                    "roundNumber": r["round_number"],
                    "phrase": None,
                    "speakerName": players[r["speaker_id"]]["name"] if r["speaker_id"] in players else "?",
                    "correctNames": [guesser["name"]] if accepted and guesser else [],
                    "funnyUrl": funny,
                }
            )
            continue
        right = db.execute(
            "SELECT player_id FROM reverse_answers WHERE round_id = ? AND option_index = ?",
            (r["id"], r["correct_index"]),
        ).fetchall()
        result.append(
            {
                "roundNumber": r["round_number"],
                "phrase": r["phrase_text"],
                "speakerName": players[r["speaker_id"]]["name"] if r["speaker_id"] in players else "?",
                "correctNames": [players[a["player_id"]]["name"] for a in right if a["player_id"] in players],
                "funnyUrl": funny,
            }
        )
    return result


def _build_watch(db, room, rnd, is_speaker, is_imitator, own):
    """What the others see while the guesser works, when everybody plays on their own phones.

    Together at one table everyone watches the guesser live, so nothing is sent.
    «Свои фразы»: the others only listen, so they get everything at once — the
    original, the pieces as they are recorded, and the glued recording turned back.
    «Компьютер»: the others still guess later, so no original: only the reversed
    recording the guesser hears.
    """
    phase = rnd["phase"]
    if room["together"] or is_imitator or phase not in (rg.PHASE_RECORDING_IMITATION, rg.PHASE_RECORDING_GUESS):
        return None
    reversed_url = _upload_url(rnd["reversed_file"])
    if not own:
        if is_speaker or phase != rg.PHASE_RECORDING_IMITATION:
            return None
        return {"reversedUrl": reversed_url}
    rows = db.execute(
        "SELECT file FROM reverse_chunks WHERE round_id = ? AND kind = ? ORDER BY idx",
        (rnd["id"], rg.KIND_IMITATION),
    ).fetchall()
    # The straight original stays hidden until the vote: the listeners get the same
    # reversed recording the guesser hears, so for them it is a riddle too.
    return {
        "reversedUrl": reversed_url,
        "pieces": [_upload_url(r["file"]) for r in rows],
        "finalUrl": _upload_url(rnd["imitation_back_file"]) if phase == rg.PHASE_RECORDING_GUESS else None,
    }


def _round_gains(db, room, rnd, answers=None):
    """Who earned what in a finished round and why: {player_id: {"points": n, "reasons": [..]}}.

    Worked out from the round itself (the same rules that hand out the points),
    so it needs no extra columns.
    """
    gains = {}

    def add(pid, points, reason):
        g = gains.setdefault(pid, {"points": 0, "reasons": []})
        g["points"] += points
        g["reasons"].append(reason)

    speaker, imitator = rnd["speaker_id"], rnd["imitator_id"]
    if room["reverse_mode"] == rg.MODE_OWN:
        accepted = bool(rnd["guess_accepted"])
        if rnd["gave_up"]:
            add(imitator, 0, "не смог(ла) угадать")
            if accepted:
                add(speaker, rg.GAVE_UP_SCORE_SPEAKER, "загадку признали нормальной")
            else:
                add(speaker, 0, "загадку признали слишком сложной")
        elif accepted:
            add(imitator, rg.OWN_SCORE_GUESSER, "отгадку засчитали")
            add(speaker, rg.OWN_SCORE_SPEAKER, "его(её) фразу отгадали")
        else:
            add(imitator, 0, "отгадку не засчитали")
            add(speaker, 0, "фразу не отгадали")
        return gains
    answers = answers if answers is not None else db.execute(
        "SELECT * FROM reverse_answers WHERE round_id = ?", (rnd["id"],)
    ).fetchall()
    right = [a for a in answers if a["option_index"] == rnd["correct_index"]]
    for a in answers:
        if a["option_index"] == rnd["correct_index"]:
            add(a["player_id"], 1, "угадал(а) фразу")
        else:
            add(a["player_id"], 0, "ответил(а) неверно")
    if right:
        add(speaker, len(right), f"его(её) фразу поняли: {len(right)}")
    else:
        add(speaker, 0, "фразу никто не угадал")
    return gains


def _build_round_state(db, room, player, rnd):
    phrase = db.execute("SELECT text FROM reverse_phrases WHERE id = ?", (rnd["phrase_id"],)).fetchone()
    options = json.loads(rnd["options_json"])
    phase = rnd["phase"]
    is_speaker = rnd["speaker_id"] == player["id"]
    is_imitator = rnd["imitator_id"] == player["id"]
    chunks = rg.round_chunks(rnd, phrase["text"] if phrase else "")

    st = rg.get_state(db, room["id"])
    reverse = {
        "phase": phase,
        "roundNumber": rnd["round_number"],
        "totalRounds": st["total_rounds"] or None,  # None = endless
        "speakerId": rnd["speaker_id"],
        "imitatorId": rnd["imitator_id"],
        "isSpeaker": is_speaker,
        "isImitator": is_imitator,
        "chunkCount": len(chunks),
        "originalDone": rnd["original_done"],
        "imitationDone": rnd["imitation_done"],
        "mode": room["reverse_mode"],
        "gaveUp": bool(rnd["gave_up"]),
    }
    own = room["reverse_mode"] == rg.MODE_OWN
    watch = _build_watch(db, room, rnd, is_speaker, is_imitator, own)
    if watch:
        reverse["watch"] = watch

    # The phrase is only ever shown to the person who has to say it —
    # everyone else gets it at the reveal, never before.
    if not own and (is_speaker or phase == rg.PHASE_REVEAL):
        reverse["phrase"] = phrase["text"] if phrase else None
    if is_speaker and not own:
        reverse["chunks"] = chunks

    if phase == rg.PHASE_RECORDING_IMITATION and is_imitator:
        # Only reversed clips are ever handed out here — the whole thing
        # first, then the same recording in pieces.
        reverse["reversedUrl"] = _upload_url(rnd["reversed_file"])
        reverse["portions"] = rg.portion_urls(db, rnd)

    if own and phase == rg.PHASE_RECORDING_GUESS and is_imitator:
        # what the guesser works from: their own repeat, turned back
        reverse["listenUrl"] = _upload_url(rnd["imitation_back_file"])

    if own and phase in (rg.PHASE_VOTING, rg.PHASE_REVEAL):
        voters = rg.voters_for_round(db, rnd)
        votes = db.execute("SELECT * FROM reverse_votes WHERE round_id = ?", (rnd["id"],)).fetchall()
        present = {v["id"] for v in voters}
        mine = next((v for v in votes if v["player_id"] == player["id"]), None)
        reverse["votedCount"] = sum(1 for v in votes if v["player_id"] in present)
        reverse["voterCount"] = len(voters)
        reverse["myVote"] = None if mine is None else bool(mine["vote"])
        reverse["guessAudioUrl"] = _upload_url(rnd["guess_file"])
        # the recordings are for everyone but the one being judged, until the answer is shown
        # (someone who gave up may compare the original with their own recording right away)
        if not is_imitator or phase == rg.PHASE_REVEAL or rnd["gave_up"]:
            reverse["originalUrl"] = _upload_url(rnd["original_file"])
            reverse["funnyUrl"] = _upload_url(rnd["imitation_back_file"])
        if phase == rg.PHASE_REVEAL:
            yes, no = rg.vote_counts(db, rnd)
            reverse["yesCount"] = yes
            reverse["noCount"] = no
            reverse["accepted"] = bool(rnd["guess_accepted"])
    elif phase in (rg.PHASE_GUESSING, rg.PHASE_REVEAL):
        guessers = rg.guessers_for_round(db, rnd)
        answers = db.execute("SELECT * FROM reverse_answers WHERE round_id = ?", (rnd["id"],)).fetchall()
        mine = next((a for a in answers if a["player_id"] == player["id"]), None)
        reverse["options"] = options
        reverse["guessUrl"] = _upload_url(rnd["imitation_back_file"])
        present = {g["id"] for g in guessers}
        reverse["answeredCount"] = sum(1 for a in answers if a["player_id"] in present)
        reverse["guesserCount"] = len(guessers)
        reverse["myAnswer"] = mine["option_index"] if mine else None

    if phase == rg.PHASE_REVEAL and not own:
        reverse["correctIndex"] = rnd["correct_index"]
        reverse["originalUrl"] = _upload_url(rnd["original_file"])
        reverse["imitationUrl"] = _upload_url(rnd["imitation_file"])
        reverse["funnyUrl"] = _upload_url(rnd["imitation_back_file"])
        reverse["answers"] = [
            {"playerId": a["player_id"], "optionIndex": a["option_index"], "correct": a["option_index"] == rnd["correct_index"]}
            for a in answers
        ]
    if phase == rg.PHASE_REVEAL:
        reverse["gains"] = _round_gains(db, room, rnd, answers if not own else None)
    return reverse


def _build_state(db, room, player):
    players = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND left_at IS NULL ORDER BY joined_at", (room["id"],)
    ).fetchall()
    active = [p for p in players if not p["is_display"]]
    state = {
        "room": {
            "code": room["code"],
            "status": room["status"],
            "deviceMode": room["device_mode"],
            "reverseMode": room["reverse_mode"],
            **online.room_extras(room),
            "rematch": online.rematch_info(db, room, player),
        },
        "players": add_relations(
            db, players_with_presence(players), players, player, with_games=room["visibility"] == "open"
        ),
        "me": player_public(player),
        "canStart": room["status"] == "lobby" and len(active) >= rg.MIN_PLAYERS,
        "minPlayers": rg.MIN_PLAYERS,
    }
    if player["is_host"]:
        state["pendingClaims"] = pending_claims(db, room["id"])
    state.update(results_extras(db, room))
    if room["status"] == "finished":
        state["summary"] = _build_summary(db, room)
    elif room["status"] == "playing":
        rnd = rg.get_current_round(db, room["id"])
        if rnd:
            state["reverse"] = _build_round_state(db, room, player, rnd)
    return state


@reverse_bp.route("/rooms/<code>/state", methods=["GET"])
def state(code):
    db = get_db()
    room, player, err = _auth(db, code, request.args.get("token"))
    if err:
        return err
    touch_player(db, player)
    return jsonify(_build_state(db, room, player))
