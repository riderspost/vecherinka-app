import io
import os
import random
import time
import uuid

from flask import jsonify
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

from .history import record_room

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
ALLOWED_AUDIO_EXT = {"mp3", "ogg", "wav", "m4a"}
MAX_NAME_LEN = 20
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no O/0/I/1
JPEG_QUALITY = 85

os.makedirs(UPLOAD_DIR, exist_ok=True)


def _save_pillow_image(img, path, ext):
    if ext in ("jpg", "jpeg"):
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(path, "JPEG", quality=JPEG_QUALITY, optimize=True)
    elif ext == "webp":
        img.save(path, "WEBP", quality=JPEG_QUALITY)
    else:
        img.save(path, "PNG", optimize=True)


def resize_and_save_image(file_storage, dest_path, max_dimension, thumb_path=None, thumb_dimension=240):
    """Downscales an uploaded image to fit within max_dimension on its
    longest side before saving, and optionally writes a second, much
    smaller copy to thumb_path for use in grids/lists.

    Phone cameras routinely produce multi-megapixel, multi-MB photos, and
    the upload endpoints used to just save those verbatim — even for a
    22px avatar circle. Decoding and repainting a full-resolution bitmap
    at a tiny display size on every unrelated repaint is expensive enough
    that it showed up as a visible flicker on iOS Safari. Falls back to
    saving the raw bytes untouched (for both files) if Pillow can't
    process the file (e.g. an unusual format) rather than failing the
    upload outright.
    """
    raw = file_storage.read()
    ext = dest_path.rsplit(".", 1)[-1].lower()

    if ext == "gif":
        # A naive Pillow re-save only keeps the first frame of an animated
        # GIF. GIFs aren't what phone cameras produce anyway, so the
        # oversized-image problem this function exists for doesn't apply.
        with open(dest_path, "wb") as f:
            f.write(raw)
        if thumb_path:
            with open(thumb_path, "wb") as f:
                f.write(raw)
        return

    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)  # re-saving drops orientation EXIF otherwise

        full_img = img.copy()
        full_img.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
        _save_pillow_image(full_img, dest_path, ext)

        if thumb_path:
            thumb_img = img.copy()
            thumb_img.thumbnail((thumb_dimension, thumb_dimension), Image.LANCZOS)
            _save_pillow_image(thumb_img, thumb_path, thumb_path.rsplit(".", 1)[-1].lower())
    except Exception:
        with open(dest_path, "wb") as f:
            f.write(raw)
        if thumb_path:
            with open(thumb_path, "wb") as f:
                f.write(raw)


def save_fixed_size_webp(file_storage, dest_path, width, height, quality=85):
    """Saves an uploaded picture as a WebP of exactly width x height.

    The picture is expected to have the same proportions already (the app
    cuts it to the frame the player chose). If it does not, the middle of it
    is taken, so every card is the same shape. Raises ValueError when the
    file is not a picture. Metadata (camera, place) is not kept.
    """
    raw = file_storage.read()
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        img.load()
    except Exception as e:
        raise ValueError("Не удалось открыть картинку") from e
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "transparency" in img.info or img.mode in ("LA", "P") else "RGB")
    if img.mode == "RGBA":
        flat = Image.new("RGB", img.size, (255, 255, 255))
        flat.paste(img, mask=img.getchannel("A"))
        img = flat
    img = ImageOps.fit(img, (width, height), Image.LANCZOS, centering=(0.5, 0.5))
    img.save(dest_path, "WEBP", quality=quality)


class RoomError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def gen_id():
    return str(uuid.uuid4())


def gen_room_code():
    return "".join(random.choice(CODE_ALPHABET) for _ in range(5))


def clean_str(value, max_len):
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_len]


def get_room_or_404(db, code):
    room = db.execute("SELECT * FROM rooms WHERE code = ?", (code.upper(),)).fetchone()
    if room:
        # Every lookup — state polls included — counts as activity, so an
        # abandoned room (tab closed, nobody polling any more) stops getting
        # touched and becomes eligible for the auto-close sweep below.
        db.execute("UPDATE rooms SET last_active_at = datetime('now') WHERE id = ?", (room["id"],))
        db.commit()
    return room


def delete_room_and_files(db, room):
    # Shared by the host-triggered /discard endpoints (either game) and the
    # abandoned-room sweep (server/app.py) — deleting the room cascades
    # everything in the DB (players, rounds, submissions, votes, fanty
    # state/photos rows), but the uploaded round-photo files themselves
    # live on disk and need cleaning up separately. Sentence-game rooms
    # have no photos, so that part is just a no-op for them.
    record_room(db, room)  # итог игры остаётся в истории, даже если комната удалится
    filenames = []
    if room["game_type"] == "fanty":
        photo_rows = db.execute(
            """SELECT frp.filename FROM fanty_round_photos frp
               JOIN fanty_rounds fr ON fr.id = frp.round_id
               WHERE fr.room_id = ?""",
            (room["id"],),
        ).fetchall()
        for row in photo_rows:
            filename = row["filename"]
            base, ext = os.path.splitext(filename)
            filenames.append(filename)
            filenames.append(f"{base}_thumb{ext}")
        # voice recordings of timed dares: finished rounds, plus the clip
        # still waiting for the host's verdict on the round in progress
        for row in db.execute(
            "SELECT recording_filename FROM fanty_rounds WHERE room_id = ? AND recording_filename IS NOT NULL",
            (room["id"],),
        ).fetchall():
            filenames.append(row["recording_filename"])
        pending = db.execute(
            "SELECT recording_filename FROM fanty_state WHERE room_id = ?", (room["id"],)
        ).fetchone()
        if pending and pending["recording_filename"]:
            filenames.append(pending["recording_filename"])
    elif room["game_type"] == "reverse":
        audio_rows = db.execute(
            "SELECT original_file, reversed_file, imitation_file, imitation_back_file, guess_file "
            "FROM reverse_rounds WHERE room_id = ?",
            (room["id"],),
        ).fetchall()
        for row in audio_rows:
            filenames.extend(name for name in row if name)
        chunk_rows = db.execute(
            """SELECT c.file, c.reversed_file FROM reverse_chunks c
               JOIN reverse_rounds rr ON rr.id = c.round_id WHERE rr.room_id = ?""",
            (room["id"],),
        ).fetchall()
        for row in chunk_rows:
            filenames.extend(name for name in row if name)

    elif room["game_type"] == "mirage":
        row = db.execute("SELECT clue_audio FROM mirage_state WHERE room_id = ?", (room["id"],)).fetchone()
        if row and row["clue_audio"]:
            filenames.append(row["clue_audio"])

    db.execute("DELETE FROM rooms WHERE id = ?", (room["id"],))
    db.commit()

    for filename in filenames:
        path = os.path.join(UPLOAD_DIR, secure_filename(filename))
        try:
            os.remove(path)
        except OSError:
            pass


def get_player_or_404(db, room_id, token):
    if not token:
        return None
    return db.execute(
        "SELECT * FROM players WHERE room_id = ? AND token = ? AND left_at IS NULL", (room_id, token)
    ).fetchone()


def mark_left(db, player_id, reason, in_game):
    """A player is gone: 'left' (their own choice) or 'kicked' (the host). Nothing is
    deleted — their name and points stay for the results."""
    db.execute(
        "UPDATE players SET left_at = datetime('now'), left_reason = ?, left_in_game = ? WHERE id = ?",
        (reason, int(bool(in_game)), player_id),
    )
    db.execute("UPDATE seat_claims SET status = 'denied' WHERE player_id = ? AND status = 'pending'", (player_id,))
    db.commit()


GONE_TEXT = {
    "kicked": "Хост убрал вас из игры. Вернуться в эту игру нельзя.",
    "left": "Вы вышли из этой игры. Вернуться в неё нельзя.",
}


def gone_response(db, room_id, token):
    """For a request with a token of a player who is gone: (json, 403) saying whether the
    host removed them or they left themselves, so the phone can show the right screen.
    None when the token belongs to nobody."""
    if not token:
        return None
    row = db.execute(
        "SELECT left_reason FROM players WHERE room_id = ? AND token = ? AND left_at IS NOT NULL", (room_id, token)
    ).fetchone()
    if not row:
        return None
    reason = row["left_reason"] or "kicked"
    return jsonify({"error": GONE_TEXT.get(reason, GONE_TEXT["kicked"]), "removed": reason}), 403


def left_players(db, room_id):
    """Players who went away during the game: still in the results, marked «вышел»."""
    rows = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NOT NULL AND left_in_game = 1 "
        "ORDER BY joined_at",
        (room_id,),
    ).fetchall()
    out = []
    for r in rows:
        item = player_public(r)
        item["left"] = True
        item["leftReason"] = r["left_reason"]
        out.append(item)
    return out


def results_extras(db, room):
    """What every game's state carries for the end of the game and for those who left."""
    return {"endReason": room["end_reason"], "leftPlayers": left_players(db, room["id"])}


def set_end_reason(db, room_id, reason):
    db.execute("UPDATE rooms SET end_reason = ? WHERE id = ?", (reason, room_id))
    db.commit()


ONLINE_WINDOW_SECONDS = 40
TOUCH_EVERY_SECONDS = 10


def touch_player(db, player):
    """Remembers that this player's device just talked to the server."""
    now = time.time()
    last = player["last_seen_at"]
    if last is None or now - last >= TOUCH_EVERY_SECONDS:
        db.execute("UPDATE players SET last_seen_at = ? WHERE id = ?", (now, player["id"]))
        db.commit()


def players_with_presence(rows):
    """player_public() plus whether each player's device was heard from recently."""
    now = time.time()
    out = []
    for row in rows:
        item = player_public(row)
        last = row["last_seen_at"]
        item["online"] = bool(last is not None and now - last <= ONLINE_WINDOW_SECONDS)
        out.append(item)
    return out


def pending_claims(db, room_id):
    """Open requests to take a seat back, for the host to answer."""
    rows = db.execute(
        """SELECT c.id, c.player_id, p.name, p.avatar_type, p.avatar_value
           FROM seat_claims c JOIN players p ON p.id = c.player_id
           WHERE c.room_id = ? AND c.status = 'pending' AND p.left_at IS NULL
           ORDER BY c.created_at""",
        (room_id,),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "playerId": r["player_id"],
            "name": r["name"],
            "avatarType": r["avatar_type"],
            "avatarValue": r["avatar_value"],
        }
        for r in rows
    ]


def player_public(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "avatarType": row["avatar_type"],
        "avatarValue": row["avatar_value"],
        "isHost": bool(row["is_host"]),
        "isDisplay": bool(row["is_display"]),
        "totalScore": row["total_score"],
        "gender": row["gender"],
    }


# An emoji avatar may sit on a coloured background. The colour travels inside
# avatar_value as "emoji|#rrggbb", so everything that already forwards the
# value keeps working; only these colours are accepted.
AVATAR_COLORS = ("#ff5da2", "#ff9a3c", "#36d1dc", "#8a5cff", "#5dffa7", "#ffd23f")


def split_avatar_value(value):
    """'🦊|#ff9a3c' -> ('🦊', '#ff9a3c'); a plain emoji -> (emoji, None)."""
    emoji, _sep, color = (value or "").partition("|")
    return emoji, (color or None)


def validate_avatar(avatar_type, avatar_value):
    if avatar_type not in ("emoji", "photo"):
        return "emoji", "🙂"
    if avatar_type == "photo":
        path = os.path.join(UPLOAD_DIR, os.path.basename(avatar_value or ""))
        if not avatar_value or not os.path.isfile(path):
            return "emoji", "🙂"
        return "photo", os.path.basename(avatar_value)
    emoji, color = split_avatar_value((avatar_value or "").strip())
    emoji = emoji.strip()[:8] or "🙂"
    if color and color.lower() in AVATAR_COLORS:
        return "emoji", f"{emoji}|{color.lower()}"
    return "emoji", emoji


def device_already_in_room(db, room_id, device_id):
    """True if some non-display player in this room already carries this device_id."""
    if not device_id:
        return False
    return (
        db.execute(
            "SELECT 1 FROM players WHERE room_id = ? AND is_display = 0 AND left_at IS NULL AND device_id = ? LIMIT 1",
            (room_id, device_id),
        ).fetchone()
        is not None
    )


def create_room_and_host(
    db,
    game_type,
    name,
    avatar_type,
    avatar_value,
    device_mode="remote",
    created_by_user_id=None,
    gender=None,
    device_id=None,
    visibility="code",
    together=False,
    max_players=None,
):
    """Creates a room (in 'lobby' status) with the given host player. Returns (room_id, code, token, player_id)."""
    name = clean_str(name, MAX_NAME_LEN)
    if not name:
        raise RoomError("Введите имя")
    avatar_type, avatar_value = validate_avatar(avatar_type, avatar_value)
    from . import online  # кто может зайти: по коду, друзья или открытая

    visibility = online.normalize_visibility(visibility)
    max_players = online.normalize_max_players(game_type, visibility, max_players)
    online.check_can_create(db, game_type, device_mode, created_by_user_id, visibility)

    for _ in range(10):
        code = gen_room_code()
        if not get_room_or_404(db, code):
            break
    else:
        raise RoomError("Не удалось создать игру, попробуйте ещё раз", 500)

    room_id = gen_id()
    db.execute(
        "INSERT INTO rooms (id, code, status, game_type, device_mode, created_by_user_id, visibility, together, max_players) "
        "VALUES (?, ?, 'lobby', ?, ?, ?, ?, ?, ?)",
        (room_id, code, game_type, device_mode, created_by_user_id, visibility, int(bool(together)), max_players),
    )
    if created_by_user_id:
        # A running tally, not a COUNT(*) over rooms — rooms themselves get
        # deleted (abandoned-room sweep, manual discard) once a game's over,
        # so this is the only place "how many games has this user ever
        # created" survives that cleanup.
        db.execute(
            "UPDATE users SET games_created_count = games_created_count + 1 WHERE id = ?",
            (created_by_user_id,),
        )
    player_id = gen_id()
    token = uuid.uuid4().hex
    db.execute(
        """INSERT INTO players (id, room_id, token, name, avatar_type, avatar_value, is_host, gender, user_id, device_id)
           VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
        (player_id, room_id, token, name, avatar_type, avatar_value, gender, created_by_user_id, device_id),
    )
    return room_id, code, token, player_id


def add_player(
    db, room, name, avatar_type, avatar_value, is_display=False, is_host=False, gender=None, user_id=None, device_id=None
):
    """Validates + inserts a new player row (join, or host-added local player). Returns (token, player_id)."""
    name = clean_str(name, MAX_NAME_LEN) or ("Экран" if is_display else "")
    if not name:
        raise RoomError("Введите имя")

    avatar_type, avatar_value = validate_avatar(avatar_type, avatar_value)
    if is_display:
        avatar_type, avatar_value = "emoji", "📺"
    elif avatar_type == "emoji":
        taken = db.execute(
            """SELECT 1 FROM players
               WHERE room_id = ? AND is_display = 0 AND avatar_type = 'emoji'
                 AND (avatar_value = ? OR avatar_value LIKE ?)""",
            (room["id"], split_avatar_value(avatar_value)[0], split_avatar_value(avatar_value)[0] + "|%"),
        ).fetchone()
        if taken:
            raise RoomError("Этот эмодзи уже выбрал другой игрок, выберите другой")

    player_id = gen_id()
    token = uuid.uuid4().hex
    db.execute(
        """INSERT INTO players (id, room_id, token, name, avatar_type, avatar_value, is_display, is_host, gender, user_id, device_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            player_id,
            room["id"],
            token,
            name,
            avatar_type,
            avatar_value,
            int(is_display),
            int(is_host),
            gender,
            None if is_display else user_id,
            None if is_display else device_id,
        ),
    )
    return token, player_id


def taken_emojis_for_room(db, room_id):
    rows = db.execute(
        """SELECT avatar_value FROM players
           WHERE room_id = ? AND is_display = 0 AND avatar_type = 'emoji'""",
        (room_id,),
    ).fetchall()
    return [split_avatar_value(r["avatar_value"])[0] for r in rows]
