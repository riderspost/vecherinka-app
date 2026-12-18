"""История игр: итог пишется при конце игры, живёт дольше комнаты и выдаётся по 20."""

import pytest

from server import history
from tests.test_auth import get_code, register
from tests.test_fanty_game import create_fanty_room, join_fanty
from tests.test_hat import start_to_teams
from tests.test_mirage import started as mirage_started


def login(client, raw_db, email="host@example.com"):
    register(client, email=email)
    client.post("/api/auth/verify-email", json={"email": email, "code": get_code(raw_db, email)})


def hist(client, cursor=None):
    url = "/api/history" + (f"?cursor={cursor}" if cursor else "")
    resp = client.get(url)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def sentence_room(client, players=4):
    host = client.post("/api/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
    code, tokens = host["code"], [host["token"]]
    for i in range(1, players):
        r = client.application.test_client().post(
            f"/api/rooms/{code}/join", json={"name": f"И{i}", "avatarType": "emoji", "avatarValue": ["🐸", "🐼", "🐵", "🐯"][i - 1]}
        )
        tokens.append(r.get_json()["token"])
    assert client.post(f"/api/rooms/{code}/start", json={"token": tokens[0]}).status_code == 200
    return code, tokens


def reverse_room(client, players=2):
    host = client.post("/api/reverse/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
    code, tokens = host["code"], [host["token"]]
    for i in range(1, players):
        r = client.application.test_client().post(
            f"/api/rooms/{code}/join", json={"name": f"И{i}", "avatarType": "emoji", "avatarValue": ["🐸", "🐼", "🐵"][i - 1]}
        )
        tokens.append(r.get_json()["token"])
    assert client.post(f"/api/reverse/rooms/{code}/start", json={"token": tokens[0]}).status_code == 200
    return code, tokens


def test_guests_get_401(client):
    assert client.get("/api/history").status_code == 401


def test_empty_history(client, raw_db):
    login(client, raw_db)
    assert hist(client) == {"items": [], "nextCursor": None}


def test_a_game_in_progress_is_not_in_history(client, raw_db):
    login(client, raw_db)
    sentence_room(client)
    assert hist(client)["items"] == []


def test_sentence_game_ended_by_host_is_recorded_with_places(client, raw_db):
    login(client, raw_db)
    code, tokens = sentence_room(client)
    raw_db.execute(
        "UPDATE players SET total_score = CASE name WHEN 'Хост' THEN 5 WHEN 'И1' THEN 9 WHEN 'И2' THEN 9 ELSE 1 END "
        "WHERE room_id = (SELECT id FROM rooms WHERE code = ?)",
        (code,),
    )
    raw_db.commit()
    assert client.post(f"/api/rooms/{code}/end", json={"token": tokens[0]}).status_code == 200
    items = hist(client)["items"]
    assert len(items) == 1
    g = items[0]
    assert g["gameType"] == "sentence" and g["endReason"] == "host" and g["playersCount"] == 4
    assert g["me"]["isHost"] is True and g["me"]["score"] == 5 and g["me"]["place"] == 3
    by_name = {p["name"]: p for p in g["players"]}
    assert by_name["И1"]["place"] == by_name["И2"]["place"] == 1  # ничья делит место
    assert by_name["Хост"]["isMe"] is True and by_name["И1"]["isMe"] is False
    assert [p["place"] for p in g["players"]] == [1, 1, 3, 4]  # победители сверху
    assert all(p["registered"] is (p["name"] == "Хост") for p in g["players"])
    assert "userId" not in g["players"][0]


def test_history_survives_deleting_the_room(client, raw_db):
    login(client, raw_db)
    code, tokens = sentence_room(client)
    client.post(f"/api/rooms/{code}/end", json={"token": tokens[0]})
    client.post(f"/api/rooms/{code}/discard", json={"token": tokens[0]})
    assert raw_db.execute("SELECT COUNT(*) FROM rooms WHERE code = ?", (code,)).fetchone()[0] == 0
    assert len(hist(client)["items"]) == 1


def test_recording_is_idempotent(client, raw_db):
    login(client, raw_db)
    code, tokens = sentence_room(client)
    client.post(f"/api/rooms/{code}/end", json={"token": tokens[0]})
    room = raw_db.execute("SELECT * FROM rooms WHERE code = ?", (code,)).fetchone()
    assert history.record_room(raw_db, room) is False
    assert raw_db.execute("SELECT COUNT(*) FROM game_history").fetchone()[0] == 1
    assert raw_db.execute("SELECT COUNT(*) FROM game_history_players").fetchone()[0] == 4


def test_a_room_that_finished_unnoticed_is_caught_up_when_history_is_opened(client, raw_db):
    login(client, raw_db)
    code, _ = sentence_room(client)
    raw_db.execute("UPDATE rooms SET status = 'final_results' WHERE code = ?", (code,))
    raw_db.commit()
    assert raw_db.execute("SELECT COUNT(*) FROM game_history").fetchone()[0] == 0
    assert len(hist(client)["items"]) == 1


def test_a_lobby_room_is_never_recorded(client, raw_db):
    login(client, raw_db)
    host = client.post("/api/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🦊"}).get_json()
    room = raw_db.execute("SELECT * FROM rooms WHERE code = ?", (host["code"],)).fetchone()
    assert history.record_room(raw_db, room) is False
    assert raw_db.execute("SELECT COUNT(*) FROM game_history").fetchone()[0] == 0


def test_player_who_left_is_marked(client, raw_db):
    login(client, raw_db)
    code, tokens = sentence_room(client, players=5)
    client.post(f"/api/rooms/{code}/leave", json={"token": tokens[4]})
    client.post(f"/api/rooms/{code}/end", json={"token": tokens[0]})
    players = hist(client)["items"][0]["players"]
    assert sum(1 for p in players if p["left"]) == 1


def test_only_my_games_and_everyone_sees_their_own(client, raw_db):
    login(client, raw_db, "a@example.com")
    code, tokens = sentence_room(client)
    client.post(f"/api/rooms/{code}/end", json={"token": tokens[0]})
    other = client.application.test_client()
    login(other, raw_db, "b@example.com")
    assert hist(other)["items"] == []
    assert len(hist(client)["items"]) == 1


def test_reverse_game_ended_by_host(client, raw_db):
    login(client, raw_db)
    code, tokens = reverse_room(client)
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": tokens[0]}).status_code == 200
    g = hist(client)["items"][0]
    assert g["gameType"] == "reverse" and g["mode"] == "computer" and g["endReason"] == "host"


def test_fanty_has_no_scores_or_places(client, raw_db):
    login(client, raw_db)
    body = create_fanty_room(client, game_mode="solo").get_json()
    join_fanty(client, body["code"], "Bob", "🐶")
    client.post(f"/api/fanty/rooms/{body['code']}/start", json={"token": body["token"]})
    assert client.post(f"/api/fanty/rooms/{body['code']}/end", json={"token": body["token"]}).status_code == 200
    g = hist(client)["items"][0]
    assert g["gameType"] == "fanty" and g["playersCount"] == 2
    assert all(p["score"] is None and p["place"] is None for p in g["players"])


def test_hat_players_share_their_team_score(client, raw_db):
    login(client, raw_db)
    code, tokens = start_to_teams(client, players=4)
    room_id = raw_db.execute("SELECT id FROM rooms WHERE code = ?", (code,)).fetchone()[0]
    raw_db.execute("UPDATE hat_state SET round_number = 2 WHERE room_id = ?", (room_id,))
    raw_db.execute(
        "INSERT INTO hat_events (id, room_id, round_number, turn_number, team_idx, kind, points) "
        "VALUES ('e1', ?, 1, 1, 0, 'guessed', 3), ('e2', ?, 1, 2, 1, 'guessed', 1)",
        (room_id, room_id),
    )
    raw_db.commit()
    assert client.post(f"/api/hat/rooms/{code}/end", json={"token": tokens[0]}).status_code == 200
    items = hist(client)["items"]
    assert len(items) == 1  # четыре места одного аккаунта — одна игра в истории
    g = items[0]
    assert g["gameType"] == "hat" and g["roundsPlayed"] == 2
    scores = sorted((p["team"], p["score"], p["place"]) for p in g["players"])
    assert scores == [(0, 3, 1), (0, 3, 1), (1, 1, 3), (1, 1, 3)]


def test_mirage_game_ended_by_host(client, raw_db):
    login(client, raw_db)
    code, tokens = mirage_started(client)
    assert client.post(f"/api/mirage/rooms/{code}/end", json={"token": tokens[0]}).status_code == 200
    g = hist(client)["items"][0]
    assert g["gameType"] == "mirage" and g["playersCount"] == 4


def test_pages_of_twenty(client, raw_db):
    login(client, raw_db)
    user_id = raw_db.execute("SELECT id FROM users WHERE email = 'host@example.com'").fetchone()[0]
    for i in range(45):
        cur = raw_db.execute(
            "INSERT INTO game_history (room_id, game_type, finished_at) VALUES (?, 'sentence', ?)",
            (f"r{i}", f"2026-12-01 10:{i:02d}:00"),
        )
        raw_db.execute(
            "INSERT INTO game_history_players (history_id, user_id, name, finished_at) VALUES (?, ?, 'Я', ?)",
            (cur.lastrowid, user_id, f"2026-12-01 10:{i:02d}:00"),
        )
    raw_db.commit()
    first = hist(client)
    assert len(first["items"]) == 20 and first["nextCursor"]
    second = hist(client, first["nextCursor"])
    third = hist(client, second["nextCursor"])
    assert len(second["items"]) == 20 and len(third["items"]) == 5 and third["nextCursor"] is None
    ids = [g["id"] for g in first["items"] + second["items"] + third["items"]]
    assert len(set(ids)) == 45 and ids == sorted(ids, reverse=True)


def test_bad_cursor_is_rejected(client, raw_db):
    login(client, raw_db)
    assert client.get("/api/history?cursor=abc").status_code == 400


def test_user_index_is_used(raw_db):
    plan = raw_db.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM game_history_players WHERE user_id = 'u' "
        "ORDER BY finished_at DESC, id DESC LIMIT 21"
    ).fetchall()
    text = " ".join(str(tuple(r)) for r in plan)
    assert "idx_ghp_user_date" in text and "TEMP B-TREE" not in text
