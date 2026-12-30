import html
import os
import posixpath
import re
import uuid
from datetime import timedelta

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import safe_join
from werkzeug.utils import secure_filename

from . import game
from . import fanty_game as fg
from .db import get_db, close_db, init_db, register_app
from .mailer import send_email
from .seed_data import seed_prompts
from .admin import admin_bp
from .auth import auth_bp
from .coins import coins_bp
from .friends import friends_bp
from .push import push_bp
from .fanty_routes import fanty_bp
from .fanty_seed import seed_fanty_content
from .reverse_routes import reverse_bp
from .hat_routes import hat_bp
from .mirage_routes import mirage_bp
from .mirage_seed import seed_mirage_cards
from . import mirage_game as mg
from . import hat_game as hg
from .seats import seats_bp
from .active_game import active_bp
from .relations import relations_bp, add_relations
from . import online
from .online import online_bp
from .history import history_bp, record_room
from .moderation import moderation_bp, cleanup_if_due
from .moderation_admin import mod_admin_bp
from .reverse_seed import seed_reverse_blocks
from .rooms_common import (
    BASE_DIR,
    UPLOAD_DIR,
    ALLOWED_IMAGE_EXT,
    MAX_NAME_LEN,
    RoomError,
    gen_id,
    clean_str,
    get_room_or_404,
    get_player_or_404,
    gone_response,
    results_extras,
    set_end_reason,
    player_public,
    players_with_presence,
    pending_claims,
    touch_player,
    validate_avatar,
    create_room_and_host,
    add_player,
    device_already_in_room,
    taken_emojis_for_room,
    resize_and_save_image,
    delete_room_and_files,
)

MAX_ANSWER_LEN = 300
SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "riderspost@gmail.com")
MAX_CONTACT_MESSAGE_LEN = 5000
CONTACT_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = Flask(__name__, static_folder=None)
register_app(app)
app.register_blueprint(admin_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(coins_bp)
app.register_blueprint(friends_bp)
app.register_blueprint(push_bp)
app.register_blueprint(fanty_bp)
app.register_blueprint(reverse_bp)
app.register_blueprint(hat_bp)
app.register_blueprint(mirage_bp)
app.register_blueprint(seats_bp)
app.register_blueprint(active_bp)
app.register_blueprint(relations_bp)
app.register_blueprint(online_bp)
app.register_blueprint(history_bp)
app.register_blueprint(moderation_bp)
app.register_blueprint(mod_admin_bp)


def _load_secret_key():
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    secret_path = os.path.join(BASE_DIR, ".flask_secret")
    if os.path.exists(secret_path):
        with open(secret_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    key = uuid.uuid4().hex + uuid.uuid4().hex
    with open(secret_path, "w", encoding="utf-8") as f:
        f.write(key)
    return key


app.secret_key = _load_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

with app.app_context():
    init_db()
    _db = get_db()
    seed_prompts(_db)
    seed_fanty_content(_db)
    seed_reverse_blocks(_db)
    seed_mirage_cards(_db)
    close_db()


def error(message, status=400):
    return jsonify({"error": message}), status


ABANDONED_ROOM_CUTOFF = "-1 hour"
# A finished game has nothing left to do: its room closes when the host leaves
# the results, and otherwise soon after the last player stopped looking.
FINISHED_ROOM_CUTOFF = "-5 minutes"


def _sweep_abandoned_rooms(db):
    # A room nobody's touched in over an hour — no state poll, no action —
    # is abandoned, whether that's mid-game or sitting unclaimed on its own
    # finished-results screen. Delete it outright, the same as the host's
    # own "На главную" button would (round history + fanty photos
    # included) — we're not keeping game history around right now (see
    # delete_room_and_files and the manual /discard endpoints), just not
    # relying on every host to explicitly close the loop. The storage
    # itself (fanty_rounds, round_prompts, submissions, votes, photos
    # tables) stays fully intact for when game-history viewing is worth
    # building — this only ever removes *rows*, never the schema. Rooms
    # still in the lobby go the same way: every open page polls the room,
    # which counts as activity, so an hour of silence means nobody is there.
    stale_rooms = db.execute(
        """SELECT * FROM rooms
           WHERE (status NOT IN ('finished', 'final_results') AND last_active_at < datetime('now', ?))
              OR (status IN ('finished', 'final_results') AND last_active_at < datetime('now', ?))""",
        (ABANDONED_ROOM_CUTOFF, FINISHED_ROOM_CUTOFF),
    ).fetchall()
    for room in stale_rooms:
        delete_room_and_files(db, room)


@app.before_request
def _sweep_before_request():
    if request.path.startswith("/api") or request.path.startswith("/admin/api"):
        _sweep_abandoned_rooms(get_db())
        cleanup_if_due(get_db())


@app.route("/api/contact", methods=["POST"])
def contact_developer():
    data = request.get_json(silent=True) or {}
    contact_email = (data.get("email") or "").strip()
    message = (data.get("message") or "").strip()

    if not CONTACT_EMAIL_RE.match(contact_email):
        return error("Введите корректный email")
    if not message:
        return error("Введите сообщение")
    if len(message) > MAX_CONTACT_MESSAGE_LEN:
        return error(f"Слишком длинное сообщение (макс. {MAX_CONTACT_MESSAGE_LEN} символов)")

    subject = f"PLYNGER: сообщение от {contact_email}"
    body_html = (
        f"<p>Email отправителя: {html.escape(contact_email)}</p>"
        f"<p>{html.escape(message).replace(chr(10), '<br>')}</p>"
    )
    sent = send_email(SUPPORT_EMAIL, subject, body_html, reply_to=contact_email)
    if not sent:
        return error("Не удалось отправить сообщение, попробуйте позже", 502)
    return jsonify({"ok": True})


MAX_AVATAR_DIMENSION = 256


@app.route("/api/upload-avatar", methods=["POST"])
def upload_avatar():
    file = request.files.get("file")
    if not file or not file.filename:
        return error("Файл не передан")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_IMAGE_EXT:
        return error("Недопустимый формат файла")
    filename = f"{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, secure_filename(filename))
    resize_and_save_image(file, dest, MAX_AVATAR_DIMENSION)
    return jsonify({"filename": filename})


@app.route("/api/rooms", methods=["POST"])
def create_room():
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        _room_id, code, token, player_id = create_room_and_host(
            db,
            "sentence",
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
    db.commit()
    return jsonify({"code": code, "token": token, "playerId": player_id})


@app.route("/api/my-rooms")
def my_rooms():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify([])
    db = get_db()
    rows = db.execute(
        """SELECT r.code AS code, r.game_type AS gameType, r.status AS status,
                  MAX(p.is_host) AS isHost,
                  (SELECT COUNT(*) FROM players q
                    WHERE q.room_id = r.id AND q.is_display = 0 AND q.left_at IS NULL) AS playerCount
           FROM players p
           JOIN rooms r ON r.id = p.room_id
           WHERE p.user_id = ? AND p.is_display = 0 AND p.left_at IS NULL
             AND r.status NOT IN ('finished', 'final_results')
           GROUP BY r.id
           ORDER BY r.created_at DESC""",
        (user_id,),
    ).fetchall()
    rooms = [dict(r) for r in rows]
    for r in rooms:
        r["isHost"] = bool(r["isHost"])
    return jsonify(rooms)


@app.route("/api/rooms/<code>/resume", methods=["POST"])
def resume_room(code):
    user_id = session.get("user_id")
    if not user_id:
        return error("Нужно войти в аккаунт", 401)
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    player = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND user_id = ? AND is_display = 0 AND left_at IS NULL"
        " ORDER BY is_host DESC",
        (room["id"], user_id),
    ).fetchone()
    if not player:
        return error("Вы не участвуете в этой игре", 404)
    return jsonify({"token": player["token"], "playerId": player["id"]})


def _room_created_by_tester(db, room):
    if not room["created_by_user_id"]:
        return False
    owner = db.execute("SELECT is_tester FROM users WHERE id = ?", (room["created_by_user_id"],)).fetchone()
    return bool(owner and owner["is_tester"])


@app.route("/api/rooms/<code>/taken-emojis", methods=["GET"])
def taken_emojis(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    result = {
        "taken": taken_emojis_for_room(db, room["id"]),
        "gameType": room["game_type"],
        "status": room["status"],
        "deviceMode": room["device_mode"],
    }
    if room["game_type"] == "fanty":
        settings = fg.get_settings(db, room["id"])
        result["requireGender"] = fg.gender_required(settings)
    return jsonify(result)


@app.route("/api/rooms/<code>/join", methods=["POST"])
def join_room(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)

    data = request.get_json(silent=True) or {}
    is_display = bool(data.get("isDisplay"))
    # Fanty specifically allows a new friend to join while a round is
    # already in progress — the sentence game's round/submission flow isn't
    # built for that, so it still stays lobby-only.
    mid_game_allowed = room["game_type"] == "fanty" and room["status"] == "playing"
    if not is_display and room["status"] != "lobby" and not mid_game_allowed:
        return error("Игра уже началась, подключиться нельзя")
    if not is_display and room["device_mode"] == "local":
        return error("В этой игре играют с одного телефона: попросите ведущего добавить вас")

    device_id = data.get("deviceId")
    # A "test tab" (extra player on the same device, see src/devTools.js) is
    # only for the testing account's own rooms.
    if (
        not is_display
        and isinstance(device_id, str)
        and device_id.startswith("test-")
        and not _room_created_by_tester(db, room)
    ):
        return error("Тестовые игроки недоступны", 403)
    # Fanty's local mode deliberately puts several players on one device —
    # that's the whole point of it. The sentence and reverse games have no
    # such mode, so for them one browser only ever gets one seat per room.
    if (
        not is_display
        and room["game_type"] in ("sentence", "reverse", "hat", "mirage")
        and device_already_in_room(db, room["id"], device_id)
    ):
        return error("С этого устройства уже есть игрок в этой игре")

    if not is_display and room["game_type"] == "hat":
        seated = db.execute(
            "SELECT COUNT(*) AS c FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL", (room["id"],)
        ).fetchone()["c"]
        if seated >= hg.MAX_PLAYERS:
            return error(f"В игре уже {hg.MAX_PLAYERS} игроков — это максимум для «Шляпы»")

    try:
        online.check_join(db, room, session.get("user_id"), is_display)
    except RoomError as e:
        return error(e.message, e.status)

    gender = None
    if not is_display and room["game_type"] == "fanty":
        settings = fg.get_settings(db, room["id"])
        gender = data.get("gender") if data.get("gender") in ("m", "f") else None
        if fg.gender_required(settings) and gender is None:
            return error("Выберите пол")

    try:
        token, player_id = add_player(
            db,
            room,
            data.get("name"),
            data.get("avatarType"),
            data.get("avatarValue"),
            is_display,
            gender=gender,
            user_id=session.get("user_id"),
            device_id=device_id,
        )
    except RoomError as e:
        return error(e.message, e.status)
    db.commit()
    return jsonify({"code": room["code"], "token": token, "playerId": player_id})


def _build_state(db, room, player):
    game.tick(db, room)
    room = db.execute("SELECT * FROM rooms WHERE id = ?", (room["id"],)).fetchone()
    players = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND left_at IS NULL ORDER BY joined_at", (room["id"],)
    ).fetchall()
    active_count = sum(1 for p in players if not p["is_display"])

    state = {
        "room": {
            "code": room["code"],
            "status": room["status"],
            "currentRound": room["current_round"],
            "totalRounds": game.TOTAL_ROUNDS,
            **online.room_extras(room),
            "rematch": online.rematch_info(db, room, player),
        },
        "players": add_relations(
            db, players_with_presence(players), players, player, with_games=room["visibility"] == "open"
        ),
        "me": player_public(player),
        "canStart": room["status"] == "lobby" and active_count >= game.MIN_PLAYERS,
        "minPlayers": game.MIN_PLAYERS,
    }
    state.update(results_extras(db, room))
    if player["is_host"]:
        state["pendingClaims"] = pending_claims(db, room["id"])

    if room["status"] == "answering":
        active_players = game.get_active_players(db, room["id"])
        players_breakdown = []
        total_answered = 0
        total_needed = 0
        for p in active_players:
            rows = game.player_round_prompts(db, room["id"], room["current_round"], p["id"])
            answered_count = sum(1 for r in rows if r["answered"])
            players_breakdown.append(
                {
                    "playerId": p["id"],
                    "name": p["name"],
                    "avatarType": p["avatar_type"],
                    "avatarValue": p["avatar_value"],
                    "answered": answered_count,
                    "total": len(rows),
                }
            )
            total_answered += answered_count
            total_needed += len(rows)
        if player["is_display"]:
            state["answering"] = {
                "answered": total_answered,
                "total": total_needed,
                "players": players_breakdown,
            }
        else:
            rows = game.player_round_prompts(db, room["id"], room["current_round"], player["id"])
            remaining = [r for r in rows if not r["answered"]]
            current = remaining[0] if remaining else None
            state["answering"] = {
                "currentPrompt": (
                    {"id": current["id"], "text": current["prompt_text"]} if current else None
                ),
                "answeredCount": len(rows) - len(remaining),
                "totalCount": len(rows),
                "waiting": current is None,
                # who is still writing: only names, avatars and counts, never the answers
                "players": players_breakdown,
                "myId": player["id"],
            }

    elif room["status"] == "voting":
        rp, total = game.current_voting_round_prompt(db, room)
        if rp is not None:
            prompt_text = db.execute(
                "SELECT text FROM prompts WHERE id = ?", (rp["prompt_id"],)
            ).fetchone()["text"]
            eligible = game.eligible_voter_ids(db, room["id"], rp["group_id"])
            i_can_vote = player["id"] in eligible and not player["is_display"]
            already_voted = bool(
                db.execute(
                    "SELECT 1 FROM votes WHERE round_prompt_id = ? AND voter_player_id = ?",
                    (rp["id"], player["id"]),
                ).fetchone()
            )
            submissions = db.execute(
                """SELECT s.id, s.answer_text,
                          (SELECT COUNT(*) FROM votes v WHERE v.submission_id = s.id) AS votes_count
                   FROM submissions s WHERE s.round_prompt_id = ? ORDER BY s.id""",
                (rp["id"],),
            ).fetchall()
            state["voting"] = {
                "index": room["voting_index"] + 1,
                "total": total,
                "promptText": prompt_text,
                "submissions": [
                    {"id": s["id"], "text": s["answer_text"], "votesCount": s["votes_count"]}
                    for s in submissions
                ],
                "iCanVote": i_can_vote,
                "alreadyVoted": already_voted,
            }

    elif room["status"] == "voting_results":
        rp, total = game.current_voting_round_prompt(db, room)
        if rp is not None:
            prompt_text = db.execute(
                "SELECT text FROM prompts WHERE id = ?", (rp["prompt_id"],)
            ).fetchone()["text"]
            submissions = db.execute(
                "SELECT id, answer_text, points FROM submissions WHERE round_prompt_id = ? ORDER BY points DESC",
                (rp["id"],),
            ).fetchall()
            state["votingResults"] = {
                "index": room["voting_index"] + 1,
                "total": total,
                "promptText": prompt_text,
                "submissions": [
                    {"id": s["id"], "text": s["answer_text"], "points": s["points"]}
                    for s in submissions
                ],
            }

    elif room["status"] == "round_results":
        rows = db.execute(
            """SELECT p.id AS player_id, p.name, p.avatar_type, p.avatar_value, p.left_at,
                      COALESCE(SUM(s.points), 0) AS round_points
               FROM players p
               LEFT JOIN submissions s ON s.player_id = p.id
                   AND s.round_prompt_id IN (
                       SELECT id FROM round_prompts WHERE room_id = ? AND round_number = ?
                   )
               WHERE p.room_id = ? AND p.is_display = 0 AND (p.left_at IS NULL OR p.left_in_game = 1)
               GROUP BY p.id
               ORDER BY round_points DESC""",
            (room["id"], room["current_round"], room["id"]),
        ).fetchall()
        state["roundResults"] = {
            "roundNumber": room["current_round"],
            "roundScores": [
                {
                    "playerId": r["player_id"],
                    "name": r["name"],
                    "avatarType": r["avatar_type"],
                    "avatarValue": r["avatar_value"],
                    "points": r["round_points"],
                    "left": r["left_at"] is not None,
                }
                for r in rows
            ],
        }

    elif room["status"] == "overall_results":
        leaderboard = db.execute(
            """SELECT id, name, avatar_type, avatar_value, total_score, left_at FROM players
               WHERE room_id = ? AND is_display = 0 AND (left_at IS NULL OR left_in_game = 1)
               ORDER BY total_score DESC""",
            (room["id"],),
        ).fetchall()
        state["overallResults"] = {
            "roundNumber": room["current_round"],
            "leaderboard": [
                {
                    "playerId": r["id"],
                    "name": r["name"],
                    "avatarType": r["avatar_type"],
                    "avatarValue": r["avatar_value"],
                    "totalScore": r["total_score"],
                    "left": r["left_at"] is not None,
                }
                for r in leaderboard
            ],
        }

    elif room["status"] == "final_results":
        leaderboard = db.execute(
            """SELECT id, name, avatar_type, avatar_value, total_score, left_at FROM players
               WHERE room_id = ? AND is_display = 0 AND (left_at IS NULL OR left_in_game = 1)
               ORDER BY total_score DESC""",
            (room["id"],),
        ).fetchall()
        state["finalResults"] = {
            "leaderboard": [
                {
                    "playerId": r["id"],
                    "name": r["name"],
                    "avatarType": r["avatar_type"],
                    "avatarValue": r["avatar_value"],
                    "totalScore": r["total_score"],
                    "left": r["left_at"] is not None,
                }
                for r in leaderboard
            ],
        }

    return state


@app.route("/api/rooms/<code>/state", methods=["GET"])
def room_state(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    token = request.args.get("token")
    player = get_player_or_404(db, room["id"], token)
    if not player:
        return gone_response(db, room["id"], token) or error("Игрок не найден", 404)
    touch_player(db, player)
    return jsonify(_build_state(db, room, player))


@app.route("/api/rooms/<code>/start", methods=["POST"])
def start_game(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    if not player["is_host"]:
        return error("Только хост может начать игру")
    if room["status"] != "lobby":
        return error("Игра уже началась")
    active = game.get_active_players(db, room["id"])
    if len(active) < game.MIN_PLAYERS:
        return error(f"Нужно минимум {game.MIN_PLAYERS} игрока(ов)")
    game.start_round(db, room, 1)
    return jsonify({"ok": True})


@app.route("/api/rooms/<code>/next", methods=["POST"])
def advance_room(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    if not player["is_host"]:
        return error("Только хост может продолжить игру")

    if room["status"] == "voting_results":
        game.advance_after_voting_results(db, room)
    elif room["status"] == "round_results":
        game.advance_after_round_results(db, room)
    elif room["status"] == "overall_results":
        game.advance_after_overall_results(db, room)
    else:
        return error("Сейчас нет действия «далее»")
    return jsonify({"ok": True})


@app.route("/api/rooms/<code>/end", methods=["POST"])
def end_room(code):
    """The host ends the game for everybody: all of them see the results of what was played."""
    db = get_db()
    room = get_room_or_404(db, code)
    if not room or room["game_type"] != "sentence":
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может завершить игру", 403)
    if room["status"] in ("lobby", "final_results"):
        return error("Игра сейчас не идёт")
    db.execute("UPDATE rooms SET status = 'final_results', end_reason = 'host' WHERE id = ?", (room["id"],))
    db.commit()
    record_room(db, room)
    return jsonify({"ok": True})


@app.route("/api/rooms/<code>/discard", methods=["POST"])
def discard_room(code):
    # Called both when the host leaves the final-results screen and from
    # the persistent "Выйти из комнаты" button, at any point in the game.
    # Players can join from their own devices in this game, so only the
    # host's own exit counts as "we're done" — a non-host leaving shouldn't
    # yank the room away from everyone else still in it.
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return jsonify({"ok": True})
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player or not player["is_host"]:
        return error("Только хост может завершить игру")

    delete_room_and_files(db, room)
    return jsonify({"ok": True})


@app.route("/api/rooms/<code>/submit", methods=["POST"])
def submit_answer(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    if room["status"] != "answering":
        return error("Сейчас не время отвечать")

    round_prompt_id = data.get("roundPromptId")
    answer_text = clean_str(data.get("answerText"), MAX_ANSWER_LEN)
    if not answer_text:
        return error("Введите ответ")

    rp = db.execute(
        "SELECT * FROM round_prompts WHERE id = ? AND room_id = ? AND round_number = ?",
        (round_prompt_id, room["id"], room["current_round"]),
    ).fetchone()
    if not rp:
        return error("Задание не найдено", 404)
    group_id = game.player_group_id(db, room["id"], room["current_round"], player["id"])
    if group_id != rp["group_id"]:
        return error("Это задание не для вас")
    existing = db.execute(
        "SELECT 1 FROM submissions WHERE round_prompt_id = ? AND player_id = ?",
        (rp["id"], player["id"]),
    ).fetchone()
    if existing:
        return error("Вы уже ответили на это задание")

    db.execute(
        "INSERT INTO submissions (id, round_prompt_id, player_id, answer_text) VALUES (?, ?, ?, ?)",
        (gen_id(), rp["id"], player["id"], answer_text),
    )
    db.commit()
    game.tick(db, room)
    return jsonify({"ok": True})


@app.route("/api/rooms/<code>/vote", methods=["POST"])
def submit_vote(code):
    db = get_db()
    room = get_room_or_404(db, code)
    if not room:
        return error("Игра не найдена", 404)
    data = request.get_json(silent=True) or {}
    player = get_player_or_404(db, room["id"], data.get("token"))
    if not player:
        return error("Игрок не найден", 404)
    if room["status"] != "voting":
        return error("Сейчас не время голосовать")

    submission_id = data.get("submissionId")
    rp, _total = game.current_voting_round_prompt(db, room)
    if rp is None:
        return error("Голосование завершено")
    submission = db.execute(
        "SELECT * FROM submissions WHERE id = ? AND round_prompt_id = ?",
        (submission_id, rp["id"]),
    ).fetchone()
    if not submission:
        return error("Вариант не найден", 404)
    eligible = game.eligible_voter_ids(db, room["id"], rp["group_id"])
    if player["id"] not in eligible:
        return error("Вы не можете голосовать за это задание")
    existing = db.execute(
        "SELECT 1 FROM votes WHERE round_prompt_id = ? AND voter_player_id = ?",
        (rp["id"], player["id"]),
    ).fetchone()
    if existing:
        return error("Вы уже проголосовали")

    db.execute(
        "INSERT INTO votes (id, round_prompt_id, submission_id, voter_player_id) VALUES (?, ?, ?, ?)",
        (gen_id(), rp["id"], submission_id, player["id"]),
    )
    db.commit()
    game.tick(db, room)
    return jsonify({"ok": True})


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    # Имена картинок уникальные (аватарки, карты), поэтому их можно держать в кеше браузера:
    # иначе при каждой перерисовке списка аватарка запрашивается заново и мигает.
    is_image = filename.lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp", "gif")
    return send_from_directory(UPLOAD_DIR, filename, max_age=86400 if is_image else None)


STATIC_ROOT = BASE_DIR


@app.route("/")
@app.route("/r/<path:_rest>")
def spa(_rest=None):
    return send_from_directory(STATIC_ROOT, "index.html")


# Only the website itself is served from the project folder. Everything else
# that lives next to it (.env, the database, .git, the server code...) is not
# the browser's business, so it answers 404 instead of being sent.
PUBLIC_ROOT_FILES = {"index.html", "manifest.json", "sw.js", "styles.css"}
PUBLIC_DIRS = ("src/", "icons/", "cards/")


def is_public_asset(path):
    clean = posixpath.normpath(path)
    if clean in PUBLIC_ROOT_FILES:
        return True
    in_public_dir = clean.startswith(PUBLIC_DIRS)
    hidden_part = any(part.startswith(".") for part in clean.split("/"))
    return in_public_dir and not hidden_part


@app.route("/<path:filename>")
def static_files(filename):
    if is_public_asset(filename):
        full_path = safe_join(STATIC_ROOT, filename)
        if full_path and os.path.isfile(full_path):
            return send_from_directory(STATIC_ROOT, filename)
    elif os.path.exists(os.path.join(STATIC_ROOT, filename)):
        return jsonify({"error": "Not found"}), 404
    # Unknown paths are front-end routes: the single-page app handles them.
    return send_from_directory(STATIC_ROOT, "index.html")


if __name__ == "__main__":
    app.run(debug=True, port=5001)
