import json
import os
import uuid

from flask import Blueprint, request, jsonify, session
from werkzeug.utils import secure_filename

from . import mirage_game as mg
from .db import get_db
from . import online
from .relations import add_relations
from .rooms_common import (
    ALLOWED_AUDIO_EXT,
    UPLOAD_DIR,
    RoomError,
    create_room_and_host,
    get_player_or_404,
    gone_response,
    results_extras,
    get_room_or_404,
    pending_claims,
    player_public,
    save_fixed_size_webp,
    players_with_presence,
    touch_player,
)

mirage_bp = Blueprint("mirage", __name__, url_prefix="/api/mirage")

MAX_CLUE_AUDIO_BYTES = 2 * 1024 * 1024

# A picture suggested by a player is saved at exactly this size (5:7, like every card).
CARD_WIDTH = 750
CARD_HEIGHT = 1050
CARD_THUMB_WIDTH = 240
CARD_THUMB_HEIGHT = 336
MAX_CARD_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PENDING_PER_USER = 5
CARD_UPLOAD_EXT = {"jpg", "jpeg", "png", "webp"}


def error(message, status=400):
    return jsonify({"error": message}), status


def _room_or_404(db, code):
    room = get_room_or_404(db, code)
    if not room or room["game_type"] != "mirage":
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


@mirage_bp.route("/rooms", methods=["POST"])
def create_room():
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        room_id, code, token, player_id = create_room_and_host(
            db,
            "mirage",
            data.get("name"),
            data.get("avatarType"),
            data.get("avatarValue"),
            created_by_user_id=session.get("user_id"),
            device_id=data.get("deviceId"),
            # «сидим рядом» (одна комната, один экран) бывает только по коду
            visibility=None if data.get("oneRoom") else data.get("visibility"),
            together=bool(data.get("oneRoom")),
            max_players=data.get("maxPlayers"),
        )
    except RoomError as e:
        return error(e.message, e.status)
    mg.ensure_state(db, room_id, one_room=bool(data.get("oneRoom")))
    db.commit()
    return jsonify({"code": code, "token": token, "playerId": player_id})


def _action(code, who, fn):
    """Runs one game action for the signed-in player. `who` is "host" or None."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    room, player, err = _auth(db, code, data.get("token"))
    if err:
        return err
    if who == "host" and not player["is_host"]:
        return error("Это может сделать только хост", 403)
    if player["is_display"]:
        return error("Экран в игре не участвует", 403)
    try:
        fn(db, room, player, data)
    except mg.MirageError as e:
        return error(e.message, e.status)
    return jsonify({"ok": True})


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@mirage_bp.route("/rooms/<code>/settings", methods=["POST"])
def settings(code):
    return _action(code, "host", lambda db, room, player, data: mg.set_one_room(db, room, data.get("oneRoom")))


@mirage_bp.route("/rooms/<code>/start", methods=["POST"])
def start_game(code):
    def run(db, room, player, data):
        if room["status"] != "lobby":
            raise mg.MirageError("Игра уже началась")
        mg.start_game(db, room)

    return _action(code, "host", run)


@mirage_bp.route("/rooms/<code>/clue", methods=["POST"])
def clue(code):
    return _action(
        code, None, lambda db, room, player, data: mg.set_clue(db, room, player, _int(data.get("cardId")), data.get("text"))
    )


@mirage_bp.route("/rooms/<code>/upload-clue", methods=["POST"])
def upload_clue(code):
    db = get_db()
    room, player, err = _auth(db, code, request.form.get("token"))
    if err:
        return err
    file = request.files.get("file")
    if not file or not file.filename:
        return error("Файл не передан")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_AUDIO_EXT:
        return error("Недопустимый формат файла")
    filename = f"{uuid.uuid4().hex}.{ext}"
    dest = os.path.join(UPLOAD_DIR, secure_filename(filename))
    file.save(dest)
    if os.path.getsize(dest) > MAX_CLUE_AUDIO_BYTES:
        mg.remove_upload(filename)
        return error("Запись слишком большая")
    try:
        mg.store_clue_audio(db, room, player, filename)
    except mg.MirageError as e:
        return error(e.message, e.status)
    return jsonify({"url": f"/uploads/{filename}"})


@mirage_bp.route("/rooms/<code>/clear-clue-audio", methods=["POST"])
def clear_clue_audio(code):
    return _action(code, None, lambda db, room, player, data: mg.clear_clue_audio(db, room, player))


@mirage_bp.route("/rooms/<code>/place", methods=["POST"])
def place(code):
    return _action(code, None, lambda db, room, player, data: mg.place_card(db, room, player, _int(data.get("cardId"))))


@mirage_bp.route("/rooms/<code>/vote", methods=["POST"])
def vote(code):
    return _action(code, None, lambda db, room, player, data: mg.vote(db, room, player, _int(data.get("cardId"))))


@mirage_bp.route("/rooms/<code>/show-points", methods=["POST"])
def show_points(code):
    return _action(
        code, "host", lambda db, room, player, data: mg.show_points(db, room, _int(data.get("roundNumber")))
    )


@mirage_bp.route("/rooms/<code>/advance", methods=["POST"])
def advance(code):
    return _action(
        code, "host", lambda db, room, player, data: mg.advance(db, room, _int(data.get("roundNumber")))
    )


@mirage_bp.route("/rooms/<code>/skip", methods=["POST"])
def skip(code):
    return _action(code, "host", lambda db, room, player, data: mg.skip_lagging(db, room))


@mirage_bp.route("/rooms/<code>/end", methods=["POST"])
def end_game(code):
    def run(db, room, player, data):
        if room["status"] != "playing":
            raise mg.MirageError("Игра сейчас не идёт")
        mg.finish_game(db, room, "host")

    return _action(code, "host", run)


# ---- what a phone is shown ----


def _card_urls(db, ids):
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = db.execute(f"SELECT id, file FROM mirage_cards WHERE id IN ({marks})", ids).fetchall()
    return {r["id"]: mg.card_url(r["file"]) for r in rows}


def _build_mirage_state(db, room, player):
    st = mg.get_state(db, room["id"])
    if not st:
        return None
    rid = room["id"]
    phase = st["phase"]
    players = mg.get_active_players(db, rid)
    out = {
        "phase": phase,
        "oneRoom": bool(st["one_room"]),
        "roundNumber": st["round_number"],
        "winScore": mg.WIN_SCORE,
        "storytellerId": st["storyteller_id"],
        "isStoryteller": st["storyteller_id"] == player["id"],
        "deckLeft": mg.cards_left_in_deck(db, rid),
        "gameOver": bool(st["game_over"]),
        "clueMaxLen": mg.CLUE_MAX_LEN,
    }
    if phase == mg.PHASE_LOBBY:
        return out

    table = mg._cards_in(db, rid, "table")
    hand_ids = mg.hand_of(db, rid, player["id"])
    mine_on_table = next((r["card_id"] for r in table if r["player_id"] == player["id"]), None)
    urls = _card_urls(db, hand_ids + ([mine_on_table] if mine_on_table else []))
    out["hand"] = [{"id": cid, "url": urls[cid]} for cid in hand_ids if cid in urls]
    out["myCard"] = {"id": mine_on_table, "url": urls[mine_on_table]} if mine_on_table in urls else None

    if phase == mg.PHASE_CLUE and out["isStoryteller"] and st["clue_audio"]:
        out["clueAudioUrl"] = f"/uploads/{st['clue_audio']}"
    if phase in (mg.PHASE_PICK, mg.PHASE_VOTE, mg.PHASE_RESULT, mg.PHASE_FINISHED):
        out["clue"] = {
            "text": st["clue_text"],
            "audioUrl": f"/uploads/{st['clue_audio']}" if st["clue_audio"] else None,
        }
    if phase == mg.PHASE_PICK:
        placed = mg.placed_players(db, rid)
        out["placed"] = [
            {"playerId": p["id"], "done": p["id"] in placed} for p in players if p["id"] != st["storyteller_id"]
        ]
        # every seat at the table, the storyteller's included: who has put a card down
        out["slots"] = [{"playerId": p["id"], "done": p["id"] in placed} for p in players]
    if phase == mg.PHASE_VOTE:
        votes = mg.votes_of(db, rid, st["round_number"])
        by_card = {}
        for v in votes:
            by_card.setdefault(v["card_id"], []).append(v["voter_id"])
        my_vote = next((v["card_id"] for v in votes if v["voter_id"] == player["id"]), None)
        # who voted for which card: only the storyteller and players who already voted see it
        # (the TV screen and players still thinking get nothing until the round is over)
        see_votes = (not player["is_display"]) and (st["storyteller_id"] == player["id"] or my_vote is not None)
        urls.update(_card_urls(db, [r["card_id"] for r in table]))
        out["table"] = [
            {
                "pos": r["pos"],
                "cardId": r["card_id"],
                "url": urls[r["card_id"]],
                "mine": r["player_id"] == player["id"],
                **({"voterIds": by_card.get(r["card_id"], [])} if see_votes else {}),
            }
            for r in table
        ]
        out["myVote"] = my_vote
        voted = {v["voter_id"] for v in votes}
        out["voters"] = [{"playerId": p["id"], "done": p["id"] in voted} for p in mg.voters_of(db, rid, st)]
    if phase in (mg.PHASE_RESULT, mg.PHASE_FINISHED) and st["result_json"]:
        result = json.loads(st["result_json"])
        rurls = _card_urls(db, [c["cardId"] for c in result["cards"]])
        for c in result["cards"]:
            c["url"] = rurls.get(c["cardId"])
        out["result"] = result
    return out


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
            **online.room_extras(room),
            "rematch": online.rematch_info(db, room, player),
        },
        "players": add_relations(
            db, players_with_presence(players), players, player, with_games=room["visibility"] == "open"
        ),
        "me": player_public(player),
        "canStart": room["status"] == "lobby" and len(active) >= mg.MIN_PLAYERS,
        "minPlayers": mg.MIN_PLAYERS,
    }
    if player["is_host"]:
        state["pendingClaims"] = pending_claims(db, room["id"])
    state["mirage"] = _build_mirage_state(db, room, player)
    state.update(results_extras(db, room))
    return state


@mirage_bp.route("/rooms/<code>/state", methods=["GET"])
def state(code):
    db = get_db()
    room, player, err = _auth(db, code, request.args.get("token"))
    if err:
        return err
    touch_player(db, player)
    return jsonify(_build_state(db, room, player))


# ---- pictures suggested by players ----


def _remove_upload(name):
    if name:
        try:
            os.remove(os.path.join(UPLOAD_DIR, secure_filename(name)))
        except OSError:
            pass


@mirage_bp.route("/cards/submit", methods=["POST"])
def submit_card():
    """A signed-in player suggests a picture. It waits in «на проверке» until the admin looks at it."""
    user_id = session.get("user_id")
    if not user_id:
        return error("Предлагать картинки могут только вошедшие в аккаунт", 401)
    if request.form.get("confirmed") != "1":
        return error("Подтвердите, что картинка подходит")
    file = request.files.get("file")
    if not file or not file.filename:
        return error("Выберите картинку")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in CARD_UPLOAD_EXT:
        return error("Нужен файл JPG, PNG или WebP")
    if request.content_length and request.content_length > MAX_CARD_UPLOAD_BYTES + 100_000:
        return error("Картинка больше 10 МБ")

    db = get_db()
    waiting = db.execute(
        "SELECT COUNT(*) AS n FROM mirage_cards WHERE created_by_user_id = ? AND status = 'review'", (user_id,)
    ).fetchone()["n"]
    if waiting >= MAX_PENDING_PER_USER:
        return error(f"На проверке уже {MAX_PENDING_PER_USER} ваших картинок. Дождитесь решения или отзовите одну")

    name = f"card_{uuid.uuid4().hex}.webp"
    thumb = f"{name[:-5]}_t.webp"
    dest = os.path.join(UPLOAD_DIR, name)
    thumb_dest = os.path.join(UPLOAD_DIR, thumb)
    try:
        save_fixed_size_webp(file, dest, CARD_WIDTH, CARD_HEIGHT)
        with open(dest, "rb") as saved:
            save_fixed_size_webp(saved, thumb_dest, CARD_THUMB_WIDTH, CARD_THUMB_HEIGHT, quality=75)
    except ValueError as e:
        _remove_upload(name)
        _remove_upload(thumb)
        return error(str(e))
    cur = db.execute(
        "INSERT INTO mirage_cards (file, status, source, created_by_user_id, thumb) VALUES (?, 'review', 'user', ?, ?)",
        (f"upload:{name}", user_id, thumb),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid})


@mirage_bp.route("/my-cards")
def my_cards():
    """The pictures the signed-in player has suggested, newest first, with what became of each."""
    user_id = session.get("user_id")
    if not user_id:
        return error("Нужно войти в аккаунт", 401)
    db = get_db()
    rows = db.execute(
        """SELECT id, file, status, thumb, created_at, reviewed_at, reject_reason
           FROM mirage_cards WHERE created_by_user_id = ? ORDER BY id DESC""",
        (user_id,),
    ).fetchall()
    status_name = {"active": "approved", "review": "pending", "rejected": "rejected"}
    items = []
    for r in rows:
        url = mg.card_url(r["file"])
        items.append(
            {
                "id": r["id"],
                "type": "image",
                "status": status_name.get(r["status"], "pending"),
                "url": url,
                "thumbUrl": f"/uploads/{r['thumb']}" if r["thumb"] else url,
                "createdAt": r["created_at"],
                "reviewedAt": r["reviewed_at"],
                "rejectReason": r["reject_reason"],
            }
        )
    return jsonify({"items": items})


@mirage_bp.route("/my-cards/<int:card_id>", methods=["DELETE"])
def withdraw_card(card_id):
    """The author takes back a picture that nobody has looked at yet."""
    user_id = session.get("user_id")
    if not user_id:
        return error("Нужно войти в аккаунт", 401)
    db = get_db()
    row = db.execute(
        "SELECT * FROM mirage_cards WHERE id = ? AND created_by_user_id = ?", (card_id, user_id)
    ).fetchone()
    if not row:
        return error("Картинка не найдена", 404)
    if row["status"] != "review":
        return error("Эта картинка уже проверена, отозвать её нельзя")
    db.execute("DELETE FROM mirage_cards WHERE id = ?", (card_id,))
    db.commit()
    if row["file"].startswith("upload:"):
        _remove_upload(row["file"][len("upload:"):])
    _remove_upload(row["thumb"])
    return jsonify({"ok": True})
