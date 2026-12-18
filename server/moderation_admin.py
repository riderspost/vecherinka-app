"""Админка: раздел «Жалобы» (список, карточка со снимком игры, действия) и баны."""

import json

from flask import Blueprint, jsonify, request, send_from_directory

from .admin import admin_required
from .db import get_db
from . import moderation as mod

mod_admin_bp = Blueprint("moderation_admin", __name__, url_prefix="/admin/api")

PAGE_SIZE = 30


def _user_brief(db, user_id):
    if not user_id:
        return None
    u = db.execute("SELECT id, email, name, avatar_type, avatar_value, created_at FROM users WHERE id = ?",
                   (user_id,)).fetchone()
    if not u:
        return None
    info = mod.ban_info(db, user_id)
    return {"id": u["id"], "email": u["email"], "name": u["name"], "avatarType": u["avatar_type"],
            "avatarValue": u["avatar_value"], "createdAt": u["created_at"], "ban": info}


def _row_json(r, counts=None):
    return {
        "id": r["id"], "status": r["status"], "reason": r["reason"], "reasonText": mod.REASONS.get(r["reason"], r["reason"]),
        "comment": r["comment"], "gameType": r["game_type"], "roomCode": r["room_code"],
        "reportedUserId": r["reported_user_id"], "reportedName": r["reported_name"],
        "reportedAvatarType": r["reported_avatar_type"], "reportedAvatarValue": r["reported_avatar_value"],
        "reporterUserId": r["reporter_user_id"], "createdAt": r["created_at"], "closedAt": r["closed_at"],
        "adminNote": r["admin_note"],
        "reportedTotal": (counts or {}).get(r["reported_user_id"]),
    }


@mod_admin_bp.route("/reports")
@admin_required
def list_reports():
    db = get_db()
    status = request.args.get("status", "open")
    try:
        page = max(0, int(request.args.get("page", 0)))
    except ValueError:
        page = 0
    if status == "open":
        where, args = "status = 'open'", ()
    elif status == "closed":
        where, args = "status != 'open'", ()
    else:
        where, args = "1 = 1", ()
    total = db.execute(f"SELECT COUNT(*) AS n FROM reports WHERE {where}", args).fetchone()["n"]
    rows = db.execute(
        f"SELECT * FROM reports WHERE {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        args + (PAGE_SIZE, page * PAGE_SIZE),
    ).fetchall()
    ids = list({r["reported_user_id"] for r in rows if r["reported_user_id"]})
    counts = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for c in db.execute(
            f"SELECT reported_user_id, COUNT(DISTINCT reporter_user_id) AS n FROM reports "
            f"WHERE reported_user_id IN ({marks}) AND status != 'dismissed' "
            f"AND created_at >= datetime('now', '-{mod.AUTOBAN_WINDOW_DAYS} days') GROUP BY reported_user_id", ids
        ):
            counts[c["reported_user_id"]] = c["n"]
    open_count = db.execute("SELECT COUNT(*) AS n FROM reports WHERE status = 'open'").fetchone()["n"]
    return jsonify({"total": total, "page": page, "pageSize": PAGE_SIZE, "openCount": open_count,
                    "reports": [_row_json(r, counts) for r in rows]})


@mod_admin_bp.route("/reports/<int:report_id>")
@admin_required
def get_report(report_id):
    db = get_db()
    r = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if not r:
        return jsonify({"error": "Жалоба не найдена (возможно, её уже почистили)"}), 404
    try:
        snap = json.loads(r["snapshot_json"] or "{}")
    except ValueError:
        snap = {}
    snap.pop("_files", None)
    history = []
    if r["reported_user_id"]:
        for h in db.execute(
            "SELECT * FROM reports WHERE reported_user_id = ? AND id != ? ORDER BY created_at DESC LIMIT 50",
            (r["reported_user_id"], report_id),
        ):
            history.append(_row_json(h))
    bans = []
    if r["reported_user_id"]:
        for b in db.execute("SELECT * FROM user_bans WHERE user_id = ? ORDER BY id DESC LIMIT 20", (r["reported_user_id"],)):
            bans.append({"id": b["id"], "kind": b["kind"], "until": b["until"], "permanent": b["until"] is None,
                         "reason": b["reason"], "createdAt": b["created_at"], "liftedAt": b["lifted_at"]})
    reporter = _user_brief(db, r["reporter_user_id"])
    return jsonify({
        "report": _row_json(r), "snapshot": snap,
        "reported": _user_brief(db, r["reported_user_id"]), "reporter": reporter,
        "history": history, "bans": bans,
    })


@mod_admin_bp.route("/reports/file/<name>")
@admin_required
def report_file(name):
    return send_from_directory(mod.REPORTS_DIR, name)


def _close(db, report_id, status, note=None):
    r = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if not r:
        return None
    db.execute(
        "UPDATE reports SET status = ?, admin_note = COALESCE(?, admin_note), closed_at = datetime('now') WHERE id = ?",
        (status, note, report_id),
    )
    return r


@mod_admin_bp.route("/reports/<int:report_id>/dismiss", methods=["POST"])
@admin_required
def dismiss_report(report_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    if not _close(db, report_id, "dismissed", (data.get("note") or "")[:500] or None):
        return jsonify({"error": "Жалоба не найдена"}), 404
    db.commit()
    return jsonify({"ok": True})


@mod_admin_bp.route("/reports/<int:report_id>/warn", methods=["POST"])
@admin_required
def warn_reported(report_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()[:300] or "Нам пришла жалоба на ваше поведение в игре. Играйте уважительно."
    r = _close(db, report_id, "warned", (data.get("note") or "")[:500] or None)
    if not r:
        return jsonify({"error": "Жалоба не найдена"}), 404
    if r["reported_user_id"]:
        db.execute("INSERT INTO user_warnings (user_id, report_id, text) VALUES (?, ?, ?)",
                   (r["reported_user_id"], report_id, text))
    db.commit()
    return jsonify({"ok": True, "delivered": bool(r["reported_user_id"])})


@mod_admin_bp.route("/reports/<int:report_id>/ban", methods=["POST"])
@admin_required
def ban_from_report(report_id):
    """Бан от админа — навсегда, пока админ сам не снимет."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    r = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if not r:
        return jsonify({"error": "Жалоба не найдена"}), 404
    if not r["reported_user_id"]:
        return jsonify({"error": "Это гость без аккаунта: банить некого"}), 400
    _close(db, report_id, "banned", (data.get("note") or "")[:500] or None)
    mod.lift_bans(db, r["reported_user_id"])  # заменяем временный автобан постоянным
    mod.ban_user(db, r["reported_user_id"], "manual", days=None,
                 reason=(data.get("note") or "Бан администратором")[:200], report_id=report_id)
    db.commit()
    return jsonify({"ok": True})


@mod_admin_bp.route("/users/<user_id>/ban", methods=["POST"])
@admin_required
def ban_user(user_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    if not db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
        return jsonify({"error": "Пользователь не найден"}), 404
    mod.lift_bans(db, user_id)
    mod.ban_user(db, user_id, "manual", days=None, reason=(data.get("note") or "Бан администратором")[:200])
    db.commit()
    return jsonify({"ok": True})


@mod_admin_bp.route("/users/<user_id>/unban", methods=["POST"])
@admin_required
def unban_user(user_id):
    db = get_db()
    lifted = mod.lift_bans(db, user_id)
    db.commit()
    return jsonify({"ok": True, "lifted": lifted})


@mod_admin_bp.route("/bans")
@admin_required
def list_bans():
    db = get_db()
    rows = db.execute(
        """SELECT b.*, u.email, u.name FROM user_bans b JOIN users u ON u.id = b.user_id
           WHERE b.lifted_at IS NULL AND (b.until IS NULL OR b.until > datetime('now'))
           ORDER BY b.created_at DESC LIMIT 200"""
    ).fetchall()
    return jsonify([
        {"id": b["id"], "userId": b["user_id"], "email": b["email"], "name": b["name"], "kind": b["kind"],
         "until": b["until"], "permanent": b["until"] is None, "reason": b["reason"], "createdAt": b["created_at"]}
        for b in rows
    ])


@mod_admin_bp.route("/moderation-settings")
@admin_required
def get_settings():
    return jsonify({"autobanDays": mod.get_autoban_days(get_db()), "reporters": mod.AUTOBAN_REPORTERS,
                    "windowDays": mod.AUTOBAN_WINDOW_DAYS})


@mod_admin_bp.route("/moderation-settings", methods=["PUT"])
@admin_required
def put_settings():
    db = get_db()
    data = request.get_json(silent=True) or {}
    try:
        mod.set_autoban_days(db, data.get("autobanDays"))
    except (TypeError, ValueError):
        return jsonify({"error": "Срок бана — число дней"}), 400
    db.commit()
    return get_settings()
