"""Онлайн: видимость игры, список открытых игр, блокировки, приватность, реванш."""

import time

from tests.test_game_friends import join, login, make_friends, new_room, players_of, set_seen, user

REVERSE = "/api/reverse/rooms"
MIRAGE = "/api/mirage/rooms"


def make_room(client, path="/api/rooms", visibility="open", emoji="🦊", name="Ведущий", **extra):
    payload = {"name": name, "avatarType": "emoji", "avatarValue": emoji, "visibility": visibility, **extra}
    return client.post(path, json=payload)


def listing(client, game=None):
    url = "/api/online/games" + (f"?game={game}" if game else "")
    return client.get(url)


# ---- создание ----


def test_default_visibility_is_by_code(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    code = new_room(c)["code"]
    assert raw_db.execute("SELECT visibility FROM rooms WHERE code = ?", (code,)).fetchone()[0] == "code"


def test_unknown_visibility_falls_back_to_code(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    r = make_room(c, visibility="whatever")
    assert r.status_code == 200
    assert raw_db.execute("SELECT visibility FROM rooms WHERE code = ?", (r.get_json()["code"],)).fetchone()[0] == "code"


def test_open_and_friends_games_need_an_account(client):
    for vis in ("open", "friends"):
        r = make_room(client, visibility=vis)
        assert r.status_code == 401


def test_open_game_in_every_remote_game(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    for path in ("/api/rooms", REVERSE, MIRAGE):
        r = make_room(c, path)
        assert r.status_code == 200, (path, r.get_json())
        tok = r.get_json()
        state_url = {
            "/api/rooms": "/api/rooms/{c}/state",
            REVERSE: "/api/reverse/rooms/{c}/state",
            MIRAGE: "/api/mirage/rooms/{c}/state",
        }[path].format(c=tok["code"])
        room = c.get(f"{state_url}?token={tok['token']}").get_json()["room"]
        assert room["visibility"] == "open" and room["maxPlayers"] == {"/api/rooms": 16, REVERSE: 12, MIRAGE: 8}[path]


def test_mirage_one_room_is_always_by_code(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    r = make_room(c, MIRAGE, oneRoom=True)
    assert r.status_code == 200
    assert raw_db.execute("SELECT visibility FROM rooms WHERE code = ?", (r.get_json()["code"],)).fetchone()[0] == "code"


# ---- список ----


def test_list_needs_login(client):
    assert listing(client).status_code == 401


def test_list_shows_open_lobbies_only(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    viewer_c, _ = user(app, raw_db, "viewer@example.com")
    opened = make_room(host_c).get_json()
    make_room(host_c, REVERSE, visibility="code")
    make_room(host_c, MIRAGE, visibility="friends")

    games = listing(viewer_c).get_json()
    assert [g["code"] for g in games["games"]] == [opened["code"]]
    g = games["games"][0]
    assert g["gameType"] == "sentence" and g["players"] == 1 and g["maxPlayers"] == 16
    assert g["hostName"] == "Ведущий" and g["hostIsFriend"] is False
    assert "hostUserId" not in g and "userId" not in g
    assert games["counts"] == {"sentence": 1}


def test_list_filter_by_game_and_counts(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    viewer_c, _ = user(app, raw_db, "viewer@example.com")
    make_room(host_c, "/api/rooms")
    make_room(host_c, REVERSE)
    only = listing(viewer_c, "reverse").get_json()
    assert [g["gameType"] for g in only["games"]] == ["reverse"]
    assert only["counts"] == {"sentence": 1, "reverse": 1}


def test_list_hides_started_full_stale_and_own_games(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    viewer_c, _ = user(app, raw_db, "viewer@example.com")
    started = make_room(host_c).get_json()
    full = make_room(host_c, emoji="🐼", maxPlayers=8).get_json()
    stale = make_room(host_c, emoji="🐯").get_json()
    mine = make_room(viewer_c, emoji="🐸").get_json()
    raw_db.execute("UPDATE rooms SET status = 'answering' WHERE code = ?", (started["code"],))
    raw_db.execute(
        "UPDATE rooms SET last_active_at = datetime('now', '-10 minutes') WHERE code = ?", (stale["code"],)
    )
    fid = raw_db.execute("SELECT id FROM rooms WHERE code = ?", (full["code"],)).fetchone()[0]
    for i in range(7):
        raw_db.execute(
            "INSERT INTO players (id, room_id, token, name) VALUES (?, ?, ?, ?)", (f"p{i}", fid, f"t{i}", f"И{i}")
        )
    raw_db.commit()
    own = listing(viewer_c).get_json()["games"]
    assert [(g["code"], g["mine"]) for g in own] == [(mine["code"], True)]  # чужие скрыты, своя видна с пометкой


def test_list_marks_friends(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    viewer_c, viewer_id = user(app, raw_db, "viewer@example.com")
    make_friends(raw_db, host_id, viewer_id)
    make_room(host_c)
    g = listing(viewer_c).get_json()["games"][0]
    assert g["hostIsFriend"] is True and g["friendsInside"] == 1


# ---- вход ----


def test_join_open_game_needs_account(client, raw_db):
    host_c, _ = user(client.application, raw_db, "host@example.com")
    code = make_room(host_c).get_json()["code"]
    r = client.application.test_client().post(
        f"/api/rooms/{code}/join", json={"name": "Гость", "avatarType": "emoji", "avatarValue": "🐸"}
    )
    assert r.status_code == 401


def test_join_open_game_and_capacity(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    code = make_room(host_c, maxPlayers=8).get_json()["code"]
    emojis = ["🐼", "🐯", "🐸", "🐙", "🦄", "🐵", "🐧"]
    for i, e in enumerate(emojis):
        c, _ = user(app, raw_db, f"p{i}@example.com")
        join(c, code, f"Игрок{i}", e)
    late_c, _ = user(app, raw_db, "late@example.com")
    r = late_c.post(f"/api/rooms/{code}/join", json={"name": "Поздний", "avatarType": "emoji", "avatarValue": "🦊"})
    assert r.status_code == 409


def test_friends_only_game(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    stranger_c, _ = user(app, raw_db, "stranger@example.com")
    make_friends(raw_db, host_id, friend_id)
    code = make_room(host_c, visibility="friends").get_json()["code"]
    assert join(friend_c, code, "Друг", "🐼")
    assert listing(stranger_c).get_json()["games"] == []  # в списке игру видят только друзья
    r = stranger_c.post(f"/api/rooms/{code}/join", json={"name": "Чужой", "avatarType": "emoji", "avatarValue": "🐯"})
    assert r.status_code == 200  # а по ссылке ведущего заходит любой


def test_code_games_stay_open_for_guests(client, raw_db):
    host_c, _ = user(client.application, raw_db, "host@example.com")
    code = new_room(host_c)["code"]
    guest = client.application.test_client()
    assert join(guest, code, "Гость", "🐸")


# ---- блокировки ----


def test_block_hides_games_both_ways_and_can_be_undone(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    viewer_c, viewer_id = user(app, raw_db, "viewer@example.com")
    room = make_room(host_c).get_json()
    code = room["code"]
    other = join(viewer_c, code, "Зритель", "🐼")

    r = host_c.post(f"/api/rooms/{code}/players/{other['playerId']}/block", json={"token": room["token"]})
    assert r.status_code == 200
    assert raw_db.execute("SELECT COUNT(*) FROM user_blocks WHERE user_id = ? AND blocked_id = ?", (host_id, viewer_id)).fetchone()[0] == 1

    # заблокированный в чужие игры не заходит, а блокирующий не видит его игры
    third_c, _ = user(app, raw_db, "third@example.com")
    his = make_room(viewer_c, emoji="🐯").get_json()
    assert [g["code"] for g in listing(host_c).get_json()["games"] if not g["mine"]] == []
    assert all(g["code"] != code for g in listing(viewer_c).get_json()["games"] if not g["mine"])
    code2 = make_room(host_c, emoji="🦊").get_json()["code"]
    r = viewer_c.post(f"/api/rooms/{code2}/join", json={"name": "Зритель", "avatarType": "emoji", "avatarValue": "🐼"})
    assert r.status_code == 403
    # у третьего человека ничего не изменилось
    assert join(third_c, code2, "Третий", "🐸")
    assert his["code"]

    blocks = host_c.get("/api/blocks").get_json()["blocks"]
    assert len(blocks) == 1 and blocks[0]["name"] and "userId" not in blocks[0]
    assert host_c.post(f"/api/blocks/{blocks[0]['id']}/remove").status_code == 200
    assert host_c.get("/api/blocks").get_json()["blocks"] == []


def test_block_rules(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = make_room(host_c, visibility="code").get_json()
    code = room["code"]
    guest_c = app.test_client()
    guest = join(guest_c, code, "Гость", "🐸")
    other_c, _ = user(app, raw_db, "other@example.com")
    other = join(other_c, code, "Другой", "🐼")

    def go(c, token, pid):
        return c.post(f"/api/rooms/{code}/players/{pid}/block", json={"token": token})

    assert go(host_c, room["token"], guest["playerId"]).status_code == 400  # у гостя нет аккаунта
    assert go(host_c, room["token"], room["playerId"]).status_code == 400  # себя нельзя
    assert go(guest_c, guest["token"], other["playerId"]).status_code == 403  # гость не блокирует
    assert go(host_c, "nobody", other["playerId"]).status_code == 403


def test_block_keeps_friendship_but_stops_requests_and_invites(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, other_id = user(app, raw_db, "other@example.com")
    make_friends(raw_db, host_id, other_id)
    set_seen(raw_db, other_id, 5)
    room = new_room(host_c)
    other = join(other_c, room["code"], "Другой", "🐼")
    host_c.post(f"/api/rooms/{room['code']}/players/{other['playerId']}/block", json={"token": room["token"]})
    # дружба на месте, у блокирующего друг помечен, у заблокированного пометки нет
    assert raw_db.execute("SELECT COUNT(*) FROM friendships").fetchone()[0] == 2
    mine = host_c.get("/api/friends").get_json()["friends"]
    assert len(mine) == 1 and mine[0]["blocked"] is True and mine[0]["blockId"]
    theirs = other_c.get("/api/friends").get_json()["friends"]
    assert len(theirs) == 1 and theirs[0]["blocked"] is False
    assert players_of(host_c, room["code"], room["token"])["Другой"]["blocked"] is True
    assert "blocked" not in players_of(other_c, room["code"], other["token"])["Хост"]
    # новых запросов нет в обе стороны
    r = other_c.post(f"/api/rooms/{room['code']}/players/{room['playerId']}/befriend", json={"token": other["token"]})
    assert r.status_code == 400
    # приглашения не создаются: ни блокирующий, ни заблокированный друг друга не зовут
    rev = new_room(host_c, "/api/reverse/rooms")
    assert host_c.get(f"/api/rooms/{rev['code']}/invitable?token={rev['token']}").get_json()["friends"] == []
    assert host_c.post(f"/api/rooms/{rev['code']}/invite", json={"token": rev["token"], "userIds": [other_id]}).status_code == 409
    rev2 = new_room(other_c, "/api/reverse/rooms")
    assert other_c.get(f"/api/rooms/{rev2['code']}/invitable?token={rev2['token']}").get_json()["friends"] == []
    # разблокировали: друг снова в списке для приглашений
    host_c.post(f"/api/blocks/{mine[0]['blockId']}/remove")
    assert host_c.get("/api/friends").get_json()["friends"][0]["blocked"] is False
    assert len(host_c.get(f"/api/rooms/{rev['code']}/invitable?token={rev['token']}").get_json()["friends"]) == 1


def test_unblock_from_player_card_and_pending_invite_hidden(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, other_id = user(app, raw_db, "other@example.com")
    make_friends(raw_db, host_id, other_id)
    set_seen(raw_db, host_id, 5)
    set_seen(raw_db, other_id, 5)
    rev = new_room(other_c, "/api/reverse/rooms")
    assert other_c.post(f"/api/rooms/{rev['code']}/invite", json={"token": rev["token"], "userIds": [host_id]}).status_code == 200
    assert len(host_c.get("/api/invites").get_json()["invites"]) == 1
    # хост блокирует друга: уже висящее приглашение пропадает
    room = new_room(host_c)
    other = join(other_c, room["code"], "Другой", "🐼")
    host_c.post(f"/api/rooms/{room['code']}/players/{other['playerId']}/block", json={"token": room["token"]})
    assert host_c.get("/api/invites").get_json()["invites"] == []
    r = host_c.post(f"/api/rooms/{room['code']}/players/{other['playerId']}/unblock", json={"token": room["token"]})
    assert r.status_code == 200
    assert raw_db.execute("SELECT COUNT(*) FROM user_blocks").fetchone()[0] == 0
    assert len(host_c.get("/api/invites").get_json()["invites"]) == 1
    assert host_c.post(f"/api/rooms/{room['code']}/players/{other['playerId']}/unblock", json={"token": "nobody"}).status_code == 403


def test_blocked_friend_cannot_join_friends_only_game(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, other_id = user(app, raw_db, "other@example.com")
    make_friends(raw_db, host_id, other_id)
    room = make_room(host_c, visibility="friends").get_json()
    raw_db.execute("INSERT INTO user_blocks (user_id, blocked_id) VALUES (?, ?)", (host_id, other_id))
    raw_db.commit()
    r = other_c.post(f"/api/rooms/{room['code']}/join", json={"name": "Другой", "avatarType": "emoji", "avatarValue": "🐼"})
    assert r.status_code == 403
    assert all(g["code"] != room["code"] for g in listing(other_c).get_json()["games"])


# ---- приватность ----


def test_privacy_invite_policy(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    make_friends(raw_db, host_id, friend_id)
    raw_db.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (time.time(), friend_id))
    raw_db.commit()
    room = new_room(host_c, "/api/reverse/rooms")
    room_url = f"/api/rooms/{room['code']}/invite"

    assert friend_c.get("/api/privacy").get_json()["invitePolicy"] == "friends"
    assert friend_c.post("/api/privacy", json={"invitePolicy": "bogus"}).status_code == 400
    assert friend_c.post("/api/privacy", json={"invitePolicy": "nobody"}).get_json()["invitePolicy"] == "nobody"
    r = host_c.post(room_url, json={"token": room["token"], "userIds": [friend_id]})
    assert r.status_code == 409  # приглашение не дошло

    friend_c.post("/api/privacy", json={"invitePolicy": "friends"})
    raw_db.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (time.time(), friend_id))
    raw_db.commit()
    r = host_c.post(room_url, json={"token": room["token"], "userIds": [friend_id]})
    assert r.status_code == 200 and r.get_json()["invited"] == 1


def test_privacy_needs_login(client):
    assert client.get("/api/privacy").status_code == 401


# ---- «игр: N» ----


def test_players_carry_games_played_in_open_games_only(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    other_c, _ = user(app, raw_db, "other@example.com")
    raw_db.execute(
        "INSERT INTO game_history (id, room_id, game_type, finished_at) VALUES (1, 'old', 'sentence', datetime('now'))"
    )
    raw_db.execute(
        "INSERT INTO game_history_players (history_id, user_id, name, finished_at) VALUES (1, ?, 'Хост', datetime('now'))",
        (host_id,),
    )
    raw_db.commit()
    room = make_room(host_c).get_json()
    join(other_c, room["code"], "Другой", "🐼")
    seen = players_of(other_c, room["code"], raw_db.execute(
        "SELECT token FROM players WHERE name = 'Другой'").fetchone()[0])
    assert seen["Ведущий"]["games"] == 1 and seen["Другой"]["games"] == 0
    closed = new_room(host_c, emoji="🐯")
    assert "games" not in players_of(host_c, closed["code"], closed["token"])["Хост"]


# ---- «Сыграть ещё раз» ----


def test_rematch_is_for_the_host_and_seats_everybody_at_once(client, raw_db):
    import time

    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    other_c, _ = user(app, raw_db, "other@example.com")
    gone_c, _ = user(app, raw_db, "gone@example.com")
    room = make_room(host_c, REVERSE).get_json()
    code = room["code"]
    other = join(other_c, code, "Другой", "🐼")
    join(gone_c, code, "Ушедший", "🐸")
    raw_db.execute("UPDATE players SET last_seen_at = ? WHERE name != 'Ушедший'", (time.time(),))
    raw_db.execute("UPDATE players SET last_seen_at = ? WHERE name = 'Ушедший'", (time.time() - 600,))
    raw_db.commit()

    r = host_c.post(f"/api/rooms/{code}/rematch", json={"token": room["token"]})
    assert r.status_code == 409  # пока игра идёт, повторять нечего

    raw_db.execute("UPDATE rooms SET status = 'finished' WHERE code = ?", (code,))
    raw_db.commit()
    # не ведущему нельзя
    assert other_c.post(f"/api/rooms/{code}/rematch", json={"token": other["token"]}).status_code == 403
    first = host_c.post(f"/api/rooms/{code}/rematch", json={"token": room["token"]}).get_json()
    assert first["code"] != code
    new = raw_db.execute("SELECT * FROM rooms WHERE code = ?", (first["code"],)).fetchone()
    assert new["visibility"] == "open" and new["game_type"] == "reverse" and new["status"] == "lobby"
    names = {r[0] for r in raw_db.execute("SELECT name FROM players WHERE room_id = ?", (new["id"],)).fetchall()}
    assert names == {"Ведущий", "Другой"}  # тот, кто пропал с итогов, места не получил
    # повторное нажатие не плодит места
    host_c.post(f"/api/rooms/{code}/rematch", json={"token": room["token"]})
    assert raw_db.execute("SELECT COUNT(*) FROM players WHERE room_id = ?", (new["id"],)).fetchone()[0] == 2
    # остальным в состоянии старой игры сказано, куда идти, и выдан их новый токен
    st = other_c.get(f"/api/reverse/rooms/{code}/state?token={other['token']}").get_json()
    assert st["room"]["rematch"]["code"] == first["code"]
    nt = st["room"]["rematch"]["token"]
    assert other_c.get(f"/api/reverse/rooms/{first['code']}/state?token={nt}").status_code == 200


def test_rematch_only_for_remote_players_of_a_finished_game(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = new_room(host_c)
    raw_db.execute("UPDATE rooms SET status = 'final_results' WHERE code = ?", (room["code"],))
    raw_db.commit()
    assert host_c.post(f"/api/rooms/{room['code']}/rematch", json={"token": "x"}).status_code == 403
    assert host_c.post(f"/api/rooms/{room['code']}/rematch", json={"token": room["token"]}).status_code == 200


def test_mirage_sit_together_is_only_by_code(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    room = make_room(c, MIRAGE).get_json()
    r = c.post(f"/api/mirage/rooms/{room['code']}/settings", json={"token": room["token"], "oneRoom": True})
    assert r.status_code == 400
    again = make_room(c, MIRAGE, visibility="code", emoji="🐯").get_json()
    ok = c.post(f"/api/mirage/rooms/{again['code']}/settings", json={"token": again["token"], "oneRoom": True})
    assert ok.status_code == 200


# ---- бан ----


def test_a_banned_player_cannot_use_open_games_but_can_play_by_code(client, raw_db):
    from server import moderation

    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    bad_c, bad_id = user(app, raw_db, "bad@example.com")
    code = make_room(host_c).get_json()["code"]
    moderation.ban_user(raw_db, bad_id, "admin")
    raw_db.commit()

    assert make_room(bad_c).status_code == 403
    r = bad_c.post(f"/api/rooms/{code}/join", json={"name": "Плохой", "avatarType": "emoji", "avatarValue": "🐼"})
    assert r.status_code == 403
    listed = listing(bad_c).get_json()
    assert listed["games"] == [] and listed["banned"]["permanent"] is True and "reason" not in listed["banned"]
    # по коду и с друзьями бан не мешает
    assert make_room(bad_c, visibility="code").status_code == 200
    by_code = new_room(host_c, emoji="🐯")["code"]
    assert join(bad_c, by_code, "Плохой", "🐼")


def test_own_open_game_stays_in_the_list_with_a_mark_even_when_idle(client, raw_db):
    c, _ = user(client.application, raw_db, "host@example.com")
    other_c, _ = user(client.application, raw_db, "other@example.com")
    code = make_room(c).get_json()["code"]
    raw_db.execute("UPDATE rooms SET last_active_at = datetime('now', '-20 minutes') WHERE code = ?", (code,))
    raw_db.commit()
    mine = listing(c).get_json()["games"]
    assert [(g["code"], g["mine"]) for g in mine] == [(code, True)]
    assert listing(other_c).get_json()["games"] == []  # для других простаивающая игра скрыта


def test_game_idle_for_a_few_minutes_is_still_listed(client, raw_db):
    c, _ = user(client.application, raw_db, "host@example.com")
    other_c, _ = user(client.application, raw_db, "other@example.com")
    code = make_room(c).get_json()["code"]
    raw_db.execute("UPDATE rooms SET last_active_at = datetime('now', '-4 minutes') WHERE code = ?", (code,))
    raw_db.commit()
    assert [g["code"] for g in listing(other_c).get_json()["games"]] == [code]


def test_friends_game_is_listed_for_creator_and_friends_only(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    stranger_c, _ = user(app, raw_db, "stranger@example.com")
    make_friends(raw_db, host_id, friend_id)
    code = make_room(host_c, visibility="friends").get_json()["code"]
    mine = listing(host_c).get_json()["games"]
    assert [(g["code"], g["mine"], g["visibility"]) for g in mine] == [(code, True, "friends")]
    theirs = listing(friend_c).get_json()["games"]
    assert [(g["code"], g["mine"], g["hostIsFriend"]) for g in theirs] == [(code, False, True)]
    assert listing(stranger_c).get_json()["games"] == []


def test_friends_game_not_listed_when_started_or_blocked(client, raw_db):
    app = client.application
    host_c, host_id = user(app, raw_db, "host@example.com")
    friend_c, friend_id = user(app, raw_db, "friend@example.com")
    make_friends(raw_db, host_id, friend_id)
    code = make_room(host_c, visibility="friends").get_json()["code"]
    raw_db.execute("UPDATE rooms SET status = 'playing' WHERE code = ?", (code,))
    raw_db.commit()
    assert listing(friend_c).get_json()["games"] == []


# ---- лимит игроков ----


def test_limit_is_chosen_for_open_games_only_and_kept_in_range(client, raw_db):
    c, _ = user(client.application, raw_db, "a@example.com")
    assert make_room(c, visibility="open", maxPlayers=3).status_code == 400  # Панчер: от 4
    assert make_room(c, visibility="open", maxPlayers=17).status_code == 400  # до 16
    ok = make_room(c, visibility="open", maxPlayers=6)
    assert ok.status_code == 200
    row = raw_db.execute("SELECT max_players FROM rooms WHERE code = ?", (ok.get_json()["code"],)).fetchone()
    assert row[0] == 6
    # в закрытой игре выбора нет: берётся предел игры
    closed = make_room(c, visibility="code", maxPlayers=5, emoji="🐯").get_json()
    assert raw_db.execute("SELECT max_players FROM rooms WHERE code = ?", (closed["code"],)).fetchone()[0] is None
    st = c.get(f"/api/rooms/{closed['code']}/state?token={closed['token']}").get_json()
    assert st["room"]["maxPlayers"] == 16


def test_full_game_closes_the_code_too(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = make_room(host_c, REVERSE, visibility="open", maxPlayers=2).get_json()
    other_c, _ = user(app, raw_db, "other@example.com")
    join(other_c, room["code"], "Другой", "🐼")
    third_c, _ = user(app, raw_db, "third@example.com")
    r = third_c.post(f"/api/rooms/{room['code']}/join", json={"name": "Третий", "avatarType": "emoji", "avatarValue": "🐯"})
    assert r.status_code == 409
    assert all(g["code"] != room["code"] for g in listing(third_c).get_json()["games"])


def test_closed_game_has_the_game_cap(client, raw_db):
    app = client.application
    host_c, _ = user(app, raw_db, "host@example.com")
    room = make_room(host_c, MIRAGE, visibility="code").get_json()
    for i in range(7):
        guest = app.test_client()
        join(guest, room["code"], f"И{i}", ["🐼", "🐸", "🐯", "🐵", "🐰", "🐻", "🦁"][i])
    extra = app.test_client().post(f"/api/rooms/{room['code']}/join", json={"name": "Лишний", "avatarType": "emoji", "avatarValue": "🐨"})
    assert extra.status_code == 409  # Миражи: не больше 8
