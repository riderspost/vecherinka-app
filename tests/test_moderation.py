"""Жалобы, автобан, админка жалоб."""

import io
import json
import os
import time

from server import moderation as mod
from tests.test_game_friends import login

EMOJIS = ["🐶", "🐱", "🦊", "🐸", "🐼", "🐵"]


def make_users(app, raw_db, n):
    out = []
    for i in range(n):
        c = app.test_client()
        uid = login(c, raw_db, f"u{i}@example.com")
        out.append((c, uid))
    return out


def room_with(users, path="/api/rooms"):
    """Хост — users[0], остальные заходят. Возвращает code, [(player_id, token)]."""
    c0 = users[0][0]
    host = c0.post(path, json={"name": "Игрок0", "avatarType": "emoji", "avatarValue": EMOJIS[5]}).get_json()
    code = host["code"]
    seats = [(host["playerId"], host["token"])]
    for i, (c, _) in enumerate(users[1:], start=1):
        r = c.post(f"/api/rooms/{code}/join", json={"name": f"Игрок{i}", "avatarType": "emoji", "avatarValue": EMOJIS[i - 1]})
        assert r.status_code == 200, r.get_json()
        seats.append((r.get_json()["playerId"], r.get_json()["token"]))
    return code, seats


def report(client, code, player_id, token, reason="abuse", comment="грубит"):
    return client.post(
        f"/api/rooms/{code}/players/{player_id}/report", json={"token": token, "reason": reason, "comment": comment}
    )


def admin_client(app):
    c = app.test_client()
    assert c.post("/admin/api/login", json={"username": "test-admin", "password": "test-admin-password"}).status_code == 200
    return c


def test_report_saves_snapshot_and_validates(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 3)
    code, seats = room_with(users)
    target = seats[0][0]

    assert report(users[1][0], code, target, seats[1][1], reason="bad").status_code == 400
    assert report(users[1][0], code, seats[1][0], seats[1][1]).status_code == 400  # на себя
    assert report(users[1][0], code, target, "wrong-token").status_code == 403
    assert report(users[1][0], code, "nope", seats[1][1]).status_code == 404

    r = report(users[1][0], code, target, seats[1][1], comment="x" * 900)
    assert r.status_code == 200 and r.get_json()["ok"] is True
    row = raw_db.execute("SELECT * FROM reports").fetchone()
    assert row["reported_user_id"] == users[0][1] and row["reporter_user_id"] == users[1][1]
    assert row["status"] == "open" and len(row["comment"]) == mod.MAX_COMMENT_LEN
    snap = json.loads(row["snapshot_json"])
    assert snap["gameType"] == "sentence" and len(snap["players"]) == 3

    # повтор на того же игрока в той же игре записей не плодит
    assert report(users[1][0], code, target, seats[1][1]).get_json().get("duplicate") is True
    assert raw_db.execute("SELECT COUNT(*) AS n FROM reports").fetchone()["n"] == 1


def test_guest_cannot_report_and_guest_target_is_stored(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 2)
    code, seats = room_with(users)
    guest = app.test_client()
    j = guest.post(f"/api/rooms/{code}/join", json={"name": "Гость", "avatarType": "emoji", "avatarValue": "🦁"}).get_json()
    assert report(guest, code, seats[0][0], j["token"]).status_code == 403
    r = report(users[1][0], code, j["playerId"], seats[1][1])
    assert r.status_code == 200
    row = raw_db.execute("SELECT reported_user_id, reported_name FROM reports").fetchone()
    assert row["reported_user_id"] is None and row["reported_name"] == "Гость"


def test_autoban_after_three_distinct_reporters(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 5)
    code, seats = room_with(users)
    target_id, target_uid = seats[0][0], users[0][1]
    assert not mod.is_banned(raw_db, target_uid)
    for i in (1, 2):
        report(users[i][0], code, target_id, seats[i][1])
    assert not mod.is_banned(raw_db, target_uid)
    # тот же игрок второй раз в другой игре не считается за нового
    code2, seats2 = room_with([users[1], users[0]])
    report(users[1][0], code2, seats2[1][0], seats2[0][1])
    assert not mod.is_banned(raw_db, target_uid)
    report(users[3][0], code, target_id, seats[3][1])
    assert mod.is_banned(raw_db, target_uid)
    info = mod.ban_info(raw_db, target_uid)
    assert info["kind"] == "auto" and not info["permanent"]
    me = users[0][0].get("/api/moderation/me").get_json()
    assert me["banned"] is True and me["permanent"] is False and me["until"]


def test_autoban_expires_and_ignores_dismissed(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 5)
    code, seats = room_with(users)
    uid = users[0][1]
    for i in (1, 2):
        report(users[i][0], code, seats[0][0], seats[i][1])
    admin = admin_client(app)
    rid = raw_db.execute("SELECT id FROM reports ORDER BY id LIMIT 1").fetchone()["id"]
    assert admin.post(f"/admin/api/reports/{rid}/dismiss", json={}).status_code == 200
    report(users[3][0], code, seats[0][0], seats[3][1])
    assert not mod.is_banned(raw_db, uid)  # отклонённая не считается
    report(users[4][0], code, seats[0][0], seats[4][1])
    assert mod.is_banned(raw_db, uid)
    raw_db.execute("UPDATE user_bans SET until = datetime('now', '-1 minute') WHERE user_id = ?", (uid,))
    raw_db.commit()
    assert not mod.is_banned(raw_db, uid)


def test_admin_unban_resets_counting(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 5)
    code, seats = room_with(users)
    uid = users[0][1]
    for i in (1, 2, 3):
        report(users[i][0], code, seats[0][0], seats[i][1])
    assert mod.is_banned(raw_db, uid)
    admin = admin_client(app)
    assert admin.post(f"/admin/api/users/{uid}/unban", json={}).get_json()["lifted"] == 1
    assert not mod.is_banned(raw_db, uid)
    report(users[4][0], code, seats[0][0], seats[4][1])  # старые три жалобы заново не бьют
    assert not mod.is_banned(raw_db, uid)


def test_admin_ban_is_permanent_and_replaces_auto(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 4)
    code, seats = room_with(users)
    uid = users[0][1]
    for i in (1, 2, 3):
        report(users[i][0], code, seats[0][0], seats[i][1])
    rid = raw_db.execute("SELECT id FROM reports ORDER BY id LIMIT 1").fetchone()["id"]
    admin = admin_client(app)
    assert admin.post(f"/admin/api/reports/{rid}/ban", json={"note": "хам"}).status_code == 200
    info = mod.ban_info(raw_db, uid)
    assert info["permanent"] is True and info["kind"] == "manual"
    assert raw_db.execute("SELECT status FROM reports WHERE id = ?", (rid,)).fetchone()["status"] == "banned"
    # руками с карточки пользователя, и в списке пользователей виден бан
    users_list = admin.get("/admin/api/users").get_json()
    assert next(u for u in users_list if u["id"] == uid)["banned"] is True
    assert len(admin.get("/admin/api/bans").get_json()) == 1


def test_warning_shown_once(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 2)
    code, seats = room_with(users)
    report(users[1][0], code, seats[0][0], seats[1][1])
    rid = raw_db.execute("SELECT id FROM reports").fetchone()["id"]
    admin = admin_client(app)
    assert admin.post(f"/admin/api/reports/{rid}/warn", json={"text": "Будьте вежливы"}).get_json()["delivered"] is True
    me = users[0][0].get("/api/moderation/me").get_json()
    assert me["warning"]["text"] == "Будьте вежливы" and me["banned"] is False
    users[0][0].post(f"/api/moderation/warnings/{me['warning']['id']}/seen")
    assert users[0][0].get("/api/moderation/me").get_json()["warning"] is None


def test_admin_endpoints_need_login(client):
    for path in ("/admin/api/reports", "/admin/api/reports/1", "/admin/api/bans", "/admin/api/moderation-settings"):
        assert client.get(path).status_code == 401
    assert client.post("/admin/api/users/x/ban", json={}).status_code == 401


def test_report_list_detail_and_history(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 3)
    code, seats = room_with(users)
    report(users[1][0], code, seats[0][0], seats[1][1], reason="spam")
    report(users[2][0], code, seats[0][0], seats[2][1], reason="content", comment="картинка")
    admin = admin_client(app)
    lst = admin.get("/admin/api/reports?status=open").get_json()
    assert lst["total"] == 2 and lst["openCount"] == 2
    assert lst["reports"][0]["reportedTotal"] == 2
    rid = lst["reports"][0]["id"]
    d = admin.get(f"/admin/api/reports/{rid}").get_json()
    assert d["report"]["reasonText"] in mod.REASONS.values()
    assert len(d["history"]) == 1 and "_files" not in d["snapshot"]
    assert d["reported"]["id"] == users[0][1]
    admin.post(f"/admin/api/reports/{rid}/dismiss", json={})
    assert admin.get("/admin/api/reports?status=closed").get_json()["total"] == 1
    assert admin.get("/admin/api/reports?status=open").get_json()["openCount"] == 1


def test_settings_autoban_days(client, raw_db):
    app = client.application
    admin = admin_client(app)
    assert admin.get("/admin/api/moderation-settings").get_json()["autobanDays"] == 7
    assert admin.put("/admin/api/moderation-settings", json={"autobanDays": 3}).get_json()["autobanDays"] == 3
    users = make_users(app, raw_db, 4)
    code, seats = room_with(users)
    for i in (1, 2, 3):
        report(users[i][0], code, seats[0][0], seats[i][1])
    ban = raw_db.execute("SELECT until, created_at FROM user_bans").fetchone()
    assert ban["until"] and ban["until"] > ban["created_at"]
    assert raw_db.execute("SELECT julianday(until) - julianday(created_at) AS d FROM user_bans").fetchone()["d"] < 3.1


def test_snapshot_reverse_copies_audio_and_cleanup(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 3)
    code, seats = room_with(users, path="/api/reverse/rooms")
    room_id = raw_db.execute("SELECT id FROM rooms WHERE code = ?", (code,)).fetchone()["id"]
    from server.rooms_common import UPLOAD_DIR
    with open(os.path.join(UPLOAD_DIR, "orig-test.wav"), "wb") as f:
        f.write(b"RIFFfakewav")
    phrase = raw_db.execute("SELECT id, text FROM reverse_phrases LIMIT 1").fetchone()
    raw_db.execute(
        """INSERT INTO reverse_rounds (id, room_id, round_number, speaker_id, imitator_id, phrase_id, options_json,
           correct_index, original_file) VALUES ('r1', ?, 1, ?, ?, ?, '["а","б","в"]', 1, 'orig-test.wav')""",
        (room_id, seats[0][0], seats[1][0], phrase["id"]),
    )
    raw_db.commit()
    assert report(users[1][0], code, seats[0][0], seats[1][1], reason="content").status_code == 200
    row = raw_db.execute("SELECT * FROM reports").fetchone()
    snap = json.loads(row["snapshot_json"])
    r1 = snap["rounds"][0]
    assert r1["phrase"] == phrase["text"] and r1["correctIndex"] == 1
    copy = r1["audio"]["original"]
    assert copy and os.path.isfile(os.path.join(mod.REPORTS_DIR, copy))
    admin = admin_client(app)
    got = admin.get(f"/admin/api/reports/file/{copy}")
    assert got.status_code == 200 and got.data == b"RIFFfakewav"
    assert app.test_client().get(f"/admin/api/reports/file/{copy}").status_code == 401

    # комната удалилась — снимок остался; закрытая жалоба старше 30 дней чистится вместе с файлом
    from server.rooms_common import delete_room_and_files
    delete_room_and_files(raw_db, raw_db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone())
    assert os.path.isfile(os.path.join(mod.REPORTS_DIR, copy))
    rid = row["id"]
    admin.post(f"/admin/api/reports/{rid}/dismiss", json={})
    assert mod.cleanup_closed_reports(raw_db) == 0
    raw_db.execute("UPDATE reports SET closed_at = datetime('now', '-31 days') WHERE id = ?", (rid,))
    raw_db.commit()
    assert mod.cleanup_closed_reports(raw_db) == 1
    assert not os.path.exists(os.path.join(mod.REPORTS_DIR, copy))
    assert raw_db.execute("SELECT COUNT(*) AS n FROM reports").fetchone()["n"] == 0


def test_open_reports_are_not_cleaned(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 2)
    code, seats = room_with(users)
    report(users[1][0], code, seats[0][0], seats[1][1])
    raw_db.execute("UPDATE reports SET created_at = datetime('now', '-90 days')")
    raw_db.commit()
    assert mod.cleanup_closed_reports(raw_db) == 0


def test_snapshot_mirage_and_daily_limit(client, raw_db):
    app = client.application
    users = make_users(app, raw_db, 4)
    code, seats = room_with(users, path="/api/mirage/rooms")
    assert client.post(f"/api/mirage/rooms/{code}/start", json={"token": seats[0][1]}).status_code in (200, 400, 403)
    assert report(users[1][0], code, seats[2][0], seats[1][1]).status_code == 200
    snap = json.loads(raw_db.execute("SELECT snapshot_json FROM reports").fetchone()["snapshot_json"])
    assert snap["gameType"] == "mirage" and "snapshotError" not in snap
    # дневной лимит жалоб от одного человека
    for i in range(mod.MAX_REPORTS_PER_DAY):
        raw_db.execute(
            "INSERT INTO reports (reporter_user_id, reported_user_id, reason, room_code, reported_name) "
            "VALUES (?, ?, 'spam', ?, ?)", (users[1][1], users[2][1], f"Z{i}", f"n{i}"))
    raw_db.commit()
    assert report(users[1][0], code, seats[3][0], seats[1][1]).status_code == 429
