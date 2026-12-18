"""История игр: итог завершённой игры пишется в отдельные таблицы и живёт дольше комнаты.

Запись идемпотентна (один итог на комнату), поэтому её можно вызывать из любого места,
где игра заканчивается, и повторно — перед удалением комнаты и при чтении истории.
Сбой записи истории никогда не должен ломать саму игру.
"""

import logging

from flask import Blueprint, jsonify, request, session

from .db import get_db

history_bp = Blueprint("history", __name__, url_prefix="/api/history")

FINISHED = ("finished", "final_results")
PAGE_SIZE = 20
log = logging.getLogger(__name__)


def _hat_scores(db, room_id):
    """player_id -> (очки команды, номер команды, название команды) для «Шляпы»."""
    team_total = {
        r["team_idx"]: r["p"]
        for r in db.execute(
            "SELECT team_idx, SUM(points) AS p FROM hat_events WHERE room_id = ? GROUP BY team_idx", (room_id,)
        ).fetchall()
    }
    names = {r["team_idx"]: r["name"] for r in db.execute(
        "SELECT team_idx, name FROM hat_teams WHERE room_id = ?", (room_id,)
    ).fetchall()}
    out = {}
    for r in db.execute("SELECT player_id, team_idx FROM hat_members WHERE room_id = ?", (room_id,)).fetchall():
        out[r["player_id"]] = (team_total.get(r["team_idx"], 0), r["team_idx"], names.get(r["team_idx"]))
    return out


def _rounds_played(db, room):
    rid, kind = room["id"], room["game_type"]
    if kind == "sentence":
        return room["current_round"] or 0
    table = {"hat": "hat_state", "mirage": "mirage_state", "reverse": "reverse_state"}.get(kind)
    if table:
        row = db.execute(f"SELECT round_number FROM {table} WHERE room_id = ?", (rid,)).fetchone()
        return (row["round_number"] or 0) if row else 0
    if kind == "fanty":
        return db.execute("SELECT COUNT(*) AS n FROM fanty_rounds WHERE room_id = ?", (rid,)).fetchone()["n"]
    return 0


def _ranked(rows):
    """Места по убыванию очков; равные очки делят место. Без очков мест нет."""
    place_by_id, last_score, last_place = {}, None, 0
    scored = sorted((r for r in rows if r["score"] is not None), key=lambda r: -r["score"])
    for i, r in enumerate(scored, start=1):
        if r["score"] != last_score:
            last_score, last_place = r["score"], i
        place_by_id[r["id"]] = last_place
    return place_by_id


def record_room(db, room):
    """Записывает итог закончившейся игры. Возвращает True, если запись создана."""
    try:
        return _record_room(db, room)
    except Exception:  # история не должна ронять игру
        db.rollback()
        log.exception("game history: could not record room %s", room["id"] if room else None)
        return False


def _record_room(db, room, finished_at=None):
    if not room:
        return False
    # статус могли поменять после чтения строки: смотрим на актуальный
    current = db.execute(
        "SELECT * FROM rooms WHERE id = ?", (room["id"],)
    ).fetchone()
    if not current or current["status"] not in FINISHED:
        return False
    room = current
    if db.execute("SELECT 1 FROM game_history WHERE room_id = ?", (room["id"],)).fetchone():
        return False
    players = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND is_display = 0 ORDER BY is_host DESC, joined_at, id",
        (room["id"],),
    ).fetchall()
    if not players:
        return False
    finished_at = finished_at or db.execute("SELECT datetime('now') AS t").fetchone()["t"]
    hat = _hat_scores(db, room["id"]) if room["game_type"] == "hat" else {}
    has_scores = room["game_type"] != "fanty"
    rows = []
    seen_users = set()  # один аккаунт на нескольких местах (общий телефон): игра в его истории одна
    for p in players:
        score, team, team_name = (p["total_score"], None, None)
        if room["game_type"] == "hat":
            score, team, team_name = hat.get(p["id"], (None, None, None))
        user_id = p["user_id"] if p["user_id"] not in seen_users else None
        if user_id:
            seen_users.add(user_id)
        rows.append({
            "id": p["id"], "p": p, "user_id": user_id,
            "score": score if has_scores else None, "team": team, "team_name": team_name,
        })
    places = _ranked(rows)
    mode = room["reverse_mode"] if room["game_type"] == "reverse" else None
    cur = db.execute(
        """INSERT OR IGNORE INTO game_history
             (room_id, game_type, device_mode, mode, end_reason, rounds_played, players_count, started_at, finished_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (room["id"], room["game_type"], room["device_mode"], mode, room["end_reason"],
         _rounds_played(db, room), len(players), room["created_at"], finished_at),
    )
    if cur.rowcount == 0:
        return False
    history_id = cur.lastrowid
    db.executemany(
        """INSERT INTO game_history_players
             (history_id, user_id, name, avatar_type, avatar_value, score, place, team, team_name,
              is_host, left_game, finished_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (history_id, r["user_id"], r["p"]["name"], r["p"]["avatar_type"], r["p"]["avatar_value"],
             r["score"], places.get(r["id"]), r["team"], r["team_name"], int(bool(r["p"]["is_host"])),
             int(r["p"]["left_at"] is not None), finished_at)
            for r in rows
        ],
    )
    db.commit()
    return True


def record_unrecorded_for_user(db, user_id):
    """Подстраховка: завершённые, но ещё не записанные игры этого игрока (если где-то
    конец игры не вызвал запись). Запрос лёгкий: идёт по players.user_id."""
    rooms = db.execute(
        """SELECT r.* FROM players p JOIN rooms r ON r.id = p.room_id
           WHERE p.user_id = ? AND r.status IN ('finished', 'final_results')
             AND NOT EXISTS (SELECT 1 FROM game_history h WHERE h.room_id = r.id)""",
        (user_id,),
    ).fetchall()
    for room in rooms:
        try:
            _record_room(db, room, finished_at=room["last_active_at"])
        except Exception:
            db.rollback()
            log.exception("game history: catch-up failed for room %s", room["id"])


def _item(row, mine, others):
    def person(r):
        return {
            "name": r["name"],
            "avatarType": r["avatar_type"],
            "avatarValue": r["avatar_value"],
            "score": r["score"],
            "place": r["place"],
            "team": r["team"],
            "teamName": r["team_name"],
            "isHost": bool(r["is_host"]),
            "left": bool(r["left_game"]),
            "registered": r["user_id"] is not None,
        }

    return {
        "id": row["history_id"],
        "gameType": row["game_type"],
        "deviceMode": row["device_mode"],
        "mode": row["mode"],
        "endReason": row["end_reason"],
        "roundsPlayed": row["rounds_played"],
        "playersCount": row["players_count"],
        "startedAt": row["started_at"],
        "finishedAt": row["finished_at"],
        "me": person(mine),
        "players": [dict(person(r), isMe=(r["id"] == mine["id"])) for r in others],
    }


@history_bp.route("", methods=["GET"])
def my_history():
    """Мои завершённые игры, новые сверху, по 20; ?cursor= из прошлого ответа даёт следующие."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Нужно войти в аккаунт"}), 401
    db = get_db()
    cursor = (request.args.get("cursor") or "").strip()
    if not cursor:
        record_unrecorded_for_user(db, user_id)  # только на первой странице
    params = [user_id]
    where = ""
    if cursor:
        try:
            when, _, ident = cursor.rpartition("|")
            params += [when, int(ident)]
        except ValueError:
            return jsonify({"error": "Неверный курсор"}), 400
        where = "AND (p.finished_at, p.id) < (?, ?)"
    mine_rows = db.execute(
        f"""SELECT p.*, h.game_type, h.device_mode, h.mode, h.end_reason, h.rounds_played,
                   h.players_count, h.started_at
            FROM game_history_players p JOIN game_history h ON h.id = p.history_id
            WHERE p.user_id = ? {where}
            ORDER BY p.finished_at DESC, p.id DESC LIMIT {PAGE_SIZE + 1}""",
        params,
    ).fetchall()
    page = mine_rows[:PAGE_SIZE]
    ids = [r["history_id"] for r in page]
    by_history = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for r in db.execute(
            f"""SELECT * FROM game_history_players WHERE history_id IN ({marks})
                ORDER BY history_id, place IS NULL, place, id""",
            ids,
        ).fetchall():
            by_history.setdefault(r["history_id"], []).append(r)
    items = [_item(r, r, by_history.get(r["history_id"], [])) for r in page]
    next_cursor = f"{page[-1]['finished_at']}|{page[-1]['id']}" if len(mine_rows) > PAGE_SIZE else None
    return jsonify({"items": items, "nextCursor": next_cursor})
