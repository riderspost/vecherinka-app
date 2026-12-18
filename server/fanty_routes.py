import json
import os
import re
import threading
import uuid
from datetime import datetime

from flask import Blueprint, request, jsonify, session
from werkzeug.utils import secure_filename

from . import fanty_game as fg
from . import similarity
from . import coins
from .history import record_room
from .auth import current_user_is_tester, current_user_is_paid
from .db import get_db
from .rooms_common import (
    RoomError,
    UPLOAD_DIR,
    ALLOWED_IMAGE_EXT,
    ALLOWED_AUDIO_EXT,
    clean_str,
    get_room_or_404,
    get_player_or_404,
    gone_response,
    player_public,
    create_room_and_host,
    add_player,
    resize_and_save_image,
    delete_room_and_files,
)

fanty_bp = Blueprint("fanty", __name__, url_prefix="/api/fanty")

MAX_TEXT_LEN = 300


def error(message, status=400, **extra):
    body = {"error": message}
    body.update(extra)
    return jsonify(body), status


def _room_or_404(db, code):
    room = get_room_or_404(db, code)
    if not room or room["game_type"] != "fanty":
        return None
    return room


@fanty_bp.route("/rooms", methods=["POST"])
def create_room():
    data = request.get_json(silent=True) or {}
    device_mode = data.get("deviceMode") if data.get("deviceMode") in ("remote", "local") else "remote"
    game_mode = data.get("gameMode")
    if game_mode not in fg.GAME_MODES:
        return error("Выберите режим игры")
    location = data.get("location")
    if location not in fg.LOCATIONS:
        return error("Выберите место игры")
    categories = [c for c in (data.get("categories") or []) if c in fg.CATEGORIES]
    if not categories:
        return error("Выберите хотя бы один тип фантов")
    pick_mode = data.get("pickMode") if data.get("pickMode") in fg.PICK_MODES else "fair"
    pair_mode = data.get("pairMode") if data.get("pairMode") in fg.PAIR_MODES else "any"

    gender = data.get("gender") if data.get("gender") in ("m", "f") else None
    if game_mode == "team" and pair_mode == "mixed" and gender is None:
        return error("Выберите пол")

    db = get_db()
    if "flirt_plus" in categories and not current_user_is_paid(db):
        return error("Тип «Флирт+» доступен только в платном аккаунте", 403, needsPaid=True)
    dare_count, truth_count = fg.content_pool_sizes(db, game_mode, location, categories, pair_mode)
    if game_mode == "truth_or_dare" and dare_count == 0 and truth_count == 0:
        return error("Для этих настроек нет ни одного фанта или вопроса — измените место или категории")
    if game_mode != "truth_or_dare" and dare_count == 0:
        return error("Для этих настроек нет ни одного фанта — измените место или категории")

    try:
        room_id, code, token, player_id = create_room_and_host(
            db,
            "fanty",
            data.get("name"),
            data.get("avatarType"),
            data.get("avatarValue"),
            device_mode,
            created_by_user_id=session.get("user_id"),
            gender=gender,
        )
    except RoomError as e:
        return error(e.message, e.status)

    db.execute(
        "INSERT INTO fanty_settings (room_id, game_mode, location, categories, pick_mode, pair_mode) VALUES (?, ?, ?, ?, ?, ?)",
        (room_id, game_mode, location, json.dumps(categories), pick_mode, pair_mode),
    )
    fg.init_state(db, room_id, player_id)
    db.commit()
    return jsonify({"code": code, "token": token, "playerId": player_id})


@fanty_bp.route("/rooms/<code>/local-players", methods=["POST"])
def add_local_player(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    host = get_player_or_404(db, room["id"], data.get("token"))
    if not host or not host["is_host"]:
        return error("Только хост может добавлять локальных игроков")
    if room["device_mode"] != "local":
        return error("Добавление игроков доступно только в локальном режиме")
    if room["status"] not in ("lobby", "playing"):
        return error("Игра уже завершена")
    if room["status"] == "playing" and fg.get_state(db, room["id"])["phase"] != "ready_to_spin":
        return error("Можно добавить игрока только между раундами")

    settings = fg.get_settings(db, room["id"])
    gender = data.get("gender") if data.get("gender") in ("m", "f") else None
    if fg.gender_required(settings) and gender is None:
        return error("Выберите пол")

    try:
        _token, player_id = add_player(
            db, room, data.get("name"), data.get("avatarType"), data.get("avatarValue"), gender=gender
        )
    except RoomError as e:
        return error(e.message, e.status)
    db.commit()
    return jsonify({"ok": True, "playerId": player_id})


@fanty_bp.route("/rooms/<code>/players/<player_id>", methods=["DELETE"])
def remove_player(code, player_id):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    token = request.args.get("token") or (request.get_json(silent=True) or {}).get("token")
    host = get_player_or_404(db, room["id"], token)
    if not host or not host["is_host"]:
        return error("Только организатор может удалить игрока", 403)
    if room["status"] not in ("lobby", "playing"):
        return error("Игра уже завершена")
    if room["status"] == "playing" and fg.get_state(db, room["id"])["phase"] != "ready_to_spin":
        return error("Можно удалить игрока только между раундами")
    if player_id == host["id"]:
        return error("Нельзя удалить самого себя")

    ok, message = fg.remove_player(db, room, player_id)
    if not ok:
        return error(message)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/start", methods=["POST"])
def start_room(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может начать игру")
    if room["status"] != "lobby":
        return error("Игра уже началась")
    active = fg.get_active_players(db, room["id"])
    settings = fg.get_settings(db, room["id"])
    min_players = fg.min_players_for(settings["game_mode"])
    if len(active) < min_players:
        return error(f"Нужно минимум {min_players} игрока(ов)")
    if fg.gender_required(settings) and not fg.has_both_genders(active):
        return error("Нужен хотя бы один игрок каждого пола")
    fg.start_game(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/spin", methods=["POST"])
def spin(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    if room["status"] != "playing":
        return error("Игра не идёт")
    state = fg.get_state(db, room["id"])
    if state["phase"] != "ready_to_spin":
        return error("Сейчас нельзя крутить бутылку")
    if not fg.can_spin(room, state, player):
        return error("Сейчас не ваша очередь крутить бутылку")
    fg.spin_main(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/choose", methods=["POST"])
def choose(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    state = fg.get_state(db, room["id"])
    if state["phase"] != "awaiting_choice":
        return error("Сейчас нельзя выбирать")
    if not fg.can_act_as_picked(room, state, player):
        return error("Выбор может сделать только выпавший игрок")
    choice = data.get("choice")
    if choice not in ("truth", "action"):
        return error("Некорректный выбор")
    fg.choose_truth_or_action(db, room, choice)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/start-performance", methods=["POST"])
def start_performance(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    state = fg.get_state(db, room["id"])
    if state["phase"] != "awaiting_action":
        return error("Сейчас нельзя это начать")
    if not fg.can_act_as_picked(room, state, player):
        return error("Начать может только выполняющий фант")
    fg.start_performance(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/spin-partner", methods=["POST"])
def spin_partner(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    state = fg.get_state(db, room["id"])
    if state["phase"] != "awaiting_partner_spin":
        return error("Сейчас нельзя крутить бутылку для напарника")
    if not fg.can_act_as_picked(room, state, player):
        return error("Крутить может только выпавший игрок")
    fg.spin_partner(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/resolve", methods=["POST"])
def resolve(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может подтвердить выполнение")
    state = fg.get_state(db, room["id"])
    if state["phase"] != "awaiting_action":
        return error("Сейчас нечего засчитывать")
    counted = bool(data.get("counted"))
    photos = [clean_str(p, 200) for p in (data.get("photoFilenames") or []) if isinstance(p, str)]
    photos = [p for p in photos if p][: fg.MAX_PHOTOS]
    fg.resolve_round(db, room, counted, photos)
    return jsonify({"ok": True})


MAX_ROUND_PHOTO_DIMENSION = 1600
ROUND_PHOTO_THUMB_DIMENSION = 240


@fanty_bp.route("/rooms/<code>/upload-photo", methods=["POST"])
def upload_photo(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    file = request.files.get("file")
    if not file or not file.filename:
        return error("Файл не передан")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_IMAGE_EXT:
        return error("Недопустимый формат файла")
    base = uuid.uuid4().hex
    filename = f"{base}.{ext}"
    # Thumb filename follows a fixed "<base>_thumb.<ext>" convention — the
    # frontend derives it from the full filename by string replacement, so
    # there's no need to track it separately in the DB or the API response.
    thumb_filename = f"{base}_thumb.{ext}"
    dest = os.path.join(UPLOAD_DIR, secure_filename(filename))
    thumb_dest = os.path.join(UPLOAD_DIR, secure_filename(thumb_filename))
    resize_and_save_image(
        file, dest, MAX_ROUND_PHOTO_DIMENSION, thumb_path=thumb_dest, thumb_dimension=ROUND_PHOTO_THUMB_DIMENSION
    )
    return jsonify({"filename": filename})


MAX_RECORDING_BYTES = 12 * 1024 * 1024


def _remove_upload(filename):
    if not filename:
        return
    try:
        os.remove(os.path.join(UPLOAD_DIR, secure_filename(filename)))
    except OSError:
        pass


@fanty_bp.route("/rooms/<code>/upload-recording", methods=["POST"])
def upload_recording(code):
    # The voice recording of a timed dare. Made on the device of whoever acts
    # out the dare (the performer, or the host on a shared phone) and kept on
    # the room's state until the host resolves the round, which moves it to
    # the round. A form field `failed=1` instead of a file tells everyone the
    # microphone did not work, so the host is not left waiting for it.
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    player = get_player_or_404(db, room["id"], request.form.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    state = fg.get_state(db, room["id"])
    if room["status"] != "playing" or state["phase"] != "awaiting_action" or not state["performance_started_at"]:
        return error("Сейчас нечего записывать")
    if not fg.can_act_as_picked(room, state, player):
        return error("Записывать может только тот, кто выполняет фант")
    dare = None
    if state["current_content_type"] == "dare":
        dare = db.execute(
            "SELECT has_timer, has_recording FROM fanty_dares WHERE id = ?", (state["current_dare_id"],)
        ).fetchone()
    if not dare or not dare["has_timer"] or not dare["has_recording"]:
        return error("У этого фанта нет записи")

    if request.form.get("failed"):
        db.execute("UPDATE fanty_state SET recording_failed = 1 WHERE room_id = ?", (room["id"],))
        db.commit()
        return jsonify({"ok": True})

    file = request.files.get("file")
    if not file or not file.filename:
        return error("Файл не передан")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_AUDIO_EXT:
        return error("Недопустимый формат файла")
    filename = f"{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, secure_filename(filename))
    file.save(dest)
    if os.path.getsize(dest) > MAX_RECORDING_BYTES:
        _remove_upload(filename)
        return error("Запись слишком большая")
    _remove_upload(state["recording_filename"])
    db.execute(
        "UPDATE fanty_state SET recording_filename = ?, recording_failed = 0 WHERE room_id = ?",
        (filename, room["id"]),
    )
    db.commit()
    return jsonify({"filename": filename})


# --- Temporary testing aid: the host picks which dare comes up -------------


@fanty_bp.route("/rooms/<code>/all-dares", methods=["GET"])
def all_dares(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    player = get_player_or_404(db, room["id"], request.args.get("token"))
    if not player or not player["is_host"] or not current_user_is_tester(db):
        return error("Только тестовый пользователь", 403)
    rows = db.execute(
        "SELECT id, text, has_timer, timer_seconds, has_recording, music_filename "
        "FROM fanty_dares WHERE status = 'active' AND kind = 'solo' ORDER BY id DESC"
    ).fetchall()
    return jsonify(
        [
            {
                "id": r["id"],
                "text": r["text"],
                "timerSeconds": r["timer_seconds"] if r["has_timer"] else None,
                "hasRecording": bool(r["has_timer"] and r["has_recording"]),
                "hasMusic": bool(r["music_filename"]),
            }
            for r in rows
        ]
    )


@fanty_bp.route("/rooms/<code>/force-dare", methods=["POST"])
def force_dare(code):
    # In a game that is not played in teams: the chosen dare comes up at the
    # next draw — or replaces the one on screen, if it has not been started.
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"] or not current_user_is_tester(db):
        return error("Только тестовый пользователь", 403)
    if fg.get_settings(db, room["id"])["game_mode"] == "team":
        return error("В командной игре так нельзя")
    state = fg.get_state(db, room["id"])
    if room["status"] != "playing":
        return error("Игра не идёт")
    dare = db.execute(
        "SELECT id FROM fanty_dares WHERE id = ? AND status = 'active' AND kind = 'solo'", (data.get("dareId"),)
    ).fetchone()
    if not dare:
        return error("Такого фанта нет")
    if state["phase"] == "awaiting_action":
        if state["current_content_type"] != "dare" or state["performance_started_at"]:
            return error("Сейчас фант уже не заменить")
        db.execute("UPDATE fanty_state SET current_dare_id = ? WHERE room_id = ?", (dare["id"], room["id"]))
    else:
        db.execute("UPDATE fanty_state SET forced_dare_id = ? WHERE room_id = ?", (dare["id"], room["id"]))
    db.commit()
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/end", methods=["POST"])
def end_room(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может завершить игру")
    db.execute("UPDATE rooms SET status = 'finished', end_reason = 'host' WHERE id = ?", (room["id"],))
    db.commit()
    record_room(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/rooms/<code>/discard", methods=["POST"])
def discard_room(code):
    # Called both when the host leaves the finished-game summary screen and
    # from the persistent "Выйти из комнаты" button, at any point in the
    # game. Deletes the room (cascades to rounds/photos rows) and the
    # uploaded round-photo files themselves, so nothing from this party
    # lingers on disk once the host is done with it.
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return jsonify({"ok": True})
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может завершить игру")

    delete_room_and_files(db, room)
    return jsonify({"ok": True})


@fanty_bp.route("/dares/<int:dare_id>/like", methods=["POST"])
def like_dare(dare_id):
    db = get_db()
    if not db.execute("SELECT 1 FROM fanty_dares WHERE id = ?", (dare_id,)).fetchone():
        return error("Фант не найден", 404)
    db.execute("UPDATE fanty_dares SET likes = likes + 1 WHERE id = ?", (dare_id,))
    db.commit()
    likes = db.execute("SELECT likes FROM fanty_dares WHERE id = ?", (dare_id,)).fetchone()["likes"]
    return jsonify({"likes": likes})


@fanty_bp.route("/dares/<int:dare_id>/unlike", methods=["POST"])
def unlike_dare(dare_id):
    db = get_db()
    if not db.execute("SELECT 1 FROM fanty_dares WHERE id = ?", (dare_id,)).fetchone():
        return error("Фант не найден", 404)
    db.execute("UPDATE fanty_dares SET likes = MAX(likes - 1, 0) WHERE id = ?", (dare_id,))
    db.commit()
    likes = db.execute("SELECT likes FROM fanty_dares WHERE id = ?", (dare_id,)).fetchone()["likes"]
    return jsonify({"likes": likes})


def _build_summary(db, room):
    rounds = db.execute(
        "SELECT * FROM fanty_rounds WHERE room_id = ? ORDER BY round_number", (room["id"],)
    ).fetchall()
    players = {
        p["id"]: p for p in db.execute("SELECT * FROM players WHERE room_id = ?", (room["id"],)).fetchall()
    }

    placeholder = {"name": "?", "gender": None}

    def pname(pid):
        p = players.get(pid)
        return p["name"] if p else "?"

    result = []
    for r in rounds:
        text = None
        if r["content_type"] == "dare":
            row = db.execute("SELECT text FROM fanty_dares WHERE id = ?", (r["dare_id"],)).fetchone()
            text = row["text"] if row else None
            if text and r["partner_player_id"]:
                text = fg.format_team_text(
                    text,
                    players.get(r["picked_player_id"], placeholder),
                    players.get(r["partner_player_id"], placeholder),
                )
        elif r["content_type"] == "truth":
            row = db.execute("SELECT text FROM fanty_truths WHERE id = ?", (r["truth_id"],)).fetchone()
            text = row["text"] if row else None
        photos = db.execute(
            "SELECT filename FROM fanty_round_photos WHERE round_id = ? ORDER BY order_index", (r["id"],)
        ).fetchall()
        result.append(
            {
                "roundNumber": r["round_number"],
                "pickedName": pname(r["picked_player_id"]),
                "partnerName": pname(r["partner_player_id"]) if r["partner_player_id"] else None,
                "choice": r["choice"],
                "contentType": r["content_type"],
                "text": text,
                "counted": bool(r["counted"]),
                "photos": [f"/uploads/{p['filename']}" for p in photos],
                "recording": f"/uploads/{r['recording_filename']}" if r["recording_filename"] else None,
            }
        )
    return result


def _build_state(db, room, player):
    players = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND left_at IS NULL ORDER BY joined_at", (room["id"],)
    ).fetchall()
    active_players = [p for p in players if not p["is_display"]]
    settings = fg.get_settings(db, room["id"])
    has_min_players = len(active_players) >= fg.min_players_for(settings["game_mode"])
    needs_both_genders = fg.gender_required(settings) and not fg.has_both_genders(active_players)

    state = {
        "room": {"code": room["code"], "status": room["status"], "deviceMode": room["device_mode"]},
        "settings": {
            "gameMode": settings["game_mode"],
            "location": settings["location"],
            "categories": fg.settings_categories(settings),
            "pickMode": settings["pick_mode"],
            "pairMode": settings["pair_mode"],
        },
        "players": [player_public(p) for p in players],
        "me": player_public(player),
        "endReason": room["end_reason"],
        "canStart": room["status"] == "lobby" and has_min_players and not needs_both_genders,
        "minPlayers": fg.min_players_for(settings["game_mode"]),
        "needsBothGenders": needs_both_genders,
    }

    if room["status"] == "finished":
        state["summary"] = _build_summary(db, room)
        return state
    if room["status"] != "playing":
        return state

    fstate = fg.get_state(db, room["id"])
    players_by_id = {p["id"]: p for p in players}
    placeholder = {"name": "?", "gender": None}

    can_act = fg.can_act_as_picked(room, fstate, player)

    fanty = {
        "phase": fstate["phase"],
        "roundNumber": fstate["round_number"],
        "nextSpinnerId": fstate["next_spinner_id"],
        "canSpin": fstate["phase"] == "ready_to_spin" and fg.can_spin(room, fstate, player),
    }

    if player["is_host"] and fstate["forced_dare_id"]:
        forced = db.execute("SELECT text FROM fanty_dares WHERE id = ?", (fstate["forced_dare_id"],)).fetchone()
        fanty["forcedDareText"] = forced["text"] if forced else None

    if fstate["phase"] in ("awaiting_choice", "awaiting_partner_spin", "awaiting_action"):
        fanty["pickedPlayerId"] = fstate["current_picked_id"]
        fanty["canAct"] = can_act

    if fstate["phase"] == "awaiting_partner_spin":
        fanty["canSpinPartner"] = can_act

    if fstate["phase"] == "awaiting_action":
        fanty["partnerPlayerId"] = fstate["current_partner_id"]
        fanty["choice"] = fstate["current_choice"]
        text = None
        if fstate["current_content_type"] == "dare":
            row = db.execute(
                "SELECT text, music_filename, music_start_seconds, has_timer, timer_seconds, has_recording "
                "FROM fanty_dares WHERE id = ?",
                (fstate["current_dare_id"],),
            ).fetchone()
            text = row["text"] if row else None
            if text and fstate["current_partner_id"]:
                text = fg.format_team_text(
                    text,
                    players_by_id.get(fstate["current_picked_id"], placeholder),
                    players_by_id.get(fstate["current_partner_id"], placeholder),
                )
            fanty["musicUrl"] = f"/uploads/{row['music_filename']}" if row and row["music_filename"] else None
            fanty["musicStartSeconds"] = row["music_start_seconds"] if row else 0
            fanty["hasTimer"] = bool(row["has_timer"]) if row else False
            fanty["timerSeconds"] = row["timer_seconds"] if row else None
            fanty["performanceStartedAt"] = fstate["performance_started_at"]
            fanty["hasRecording"] = bool(row and row["has_timer"] and row["has_recording"])
            fanty["recordingUrl"] = (
                f"/uploads/{fstate['recording_filename']}" if fstate["recording_filename"] else None
            )
            fanty["recordingFailed"] = bool(fstate["recording_failed"])
            # Lets the client correct for its own clock being off from the
            # server's — the countdown compares performanceStartedAt against
            # the client's Date.now(), so any skew there directly throws off
            # the displayed seconds (e.g. a client clock running a few
            # seconds behind makes the timer start above the configured
            # value instead of at it).
            fanty["serverNow"] = datetime.utcnow().isoformat() + "Z"
        elif fstate["current_content_type"] == "truth":
            row = db.execute(
                "SELECT text FROM fanty_truths WHERE id = ?", (fstate["current_truth_id"],)
            ).fetchone()
            text = row["text"] if row else None
        fanty["contentType"] = fstate["current_content_type"]
        fanty["contentText"] = text
        fanty["contentId"] = fstate["current_dare_id"] or fstate["current_truth_id"]
        fanty["canResolve"] = bool(player["is_host"])

    state["fanty"] = fanty
    return state


@fanty_bp.route("/rooms/<code>/state", methods=["GET"])
def state(code):
    db = get_db()
    room = _room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    token = request.args.get("token")
    player = get_player_or_404(db, room["id"], token)
    if not player:
        return gone_response(db, room["id"], token) or error("Игрок не найден", 404)
    return jsonify(_build_state(db, room, player))


def _already_message(what, status):
    if status == "rejected":
        return f"{what} уже предлагали, и его отклонили"
    if status == "pending":
        return f"{what} уже предложен и ждёт проверки"
    return f"{what} уже есть в игре"


_submit_lock = threading.Lock()

SOURCE_OF_STATUS = {"active": "game", "pending": "pending", "rejected": "rejected"}


def _similar_check(db, content_type, text, user_id):
    """Looks for ideas already in the game, waiting for review, or turned down
    that are like this text. Returns {"level": "none" | "similar" | "duplicate",
    "items": [...]} with at most three items to show."""
    table = "fanty_dares" if content_type == "dare" else "fanty_truths"
    rows = db.execute(
        f"SELECT id, text, status, created_by_user_id FROM {table} WHERE status IN ('active', 'pending', 'rejected')"
    ).fetchall()
    candidates = []
    for r in rows:
        source = SOURCE_OF_STATUS[r["status"]]
        if source == "pending" and r["created_by_user_id"] == user_id:
            source = "own"
        candidates.append({"text": r["text"], "source": source})
    found = similarity.find_similar(text, candidates, limit=8)
    # A turned-down idea only matters when it is practically the same
    found = [f for f in found if f["source"] != "rejected" or f["score"] >= similarity.DUPLICATE][:3]
    if not found:
        return {"level": "none", "items": []}
    stems = set(similarity.tokens(text))
    items = [
        {
            "source": f["source"],
            "score": int(f["score"] * 100),
            "parts": similarity.marked_parts(f["text"], stems),
        }
        for f in found
    ]
    level = "duplicate" if found[0]["score"] >= similarity.DUPLICATE else "similar"
    return {"level": level, "items": items}


def _duplicate_message(content_type, source):
    what = "фант" if content_type == "dare" else "вопрос"
    if source == "game":
        return f"Такой {what} уже есть"
    if source == "own":
        return "Вы уже предлагали это"
    if source == "pending":
        return "Такую идею уже предложили, она ждёт проверки"
    return "Такую идею уже предлагали, её отклонили"


def _similarity_gate(db, content_type, text, user_id, data):
    """An error response when the idea may not be sent as it is, else None."""
    check = _similar_check(db, content_type, text, user_id)
    if check["level"] == "duplicate":
        return error(
            _duplicate_message(content_type, check["items"][0]["source"]),
            409,
            level="duplicate",
            similar=check["items"],
        )
    if check["level"] == "similar" and not data.get("confirmedSimilar"):
        return error("Есть похожие идеи", 409, level="similar", similar=check["items"])
    return None


@fanty_bp.route("/check-similar", methods=["POST"])
def check_similar():
    if not session.get("user_id"):
        return error("Нужно войти в аккаунт", 401)
    data = request.get_json(silent=True) or {}
    content_type = data.get("type")
    if content_type not in ("dare", "truth"):
        return error("Некорректный тип")
    text = clean_str(data.get("text"), MAX_TEXT_LEN)
    if not text:
        return jsonify({"level": "none", "items": []})
    check = _similar_check(get_db(), content_type, text, session.get("user_id"))
    if check["level"] == "duplicate":
        check["message"] = _duplicate_message(content_type, check["items"][0]["source"])
    return jsonify(check)


MAX_IDEA_AUDIO_BYTES = 8 * 1024 * 1024
# Music files that players attach to their suggestions are named like this, so
# that a suggestion can only point at a file made by this upload (not at some
# other upload such as a photo or somebody's recording).
IDEA_AUDIO_RE = re.compile(r"^idea_[0-9a-f]{32}\.(mp3|ogg|wav|m4a)$")


@fanty_bp.route("/upload-idea-audio", methods=["POST"])
def upload_idea_audio():
    if not session.get("user_id"):
        return error("Нужно войти в аккаунт", 401)
    file = request.files.get("file")
    if not file or not file.filename:
        return error("Файл не передан")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_AUDIO_EXT:
        return error("Нужен аудиофайл: mp3, m4a, ogg или wav")
    filename = f"idea_{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, secure_filename(filename))
    file.save(dest)
    if os.path.getsize(dest) > MAX_IDEA_AUDIO_BYTES:
        _remove_upload(filename)
        return error("Файл слишком большой (до 8 МБ)")
    return jsonify({"filename": filename, "originalName": (file.filename or "")[:200]})


@fanty_bp.route("/submit", methods=["POST"])
def submit_content():
    if not session.get("user_id"):
        return error("Предлагать свои фанты могут только зарегистрированные пользователи", 401)

    data = request.get_json(silent=True) or {}
    content_type = data.get("type")
    text = clean_str(data.get("text"), MAX_TEXT_LEN)
    if not text:
        return error("Введите текст")
    categories = [c for c in (data.get("categories") or []) if c in fg.CATEGORIES]
    if not categories:
        return error("Выберите хотя бы одну категорию")

    user_id = session.get("user_id")
    db = get_db()
    if content_type in ("dare", "truth") and coins.daily_limit_reached(db, user_id, content_type):
        limit = coins.get_setting(db, "ideas_daily_limit")
        what = "фантов" if content_type == "dare" else "вопросов"
        return error(f"На сегодня лимит: не больше {limit} {what} в сутки. Приходите завтра!", 429, limitReached=True)
    # The look for similar ideas and the saving are one step: two nearly
    # identical ideas sent at the same moment cannot both get through.
    with _submit_lock:
        return _store_submission(db, user_id, data, content_type, text, categories)


def _store_submission(db, user_id, data, content_type, text, categories):
    if content_type == "dare":
        kind = data.get("kind") if data.get("kind") in ("solo", "team") else "solo"
        locations = [loc for loc in (data.get("locations") or []) if loc in fg.LOCATIONS]
        if not locations:
            return error("Выберите хотя бы одно место")
        same = db.execute("SELECT status FROM fanty_dares WHERE text = ?", (text,)).fetchone()
        if same:
            return error(_already_message("Такой фант", same["status"]))
        blocked = _similarity_gate(db, "dare", text, user_id, data)
        if blocked:
            return blocked

        # Timer, voice recording and music are all optional extras of a dare.
        # Recording and music ride on the timer, so they need one.
        has_timer = bool(data.get("hasTimer"))
        try:
            timer_seconds = int(data.get("timerSeconds") or 60)
        except (TypeError, ValueError):
            timer_seconds = 60
        timer_seconds = max(10, min(300, timer_seconds))
        has_recording = has_timer and bool(data.get("hasRecording"))
        music_filename = None
        music_original_name = None
        if has_timer and data.get("musicFilename"):
            candidate = str(data.get("musicFilename"))
            if not IDEA_AUDIO_RE.match(candidate) or not os.path.isfile(
                os.path.join(UPLOAD_DIR, secure_filename(candidate))
            ):
                return error("Музыка не загрузилась, добавьте файл ещё раз")
            music_filename = candidate
            music_original_name = clean_str(data.get("musicOriginalName"), 200) or None

        cur = db.execute(
            """INSERT INTO fanty_dares (text, kind, status, created_by_user_id, has_timer, timer_seconds,
               has_recording, music_filename, music_original_name)
               VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?)""",
            (
                text,
                kind,
                user_id,
                int(has_timer),
                timer_seconds,
                int(has_recording),
                music_filename,
                music_original_name,
            ),
        )
        dare_id = cur.lastrowid
        db.executemany(
            "INSERT OR IGNORE INTO fanty_dare_categories (dare_id, category) VALUES (?, ?)",
            [(dare_id, c) for c in categories],
        )
        db.executemany(
            "INSERT OR IGNORE INTO fanty_dare_locations (dare_id, location) VALUES (?, ?)",
            [(dare_id, loc) for loc in locations],
        )
    elif content_type == "truth":
        same = db.execute("SELECT status FROM fanty_truths WHERE text = ?", (text,)).fetchone()
        if same:
            return error(_already_message("Такой вопрос", same["status"]))
        blocked = _similarity_gate(db, "truth", text, user_id, data)
        if blocked:
            return blocked
        cur = db.execute(
            "INSERT INTO fanty_truths (text, status, created_by_user_id) VALUES (?, 'pending', ?)",
            (text, user_id),
        )
        truth_id = cur.lastrowid
        db.executemany(
            "INSERT OR IGNORE INTO fanty_truth_categories (truth_id, category) VALUES (?, ?)",
            [(truth_id, c) for c in categories],
        )
    else:
        return error("Некорректный тип")

    db.commit()
    return jsonify({"ok": True})


@fanty_bp.route("/my-submissions")
def my_submissions():
    """Everything the signed-in user has suggested, newest first, with what became of it."""
    user_id = session.get("user_id")
    if not user_id:
        return error("Предлагать свои фанты могут только зарегистрированные пользователи", 401)

    db = get_db()
    dares = db.execute(
        """SELECT d.id, d.text, d.kind, d.status, d.created_at, d.reviewed_at, d.reject_reason, d.likes,
                  d.has_timer, d.timer_seconds, d.has_recording, d.music_filename,
                  (SELECT COUNT(*) FROM fanty_rounds fr WHERE fr.dare_id = d.id) AS plays
           FROM fanty_dares d WHERE d.created_by_user_id = ?""",
        (user_id,),
    ).fetchall()
    truths = db.execute(
        """SELECT t.id, t.text, t.status, t.created_at, t.reviewed_at, t.reject_reason, t.likes,
                  (SELECT COUNT(*) FROM fanty_rounds fr WHERE fr.truth_id = t.id) AS plays
           FROM fanty_truths t WHERE t.created_by_user_id = ?""",
        (user_id,),
    ).fetchall()

    earned = {
        (c["source_type"], c["source_id"]): c["delta"]
        for c in db.execute("SELECT source_type, source_id, delta FROM coin_ledger WHERE user_id = ?", (user_id,)).fetchall()
    }

    def item(kind, r):
        status = {"active": "approved", "pending": "pending", "rejected": "rejected"}.get(r["status"], "pending")
        out = {
            "id": r["id"],
            "type": kind,
            "text": r["text"],
            "status": status,
            "createdAt": r["created_at"],
            "reviewedAt": r["reviewed_at"],
            "rejectReason": r["reject_reason"],
        }
        if kind == "dare":
            out["kind"] = r["kind"]
            out["hasTimer"] = bool(r["has_timer"])
            out["timerSeconds"] = r["timer_seconds"] if r["has_timer"] else None
            out["hasRecording"] = bool(r["has_timer"] and r["has_recording"])
            out["hasMusic"] = bool(r["music_filename"])
        if status == "approved":
            out["likes"] = r["likes"]
            out["plays"] = r["plays"]
            out["coins"] = earned.get((kind, str(r["id"])), 0)
        else:
            out["reward"] = coins.reward_for(db, kind)
        return out

    items = [item("dare", r) for r in dares] + [item("truth", r) for r in truths]
    items.sort(key=lambda i: i["createdAt"], reverse=True)
    counts = {s: sum(1 for i in items if i["status"] == s) for s in ("pending", "approved", "rejected")}
    return jsonify({"approvedCount": counts["approved"], "counts": counts, "items": items})


@fanty_bp.route("/my-submissions/<kind>/<int:item_id>", methods=["DELETE"])
def withdraw_submission(kind, item_id):
    """The author takes back a suggestion that has not been reviewed yet."""
    user_id = session.get("user_id")
    if not user_id:
        return error("Нужно войти в аккаунт", 401)
    table = {"dare": "fanty_dares", "truth": "fanty_truths"}.get(kind)
    if not table:
        return error("Некорректный тип")
    db = get_db()
    row = db.execute(f"SELECT * FROM {table} WHERE id = ? AND created_by_user_id = ?", (item_id, user_id)).fetchone()
    if not row:
        return error("Предложение не найдено", 404)
    if row["status"] != "pending":
        return error("Это предложение уже проверено, отозвать его нельзя")
    db.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
    db.commit()
    if kind == "dare" and row["music_filename"] and IDEA_AUDIO_RE.match(row["music_filename"]):
        _remove_upload(row["music_filename"])
    return jsonify({"ok": True})
