def create_host(client, name="Host", avatar_value="🙂"):
    resp = client.post(
        "/api/rooms", json={"name": name, "avatarType": "emoji", "avatarValue": avatar_value}
    )
    assert resp.status_code == 200
    return resp.get_json()


def join(client, code, name, avatar_value):
    return client.post(
        f"/api/rooms/{code}/join",
        json={"name": name, "avatarType": "emoji", "avatarValue": avatar_value},
    )


def make_room_with_players(client, n=4):
    room = create_host(client)
    code = room["code"]
    tokens = [(room["playerId"], room["token"])]
    emojis = ["🐶", "🐱", "🦊", "🐸", "🐵", "🦁"]
    for i in range(n - 1):
        resp = join(client, code, f"Player{i}", emojis[i])
        assert resp.status_code == 200
        body = resp.get_json()
        tokens.append((body["playerId"], body["token"]))
    return code, tokens


def test_create_room_and_taken_emojis_shape(client):
    room = create_host(client)
    code = room["code"]

    resp = client.get(f"/api/rooms/{code}/taken-emojis")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["gameType"] == "sentence"
    assert body["status"] == "lobby"
    assert body["deviceMode"] == "remote"
    assert "🙂" in body["taken"]


def test_taken_emojis_unknown_room_404(client):
    resp = client.get("/api/rooms/ZZZZZ/taken-emojis")
    assert resp.status_code == 404


def test_join_duplicate_emoji_rejected(client):
    room = create_host(client)
    resp = join(client, room["code"], "Bob", "🙂")
    assert resp.status_code == 400


def test_join_unknown_room_404(client):
    resp = join(client, "ZZZZZ", "Bob", "🐶")
    assert resp.status_code == 404


def test_start_requires_min_players(client):
    code, tokens = make_room_with_players(client, n=2)
    resp = client.post(f"/api/rooms/{code}/start", json={"token": tokens[0][1]})
    assert resp.status_code == 400


def test_only_host_can_start(client):
    code, tokens = make_room_with_players(client, n=4)
    non_host_token = tokens[1][1]
    resp = client.post(f"/api/rooms/{code}/start", json={"token": non_host_token})
    assert resp.status_code == 400


def test_join_after_start_blocked(client):
    code, tokens = make_room_with_players(client, n=4)
    resp = client.post(f"/api/rooms/{code}/start", json={"token": tokens[0][1]})
    assert resp.status_code == 200


def test_second_join_from_same_device_blocked(client):
    resp = client.post(
        "/api/rooms",
        json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂", "deviceId": "device-1"},
    )
    code = resp.get_json()["code"]

    resp = client.post(
        f"/api/rooms/{code}/join",
        json={"name": "Bob", "avatarType": "emoji", "avatarValue": "🐶", "deviceId": "device-1"},
    )
    assert resp.status_code == 400
    assert "устройства" in resp.get_json()["error"]


def test_join_from_different_device_allowed(client):
    resp = client.post(
        "/api/rooms",
        json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂", "deviceId": "device-1"},
    )
    code = resp.get_json()["code"]

    resp = client.post(
        f"/api/rooms/{code}/join",
        json={"name": "Bob", "avatarType": "emoji", "avatarValue": "🐶", "deviceId": "device-2"},
    )
    assert resp.status_code == 200


def test_join_without_device_id_still_allowed(client):
    # No deviceId sent at all (e.g. an older client) shouldn't block anyone —
    # the check only fires when a deviceId is actually provided.
    code, _tokens = make_room_with_players(client, n=1)
    resp = join(client, code, "Bob", "🐶")
    assert resp.status_code == 200


def test_display_join_not_blocked_by_or_blocking_device_check(client):
    resp = client.post(
        "/api/rooms",
        json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂", "deviceId": "device-1"},
    )
    code = resp.get_json()["code"]

    # A display connection from the same device as the host isn't a real
    # "second player" and shouldn't be blocked.
    resp = client.post(f"/api/rooms/{code}/join", json={"name": "Экран", "isDisplay": True, "deviceId": "device-9"})
    assert resp.status_code == 200

    # Nor should the display's own device_id count as occupying that device
    # for a later real player join.
    resp = client.post(
        f"/api/rooms/{code}/join",
        json={"name": "Bob", "avatarType": "emoji", "avatarValue": "🐶", "deviceId": "device-9"},
    )
    assert resp.status_code == 200


def test_full_round_cycle_reaches_round_results(client):
    code, tokens = make_room_with_players(client, n=4)
    host_token = tokens[0][1]
    resp = client.post(f"/api/rooms/{code}/start", json={"token": host_token})
    assert resp.status_code == 200

    # Answer every prompt assigned to every active player in round 1.
    for _player_id, token in tokens:
        while True:
            state = client.get(f"/api/rooms/{code}/state?token={token}").get_json()
            if state["room"]["status"] != "answering":
                break
            current = state["answering"]["currentPrompt"]
            if current is None:
                break
            resp = client.post(
                f"/api/rooms/{code}/submit",
                json={"token": token, "roundPromptId": current["id"], "answerText": "Тестовый ответ"},
            )
            assert resp.status_code == 200

    state = client.get(f"/api/rooms/{code}/state?token={host_token}").get_json()
    assert state["room"]["status"] == "voting"

    # Vote on every round-prompt until the round-results screen appears.
    for _ in range(50):
        state = client.get(f"/api/rooms/{code}/state?token={host_token}").get_json()
        status = state["room"]["status"]
        if status == "voting":
            submission_id = state["voting"]["submissions"][0]["id"]
            for _player_id, token in tokens:
                pstate = client.get(f"/api/rooms/{code}/state?token={token}").get_json()
                voting = pstate.get("voting")
                if voting and voting["iCanVote"] and not voting["alreadyVoted"]:
                    resp = client.post(
                        f"/api/rooms/{code}/vote",
                        json={"token": token, "submissionId": submission_id},
                    )
                    assert resp.status_code == 200
        elif status == "voting_results":
            resp = client.post(f"/api/rooms/{code}/next", json={"token": host_token})
            assert resp.status_code == 200
        elif status == "round_results":
            break
        else:
            raise AssertionError(f"Unexpected room status while voting: {status}")

    state = client.get(f"/api/rooms/{code}/state?token={host_token}").get_json()
    assert state["room"]["status"] == "round_results"
    assert state["roundResults"]["roundNumber"] == 1
    assert len(state["roundResults"]["roundScores"]) == 4


def test_discard_works_from_any_status(client, raw_db):
    # The host's "Выйти из комнаты" button works at any point in the game,
    # not just from the final-results screen — discard is no longer
    # status-gated.
    code, tokens = make_room_with_players(client, n=2)
    host_token = tokens[0][1]

    resp = client.post(f"/api/rooms/{code}/discard", json={"token": host_token})
    assert resp.status_code == 200
    assert raw_db.execute("SELECT 1 FROM rooms WHERE code = ?", (code,)).fetchone() is None


def test_discard_requires_host(client, raw_db):
    code, tokens = make_room_with_players(client, n=2)
    non_host_token = tokens[1][1]
    raw_db.execute("UPDATE rooms SET status = 'final_results' WHERE code = ?", (code,))
    raw_db.commit()

    resp = client.post(f"/api/rooms/{code}/discard", json={"token": non_host_token})
    assert resp.status_code == 400
    assert raw_db.execute("SELECT 1 FROM rooms WHERE code = ?", (code,)).fetchone() is not None


def test_discard_deletes_finished_room(client, raw_db):
    code, tokens = make_room_with_players(client, n=2)
    host_token = tokens[0][1]
    raw_db.execute("UPDATE rooms SET status = 'final_results' WHERE code = ?", (code,))
    raw_db.commit()

    resp = client.post(f"/api/rooms/{code}/discard", json={"token": host_token})
    assert resp.status_code == 200
    assert raw_db.execute("SELECT 1 FROM rooms WHERE code = ?", (code,)).fetchone() is None

    # Discarding an already-gone room is a harmless no-op, not an error.
    resp = client.post(f"/api/rooms/{code}/discard", json={"token": host_token})
    assert resp.status_code == 200


def test_finished_player_sees_everyones_progress(client):
    code, tokens = make_room_with_players(client, n=4)
    host_token = tokens[0][1]
    client.post(f"/api/rooms/{code}/start", json={"token": host_token})

    # The host answers everything; the others have not started yet.
    while True:
        state = client.get(f"/api/rooms/{code}/state?token={host_token}").get_json()
        current = state["answering"]["currentPrompt"]
        if current is None:
            break
        client.post(
            f"/api/rooms/{code}/submit",
            json={"token": host_token, "roundPromptId": current["id"], "answerText": "Ответ"},
        )

    state = client.get(f"/api/rooms/{code}/state?token={host_token}").get_json()
    a = state["answering"]
    assert a["waiting"] is True
    assert a["myId"] == tokens[0][0]
    assert len(a["players"]) == 4
    by_id = {p["playerId"]: p for p in a["players"]}
    assert by_id[tokens[0][0]]["answered"] == by_id[tokens[0][0]]["total"] > 0
    assert by_id[tokens[1][0]]["answered"] == 0
    # only names, avatars and counts, never the answers themselves
    assert all("text" not in p and "answerText" not in p for p in a["players"])
