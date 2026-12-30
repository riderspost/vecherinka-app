"""Значки друзей в лобби/итогах, «＋ В друзья» из игры и приглашения друзей «в сети» в удалённые игры."""

import time

from tests.test_auth import get_code, register


def login(client, raw_db, email):
    register(client, email=email)
    client.post("/api/auth/verify-email", json={"email": email, "code": get_code(raw_db, email)})
    return raw_db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]


def user(app, raw_db, email):
    c = app.test_client()
    return c, login(c, raw_db, email)


def make_friends(raw_db, a, b):
    for x, y in ((a, b), (b, a)):
        raw_db.execute("INSERT OR IGNORE INTO friendships (user_id, friend_id) VALUES (?, ?)", (x, y))
    raw_db.commit()


def set_seen(raw_db, uid, ago=0):
    raw_db.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (time.time() - ago, uid))
    raw_db.commit()


def new_room(client, path="/api/rooms", name="Хост", emoji="🦊"):
    return client.post(path, json={"name": name, "avatarType": "emoji", "avatarValue": emoji}).get_json()


def join(client, code, name, emoji):
    r = client.post(f"/api/rooms/{code}/join", json={"name": name, "avatarType": "emoji", "avatarValue": emoji})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def players_of(client, code, token):
    return {p["name"]: p for p in client.get(f"/api/rooms/{code}/state?token={token}").get_json()["players"]}


# ---- значки ----


def test_badges_friend_account_guest_and_me(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    acc_c, _ = user(app, raw_db, "acc@example.com")
    guest_c = app.test_client()
    make_friends(raw_db, host_id, friend_id)

    room = new_room(host_c)
    code = room["code"]
    join(friend_c, code, "Друг", "🐼")
    join(acc_c, code, "Аккаунт", "🐯")
    join(guest_c, code, "Гость", "🐸")

    seen = players_of(host_c, code, room["token"])
    assert seen["Хост"]["relation"] == "me"
    assert seen["Друг"]["relation"] == "friend"
    assert seen["Аккаунт"]["relation"] == "account" and seen["Аккаунт"]["requested"] is False
    assert seen["Гость"]["relation"] == "guest"
    # чужие user_id наружу не уходят
    assert "userId" not in seen["Друг"] and "user_id" not in seen["Друг"]


def test_a_guest_sees_everybody_without_badges_of_friendship(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = new_room(host_c)
    guest_c = app.test_client()
    g = join(guest_c, room["code"], "Гость", "🐸")
    seen = players_of(guest_c, room["code"], g["token"])
    assert seen["Хост"]["relation"] == "account"  # аккаунт виден гостю, но добавить себя он не сможет
    assert seen["Гость"]["relation"] == "me"


def test_badges_in_reverse_and_mirage_lobbies(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    make_friends(raw_db, host_id, friend_id)
    for path, kind in (("/api/reverse/rooms", "reverse"), ("/api/mirage/rooms", "mirage")):
        room = host_c.post(path, json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
        j = friend_c.post(
            f"/api/rooms/{room['code']}/join", json={"name": "Друг", "avatarType": "emoji", "avatarValue": "🐼"}
        )
        assert j.status_code == 200
        st = host_c.get(f"/api/{kind}/rooms/{room['code']}/state?token={room['token']}").get_json()
        rel = {p["name"]: p["relation"] for p in st["players"]}
        assert rel == {"Хост": "me", "Друг": "friend"}


# ---- «＋ В друзья» ----


def test_befriend_from_the_room(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, other_id = user(app, raw_db, "other@example.com")
    room = new_room(host_c)
    code = room["code"]
    other = join(other_c, code, "Другой", "🐼")

    r = host_c.post(f"/api/rooms/{code}/players/{other['playerId']}/befriend", json={"token": room["token"]})
    assert r.status_code == 200 and r.get_json()["status"] == "requested"
    row = raw_db.execute("SELECT * FROM friend_requests WHERE from_user_id = ?", (host_id,)).fetchone()
    assert row["to_user_id"] == other_id
    assert players_of(host_c, code, room["token"])["Другой"]["requested"] is True
    # повторный тап ничего не плодит
    host_c.post(f"/api/rooms/{code}/players/{other['playerId']}/befriend", json={"token": room["token"]})
    assert raw_db.execute("SELECT COUNT(*) AS n FROM friend_requests").fetchone()["n"] == 1


def test_befriend_rules(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = new_room(host_c)
    code = room["code"]
    guest_c = app.test_client()
    guest = join(guest_c, code, "Гость", "🐸")
    other_c, _ = user(app, raw_db, "other@example.com")
    other = join(other_c, code, "Другой", "🐼")

    def go(c, token, pid):
        return c.post(f"/api/rooms/{code}/players/{pid}/befriend", json={"token": token})

    assert go(host_c, room["token"], guest["playerId"]).status_code == 400  # гостя добавить нельзя
    assert go(guest_c, guest["token"], other["playerId"]).status_code == 403  # гость сам не может
    assert go(host_c, room["token"], room["playerId"]).status_code == 400  # себя нельзя
    assert go(host_c, "nobody", other["playerId"]).status_code == 403
    assert go(host_c, room["token"], "nobody").status_code == 404


def test_a_counter_request_makes_friends(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, other_id = user(app, raw_db, "other@example.com")
    room = new_room(host_c)
    code = room["code"]
    other = join(other_c, code, "Другой", "🐼")
    host_pid = room["playerId"]
    host_c.post(f"/api/rooms/{code}/players/{other['playerId']}/befriend", json={"token": room["token"]})
    r = other_c.post(f"/api/rooms/{code}/players/{host_pid}/befriend", json={"token": other["token"]})
    assert r.get_json()["status"] == "friend"
    assert players_of(host_c, code, room["token"])["Другой"]["relation"] == "friend"


# ---- приглашения ----


def setup_lobby(client, raw_db, path="/api/rooms", friends_online=(True,)):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    room = host_c.post(path, json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
    friends = []
    for i, online in enumerate(friends_online):
        c, uid = user(app, raw_db, f"f{i}@example.com")
        make_friends(raw_db, host_id, uid)
        set_seen(raw_db, uid, 5 if online else 3600)
        friends.append((c, uid))
    return host_c, host_id, room, friends


def test_invitable_lists_online_first_and_hides_those_already_inside(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db, friends_online=(False, True, True))
    code = room["code"]
    join(friends[2][0], code, "Вошёл", "🐼")
    res = host_c.get(f"/api/rooms/{code}/invitable?token={room['token']}").get_json()["friends"]
    assert [f["online"] for f in res] == [True, False]
    assert {f["userId"] for f in res} == {friends[0][1], friends[1][1]}


def test_invite_then_the_friend_sees_it_and_enters(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    code = room["code"]
    fc, fid = friends[0]
    assert fc.get("/api/invites").get_json()["invites"] == []
    r = host_c.post(f"/api/rooms/{code}/invite", json={"token": room["token"], "userIds": [fid]})
    assert r.status_code == 200 and r.get_json()["invited"] == 1
    inv = fc.get("/api/invites").get_json()["invites"]
    assert len(inv) == 1 and inv[0]["code"] == code and inv[0]["gameType"] == "sentence"
    assert inv[0]["fromName"] == "Хост" and inv[0]["playerCount"] == 1
    # после повторного приглашения строка одна
    host_c.post(f"/api/rooms/{code}/invite", json={"token": room["token"], "userIds": [fid]})
    assert raw_db.execute("SELECT COUNT(*) AS n FROM game_invites").fetchone()["n"] == 1
    # зашёл в игру: приглашение пропало
    join(fc, code, "Друг", "🐼")
    assert fc.get("/api/invites").get_json()["invites"] == []


def test_only_online_friends_can_be_invited(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db, friends_online=(False,))
    r = host_c.post(f"/api/rooms/{room['code']}/invite", json={"token": room["token"], "userIds": [friends[0][1]]})
    assert r.status_code == 409
    # и не друзей
    stranger_c, stranger_id = user(client.application, raw_db, "stranger@example.com")
    set_seen(raw_db, stranger_id)
    r = host_c.post(f"/api/rooms/{room['code']}/invite", json={"token": room["token"], "userIds": [stranger_id]})
    assert r.status_code == 409
    assert raw_db.execute("SELECT COUNT(*) AS n FROM game_invites").fetchone()["n"] == 0


def test_invites_only_for_remote_games_in_the_lobby(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    code, fid = room["code"], friends[0][1]
    # игра на одном телефоне
    fanty = host_c.post(
        "/api/fanty/rooms",
        json={
            "name": "Х",
            "avatarType": "emoji",
            "avatarValue": "🦊",
            "deviceMode": "local",
            "gameMode": "truth_or_dare",
            "location": "apartment",
            "categories": ["basic"],
        },
    ).get_json()
    r = host_c.post(f"/api/rooms/{fanty['code']}/invite", json={"token": fanty["token"], "userIds": [fid]})
    assert r.status_code == 400
    # игра уже началась
    for i in range(3):
        c = client.application.test_client()
        join(c, code, f"И{i}", ["🐼", "🐯", "🐸"][i])
    assert host_c.post(f"/api/rooms/{code}/start", json={"token": room["token"]}).status_code == 200
    r = host_c.post(f"/api/rooms/{code}/invite", json={"token": room["token"], "userIds": [fid]})
    assert r.status_code == 409
    assert friends[0][0].get("/api/invites").get_json()["invites"] == []


def test_a_guest_cannot_invite(client, raw_db):
    host_c, _ = user(client.application, raw_db, "host@example.com")
    guest_c = client.application.test_client()
    room = new_room(guest_c)
    r = guest_c.get(f"/api/rooms/{room['code']}/invitable?token={room['token']}")
    assert r.status_code == 403


def test_only_the_host_can_invite(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db, friends_online=(True, True))
    code = room["code"]
    fc, fid = friends[0]
    other_c, other_id = friends[1]
    joined = join(other_c, code, "Гость", "🐼")
    r = other_c.get(f"/api/rooms/{code}/invitable?token={joined['token']}")
    assert r.status_code == 403
    r = other_c.post(f"/api/rooms/{code}/invite", json={"token": joined["token"], "userIds": [fid]})
    assert r.status_code == 403
    assert raw_db.execute("SELECT COUNT(*) AS n FROM game_invites").fetchone()["n"] == 0


def test_dismiss_and_expiry(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    code = room["code"]
    fc, fid = friends[0]
    host_c.post(f"/api/rooms/{code}/invite", json={"token": room["token"], "userIds": [fid]})
    inv_id = fc.get("/api/invites").get_json()["invites"][0]["id"]
    # чужое приглашение закрыть нельзя
    other_c, _ = user(client.application, raw_db, "x@example.com")
    other_c.post(f"/api/invites/{inv_id}/dismiss")
    assert len(fc.get("/api/invites").get_json()["invites"]) == 1
    fc.post(f"/api/invites/{inv_id}/dismiss")
    assert fc.get("/api/invites").get_json()["invites"] == []
    # старое приглашение не показываем
    host_c.post(f"/api/rooms/{code}/invite", json={"token": room["token"], "userIds": [fid]})
    raw_db.execute("UPDATE game_invites SET created_at = created_at - 3600")
    raw_db.commit()
    assert fc.get("/api/invites").get_json()["invites"] == []


def test_invite_goes_away_with_the_room(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    host_c.post(f"/api/rooms/{room['code']}/invite", json={"token": room["token"], "userIds": [friends[0][1]]})
    host_c.post(f"/api/rooms/{room['code']}/discard", json={"token": room["token"]})
    assert friends[0][0].get("/api/invites").get_json()["invites"] == []
    assert raw_db.execute("SELECT COUNT(*) AS n FROM game_invites").fetchone()["n"] == 0


def test_polling_invites_marks_the_user_online_and_is_light(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db, friends_online=(False,))
    fc, fid = friends[0]
    fc.get("/api/invites")
    last = raw_db.execute("SELECT last_seen_at FROM users WHERE id = ?", (fid,)).fetchone()["last_seen_at"]
    assert time.time() - last < 5
    plan = raw_db.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM game_invites WHERE to_user_id = ? AND status = 'pending' AND created_at >= ?",
        (fid, 0),
    ).fetchall()
    assert any("idx_game_invites_to" in r["detail"] for r in plan)


def test_decline_hides_the_invite_and_blocks_a_new_one(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    code, tok = room["code"], room["token"]
    fc, fid = friends[0]
    host_c.post(f"/api/rooms/{code}/invite", json={"token": tok, "userIds": [fid]})
    row = host_c.get(f"/api/rooms/{code}/invitable?token={tok}").get_json()["friends"][0]
    assert row["inviteState"] == "pending" and row["canInvite"] is False
    assert host_c.get(f"/api/rooms/{code}/invite-declines?token={tok}").get_json()["declines"] == []
    inv_id = fc.get("/api/invites").get_json()["invites"][0]["id"]
    # чужой отказ не проходит
    other_c, _ = user(client.application, raw_db, "x@example.com")
    other_c.post(f"/api/invites/{inv_id}/decline")
    assert len(fc.get("/api/invites").get_json()["invites"]) == 1
    assert fc.post(f"/api/invites/{inv_id}/decline").status_code == 200
    assert fc.get("/api/invites").get_json()["invites"] == []
    row = host_c.get(f"/api/rooms/{code}/invitable?token={tok}").get_json()["friends"][0]
    assert row["inviteState"] == "declined" and row["canInvite"] is False
    assert len(host_c.get(f"/api/rooms/{code}/invite-declines?token={tok}").get_json()["declines"]) == 1
    # повторно позвать нельзя, и приглашение не оживает
    r = host_c.post(f"/api/rooms/{code}/invite", json={"token": tok, "userIds": [fid]})
    assert r.status_code == 409
    assert fc.get("/api/invites").get_json()["invites"] == []
    # в другую игру хоста позвать можно
    room2 = host_c.post("/api/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
    r = host_c.post(f"/api/rooms/{room2['code']}/invite", json={"token": room2["token"], "userIds": [fid]})
    assert r.status_code == 200


def test_silence_is_not_a_decline_but_two_invites_is_the_limit(client, raw_db):
    host_c, _, room, friends = setup_lobby(client, raw_db)
    code, tok = room["code"], room["token"]
    fid = friends[0][1]
    body = {"token": tok, "userIds": [fid]}

    def expire():
        raw_db.execute("UPDATE game_invites SET created_at = created_at - 3600")
        raw_db.commit()

    host_c.post(f"/api/rooms/{code}/invite", json=body)
    expire()
    row = host_c.get(f"/api/rooms/{code}/invitable?token={tok}").get_json()["friends"][0]
    assert row["inviteState"] == "noanswer" and row["canInvite"] is True
    assert host_c.post(f"/api/rooms/{code}/invite", json=body).status_code == 200  # второй раз
    expire()
    row = host_c.get(f"/api/rooms/{code}/invitable?token={tok}").get_json()["friends"][0]
    assert row["inviteState"] == "noanswer" and row["canInvite"] is False
    assert host_c.post(f"/api/rooms/{code}/invite", json=body).status_code == 409
