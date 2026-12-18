"""Жалобы игроков, автобан и снятие/выдача банов.

Жалоба сохраняет снимок игры (фразы, ответы, голоса, аудио, картинку): комната потом удаляется,
а админу нужно увидеть, что было. Файлы из снимка копируются в uploads/reports/ и живут, пока
жалоба не закрыта плюс 30 дней. Бан закрывает только онлайн-игры (открытые), по коду и с друзьями
играть можно. Пушей нет: игрок узнаёт о бане, когда пробует зайти в открытую игру
(/api/moderation/me и moderation.ban_info).
"""

import json
import logging
import os
import shutil
import time
import uuid

from flask import Blueprint, jsonify, request, session

from .db import get_db
from .rooms_common import UPLOAD_DIR, clean_str, get_room_or_404

log = logging.getLogger(__name__)
moderation_bp = Blueprint("moderation", __name__)

REPORTS_DIR = os.path.join(UPLOAD_DIR, "reports")
os.makedirs(REPORTS_DIR, exist_ok=True)

REASONS = {
    "abuse": "Оскорбления или грубость",
    "content": "Неприемлемые фразы или картинки",
    "spam": "Спам или мешает играть",
    "other": "Другое",
}
MAX_COMMENT_LEN = 500
AUTOBAN_REPORTERS = 3          # столько разных игроков
AUTOBAN_WINDOW_DAYS = 30       # за столько дней
AUTOBAN_DEFAULT_DAYS = 7       # срок автобана по умолчанию
CLOSED_KEEP_DAYS = 30          # закрытые жалобы и их файлы чистим через столько дней
MAX_REPORTS_PER_DAY = 10       # от одного жалобщика, чтобы не заспамили админку
MAX_SNAPSHOT_FILES = 14
MAX_SNAPSHOT_ROUNDS = 3
AUTOBAN_DAYS_KEY = "autoban_days"
CLEANUP_EVERY = 600            # секунд между проверками чистки

OPEN_STATUSES = ("open",)
CLOSED_STATUSES = ("dismissed", "warned", "banned")


# ---------- настройки ----------


def get_autoban_days(db):
    row = db.execute("SELECT value FROM app_settings WHERE key = ?", (AUTOBAN_DAYS_KEY,)).fetchone()
    try:
        return max(1, min(365, int(row["value"]))) if row else AUTOBAN_DEFAULT_DAYS
    except (TypeError, ValueError):
        return AUTOBAN_DEFAULT_DAYS


def set_autoban_days(db, days):
    days = max(1, min(365, int(days)))
    db.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (AUTOBAN_DAYS_KEY, str(days)),
    )
    return days


# ---------- баны ----------

_ACTIVE_BAN_SQL = (
    "SELECT * FROM user_bans WHERE user_id = ? AND lifted_at IS NULL "
    "AND (until IS NULL OR until > datetime('now')) ORDER BY until IS NULL DESC, until DESC LIMIT 1"
)


def ban_info(db, user_id):
    """None, если бана нет; иначе {until, permanent, kind, reason}."""
    if not user_id:
        return None
    row = db.execute(_ACTIVE_BAN_SQL, (user_id,)).fetchone()
    if not row:
        return None
    return {"until": row["until"], "permanent": row["until"] is None, "kind": row["kind"], "reason": row["reason"]}


def is_banned(db, user_id):
    """Закрыт ли человеку доступ к онлайн-играм сейчас (учитывает срок и снятие бана)."""
    return ban_info(db, user_id) is not None


def ban_message(info):
    if info["permanent"]:
        return "Доступ к онлайн-играм закрыт. Играть по коду и с друзьями можно."
    return f"Доступ к онлайн-играм закрыт до {info['until'][:16]} (UTC). Играть по коду и с друзьями можно."


def ban_user(db, user_id, kind, days=None, reason=None, report_id=None):
    """days=None — навсегда. Возвращает id бана."""
    if days is None:
        until = None
        cur = db.execute(
            "INSERT INTO user_bans (user_id, kind, until, reason, report_id) VALUES (?, ?, NULL, ?, ?)",
            (user_id, kind, reason, report_id),
        )
    else:
        cur = db.execute(
            "INSERT INTO user_bans (user_id, kind, until, reason, report_id) "
            "VALUES (?, ?, datetime('now', ?), ?, ?)",
            (user_id, kind, f"+{int(days)} days", reason, report_id),
        )
    return cur.lastrowid


def lift_bans(db, user_id):
    """Снимает все действующие баны. Возвращает сколько снято."""
    cur = db.execute(
        "UPDATE user_bans SET lifted_at = datetime('now') WHERE user_id = ? AND lifted_at IS NULL "
        "AND (until IS NULL OR until > datetime('now'))",
        (user_id,),
    )
    return cur.rowcount


def _maybe_autoban(db, user_id, report_id):
    """3 разных игрока за 30 дней → бан на N дней (по умолчанию 7). Считаем жалобы после последнего бана
    и не считаем отклонённые админом. Возвращает True, если бан выдан."""
    if not user_id or is_banned(db, user_id):
        return False
    last = db.execute("SELECT MAX(created_at) AS t FROM user_bans WHERE user_id = ?", (user_id,)).fetchone()["t"]
    row = db.execute(
        """SELECT COUNT(DISTINCT reporter_user_id) AS n FROM reports
           WHERE reported_user_id = ? AND reporter_user_id IS NOT NULL AND status != 'dismissed'
             AND created_at >= datetime('now', ?) AND created_at > COALESCE(?, '')""",
        (user_id, f"-{AUTOBAN_WINDOW_DAYS} days", last),
    ).fetchone()
    if row["n"] < AUTOBAN_REPORTERS:
        return False
    ban_user(db, user_id, "auto", days=get_autoban_days(db),
             reason=f"Жалобы от {row['n']} игроков за {AUTOBAN_WINDOW_DAYS} дней", report_id=report_id)
    return True


# ---------- снимок игры ----------


def _copy_file(name, budget):
    """Копирует файл загрузки в uploads/reports/. Возвращает имя копии или None."""
    if not name or budget["left"] <= 0:
        return None
    src = os.path.join(UPLOAD_DIR, os.path.basename(name))
    if not os.path.isfile(src):
        return None
    ext = os.path.splitext(src)[1].lower()
    dst_name = f"{uuid.uuid4().hex}{ext}"
    try:
        shutil.copyfile(src, os.path.join(REPORTS_DIR, dst_name))
    except OSError:
        return None
    budget["left"] -= 1
    budget["files"].append(dst_name)
    return dst_name


def _player_label(names, pid):
    return names.get(pid) or "?"


def _snapshot_sentence(db, room, names, budget):
    rounds = db.execute(
        """SELECT rp.id, rp.round_number, p.text AS prompt FROM round_prompts rp
           JOIN prompts p ON p.id = rp.prompt_id
           WHERE rp.room_id = ? ORDER BY rp.round_number DESC, rp.order_index LIMIT 30""",
        (room["id"],),
    ).fetchall()
    out = []
    for rp in rounds:
        subs = db.execute(
            "SELECT id, player_id, answer_text, points FROM submissions WHERE round_prompt_id = ?", (rp["id"],)
        ).fetchall()
        votes = {}
        for v in db.execute("SELECT submission_id, voter_player_id FROM votes WHERE round_prompt_id = ?", (rp["id"],)):
            votes.setdefault(v["submission_id"], []).append(_player_label(names, v["voter_player_id"]))
        out.append({
            "round": rp["round_number"], "phrase": rp["prompt"],
            "answers": [
                {"playerId": s["player_id"], "player": _player_label(names, s["player_id"]), "text": s["answer_text"],
                 "points": s["points"], "votes": votes.get(s["id"], [])}
                for s in subs
            ],
        })
    return {"rounds": out}


def _card_ref(db, card_id, budget):
    row = db.execute("SELECT file FROM mirage_cards WHERE id = ?", (card_id,)).fetchone()
    if not row:
        return None
    file = row["file"]
    if file.startswith("upload:"):
        copy = _copy_file(file[len("upload:"):], budget)
        return {"reportFile": copy} if copy else None
    return {"url": f"/cards/{file}"}


def _snapshot_mirage(db, room, names, budget):
    st = db.execute("SELECT * FROM mirage_state WHERE room_id = ?", (room["id"],)).fetchone()
    if not st:
        return {}
    table = db.execute(
        "SELECT card_id, player_id FROM mirage_deck WHERE room_id = ? AND state = 'table' ORDER BY pos",
        (room["id"],),
    ).fetchall()
    votes = db.execute(
        "SELECT voter_id, card_id FROM mirage_votes WHERE room_id = ? AND round_number = ?",
        (room["id"], st["round_number"]),
    ).fetchall()
    return {
        "round": st["round_number"], "phase": st["phase"],
        "storyteller": _player_label(names, st["storyteller_id"]), "storytellerId": st["storyteller_id"],
        "clueText": st["clue_text"],
        "clueAudio": _copy_file(st["clue_audio"], budget),
        "target": _card_ref(db, st["target_card_id"], budget) if st["target_card_id"] else None,
        "table": [
            {"owner": _player_label(names, t["player_id"]), "ownerId": t["player_id"],
             "image": _card_ref(db, t["card_id"], budget)}
            for t in table
        ],
        "votes": [{"voter": _player_label(names, v["voter_id"]), "cardId": v["card_id"]} for v in votes],
    }


def _snapshot_reverse(db, room, names, budget):
    rounds = db.execute(
        "SELECT * FROM reverse_rounds WHERE room_id = ? ORDER BY round_number DESC LIMIT ?",
        (room["id"], MAX_SNAPSHOT_ROUNDS),
    ).fetchall()
    out = []
    for rr in rounds:
        phrase = db.execute("SELECT text FROM reverse_phrases WHERE id = ?", (rr["phrase_id"],)).fetchone()
        answers = db.execute(
            "SELECT player_id, option_index FROM reverse_answers WHERE round_id = ?", (rr["id"],)
        ).fetchall()
        try:
            options = json.loads(rr["options_json"] or "[]")
        except ValueError:
            options = []
        out.append({
            "round": rr["round_number"], "phase": rr["phase"],
            "speaker": _player_label(names, rr["speaker_id"]), "speakerId": rr["speaker_id"],
            "imitator": _player_label(names, rr["imitator_id"]), "imitatorId": rr["imitator_id"],
            "phrase": phrase["text"] if phrase else None, "options": options, "correctIndex": rr["correct_index"],
            "answers": [{"player": _player_label(names, a["player_id"]), "option": a["option_index"]} for a in answers],
            "audio": {
                "original": _copy_file(rr["original_file"], budget),
                "imitation": _copy_file(rr["imitation_file"], budget),
                "guess": _copy_file(rr["guess_file"], budget),
            },
        })
    return {"rounds": out}


def build_snapshot(db, room):
    """Что было в игре: игроки и данные текущей игры. Файлы копируются; список копий в snapshot['_files']."""
    players = db.execute(
        "SELECT id, name, avatar_type, avatar_value, is_host, left_at, user_id FROM players "
        "WHERE room_id = ? AND is_display = 0 ORDER BY joined_at, rowid",
        (room["id"],),
    ).fetchall()
    names = {p["id"]: p["name"] for p in players}
    budget = {"left": MAX_SNAPSHOT_FILES, "files": []}
    snap = {
        "gameType": room["game_type"], "roomStatus": room["status"],
        "players": [
            {"id": p["id"], "name": p["name"], "avatarType": p["avatar_type"], "avatarValue": p["avatar_value"],
             "isHost": bool(p["is_host"]), "left": bool(p["left_at"]), "registered": bool(p["user_id"])}
            for p in players
        ],
    }
    try:
        builder = {"sentence": _snapshot_sentence, "mirage": _snapshot_mirage, "reverse": _snapshot_reverse}.get(
            room["game_type"]
        )
        if builder:
            snap.update(builder(db, room, names, budget))
    except Exception:  # снимок не должен ломать жалобу: хотя бы игроки и причина сохранятся
        log.exception("report snapshot failed for room %s", room["id"])
        snap["snapshotError"] = True
    snap["_files"] = budget["files"]
    return snap


def _delete_report_files(snapshot_json):
    try:
        files = (json.loads(snapshot_json or "{}") or {}).get("_files", [])
    except ValueError:
        return
    for name in files:
        try:
            os.remove(os.path.join(REPORTS_DIR, os.path.basename(name)))
        except OSError:
            pass


# ---------- создание жалобы ----------


def _reporter_user_id(db, player):
    return player["user_id"] or session.get("user_id")


@moderation_bp.route("/api/rooms/<code>/players/<player_id>/report", methods=["POST"])
def report_player(code, player_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    room = get_room_or_404(db, code)
    if not room:
        return jsonify({"error": "Игра уже закрыта"}), 404
    token = data.get("token") or request.args.get("token") or request.headers.get("X-Player-Token")
    me = db.execute(
        "SELECT * FROM players WHERE room_id = ? AND token = ?", (room["id"], token or "")
    ).fetchone() if token else None
    if not me:
        return jsonify({"error": "Вы не участник этой игры"}), 403
    reporter_id = _reporter_user_id(db, me)
    if not reporter_id:
        return jsonify({"error": "Жаловаться могут только игроки с аккаунтом"}), 403
    target = db.execute(
        "SELECT * FROM players WHERE id = ? AND room_id = ? AND is_display = 0", (player_id, room["id"])
    ).fetchone()
    if not target:
        return jsonify({"error": "Игрок не найден"}), 404
    if target["id"] == me["id"] or (target["user_id"] and target["user_id"] == reporter_id):
        return jsonify({"error": "На себя пожаловаться нельзя"}), 400
    if not target["user_id"]:
        return jsonify({"error": "На игрока без аккаунта пожаловаться нельзя"}), 400
    reason = data.get("reason")
    if reason not in REASONS:
        return jsonify({"error": "Выберите причину жалобы"}), 400
    comment = clean_str(data.get("comment"), MAX_COMMENT_LEN)

    # повторная жалоба на того же игрока в той же игре не плодит записей (и не накручивает автобан)
    dup = db.execute(
        "SELECT 1 FROM reports WHERE reporter_user_id = ? AND room_code = ? AND reported_name = ? "
        "AND reported_user_id IS ?",
        (reporter_id, room["code"], target["name"], target["user_id"]),
    ).fetchone()
    if dup:
        return jsonify({"ok": True, "duplicate": True})
    recent = db.execute(
        "SELECT COUNT(*) AS n FROM reports WHERE reporter_user_id = ? AND created_at >= datetime('now', '-1 day')",
        (reporter_id,),
    ).fetchone()["n"]
    if recent >= MAX_REPORTS_PER_DAY:
        return jsonify({"error": "Сегодня вы отправили много жалоб. Попробуйте завтра"}), 429

    snap = build_snapshot(db, room)
    cur = db.execute(
        """INSERT INTO reports (reporter_user_id, reported_user_id, reported_name, reported_avatar_type,
             reported_avatar_value, room_code, game_type, reason, comment, snapshot_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (reporter_id, target["user_id"], target["name"], target["avatar_type"], target["avatar_value"],
         room["code"], room["game_type"], reason, comment, json.dumps(snap, ensure_ascii=False)),
    )
    _maybe_autoban(db, target["user_id"], cur.lastrowid)
    db.commit()
    return jsonify({"ok": True})


# ---------- что видит игрок ----------


@moderation_bp.route("/api/moderation/me")
def my_moderation():
    db = get_db()
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"banned": False, "permanent": False, "until": None, "warning": None})
    info = ban_info(db, user_id)
    warn = db.execute(
        "SELECT id, text FROM user_warnings WHERE user_id = ? AND seen_at IS NULL ORDER BY id LIMIT 1", (user_id,)
    ).fetchone()
    return jsonify({
        "banned": bool(info), "permanent": bool(info and info["permanent"]),
        "until": info["until"] if info else None, "message": ban_message(info) if info else None,
        "warning": {"id": warn["id"], "text": warn["text"]} if warn else None,
    })


@moderation_bp.route("/api/moderation/warnings/<int:warning_id>/seen", methods=["POST"])
def warning_seen(warning_id):
    db = get_db()
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Нужен вход"}), 401
    db.execute(
        "UPDATE user_warnings SET seen_at = datetime('now') WHERE id = ? AND user_id = ?", (warning_id, user_id)
    )
    db.commit()
    return jsonify({"ok": True})


# ---------- чистка ----------

_last_cleanup = 0.0


def cleanup_closed_reports(db):
    """Удаляет жалобы, закрытые больше CLOSED_KEEP_DAYS дней назад, вместе со скопированными файлами."""
    rows = db.execute(
        "SELECT id, snapshot_json FROM reports WHERE closed_at IS NOT NULL AND closed_at < datetime('now', ?)",
        (f"-{CLOSED_KEEP_DAYS} days",),
    ).fetchall()
    for r in rows:
        _delete_report_files(r["snapshot_json"])
    if rows:
        db.executemany("DELETE FROM reports WHERE id = ?", [(r["id"],) for r in rows])
    db.execute("DELETE FROM user_warnings WHERE seen_at IS NOT NULL AND seen_at < datetime('now', '-30 days')")
    db.execute("DELETE FROM user_bans WHERE (lifted_at IS NOT NULL OR until < datetime('now')) "
               "AND created_at < datetime('now', '-90 days')")
    db.commit()
    return len(rows)


def cleanup_if_due(db):
    """Вызывается из before_request: не чаще раза в 10 минут, чтобы не нагружать единственный процесс."""
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < CLEANUP_EVERY:
        return
    _last_cleanup = now
    try:
        cleanup_closed_reports(db)
    except Exception:
        db.rollback()
        log.exception("report cleanup failed")
