"""Сводки для мини-панели «активная игра» и для шторок про выход из текущей игры."""

from tests.test_seats import make_room, state


def summary(client, code, token):
    return client.get(f"/api/rooms/{code}/summary?token={token}")


def test_summary_of_a_lobby(client):
    code, people = make_room(client, players=3, start=False)
    r = summary(client, code, people[1]["token"])
    assert r.status_code == 200
    s = r.get_json()
    assert s["gameType"] == "sentence" and s["status"] == "lobby"
    assert s["isHost"] is False and s["playerCount"] == 3 and s["round"] is None


def test_summary_of_a_running_game_has_round_and_host_flag(client):
    code, people = make_room(client, players=5)
    s = summary(client, code, people[0]["token"]).get_json()
    assert s["status"] == "playing" and s["isHost"] is True
    assert s["round"] == 1 and s["totalRounds"] == 5 and s["playerCount"] == 5


def test_summary_after_the_host_ended_the_game(client):
    code, people = make_room(client, players=5)
    assert client.post(f"/api/rooms/{code}/end", json={"token": people[0]["token"]}).status_code == 200
    s = summary(client, code, people[1]["token"]).get_json()
    assert s["status"] == "finished" and s["endReason"] == "host"


def test_summary_tells_a_player_who_left_and_a_closed_game(client):
    code, people = make_room(client, players=5)
    assert client.post(f"/api/rooms/{code}/leave", json={"token": people[4]["token"]}).status_code == 200
    r = summary(client, code, people[4]["token"])
    assert r.status_code == 403 and r.get_json()["removed"] == "left"
    assert summary(client, code, "nobody").status_code == 404
    client.post(f"/api/rooms/{code}/discard", json={"token": people[0]["token"]})
    r = summary(client, code, people[0]["token"])
    assert r.status_code == 404 and "закрыта" in r.get_json()["error"]


def test_summary_does_not_count_as_activity(client, raw_db):
    code, people = make_room(client, players=3, start=False)
    raw_db.execute("UPDATE rooms SET last_active_at = datetime('now', '-30 minutes') WHERE code = ?", (code,))
    raw_db.commit()
    before = raw_db.execute("SELECT last_active_at FROM rooms WHERE code = ?", (code,)).fetchone()["last_active_at"]
    summary(client, code, people[0]["token"])
    client.get(f"/api/rooms/{code}/preview")
    row = raw_db.execute("SELECT last_active_at FROM rooms WHERE code = ?", (code,)).fetchone()
    assert row["last_active_at"] == before


def test_preview_for_the_join_sheet(client):
    code, people = make_room(client, players=3, start=False)
    p = client.get(f"/api/rooms/{code.lower()}/preview").get_json()
    assert p["hostName"] == "Хост" and p["playerCount"] == 3 and p["gameType"] == "sentence"
    assert client.get("/api/rooms/ZZZZZ/preview").status_code == 404
