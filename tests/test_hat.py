import time

from server import hat_game as hg


def post(client, path, **body):
    return client.post(f"/api/hat{path}", json=body)


def make_room(client, players=4):
    host = client.post(
        "/api/hat/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🙂"}
    ).get_json()
    code = host["code"]
    tokens = [host["token"]]
    for i in range(players - 1):
        r = client.post(
            f"/api/rooms/{code}/join",
            json={"name": f"Игрок {i + 2}", "avatarType": "emoji", "avatarValue": ["🐶", "🐱", "🦊", "🐸", "🐼", "🐵", "🐯", "🦁", "🐻", "🐨", "🐰"][i], "deviceId": f"dev-{code}-{i}"},
        )
        assert r.status_code == 200, r.get_json()
        tokens.append(r.get_json()["token"])
    return code, tokens


def state(client, code, token):
    resp = client.get(f"/api/hat/rooms/{code}/state?token={token}")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def words_for(i):
    letters = "абвгдежзиклмнопрстуф"
    return [f"{letters[i]}{letters[j]}слово" for j in range(5)]


def write_all(client, code, tokens):
    for i, t in enumerate(tokens):
        resp = post(client, f"/rooms/{code}/words", token=t, words=words_for(i))
        assert resp.status_code == 200, resp.get_json()


def start_to_teams(client, players=4):
    code, tokens = make_room(client, players)
    assert post(client, f"/rooms/{code}/start", token=tokens[0]).status_code == 200
    write_all(client, code, tokens)
    return code, tokens


def explainer_token(client, code, tokens):
    st = state(client, code, tokens[0])["hat"]
    by_id = {state(client, code, t)["me"]["id"]: t for t in tokens}
    return by_id[st["explainerId"]], st


def test_hat_needs_four_players(client):
    code, tokens = make_room(client, players=3)
    assert state(client, code, tokens[0])["canStart"] is False
    resp = post(client, f"/rooms/{code}/start", token=tokens[0])
    assert resp.status_code == 400


def test_only_the_host_starts(client):
    code, tokens = make_room(client)
    assert post(client, f"/rooms/{code}/start", token=tokens[1]).status_code == 403


def test_words_are_one_clean_word_five_per_player(client):
    code, tokens = make_room(client)
    post(client, f"/rooms/{code}/start", token=tokens[0])
    t = tokens[0]
    assert post(client, f"/rooms/{code}/words", token=t, words=["один", "два", "три", "четыре"]).status_code == 400
    assert post(client, f"/rooms/{code}/words", token=t, words=["один", "два", "три", "четыре", "две слова"]).status_code == 400
    assert post(client, f"/rooms/{code}/words", token=t, words=["один", "два", "три", "четыре", "пять5"]).status_code == 400
    assert post(client, f"/rooms/{code}/words", token=t, words=["один", "два", "три", "четыре", "один"]).status_code == 400
    ok = post(client, f"/rooms/{code}/words", token=t, words=["Один", "ДВА", " три ", "четыре", "кто-то"])
    assert ok.status_code == 200


def test_nobody_sees_other_players_words_while_writing(client):
    code, tokens = make_room(client)
    post(client, f"/rooms/{code}/start", token=tokens[0])
    post(client, f"/rooms/{code}/words", token=tokens[0], words=words_for(0))
    mine = state(client, code, tokens[0])["hat"]["writing"]
    assert mine["myWords"] == words_for(0) and mine["meDone"] is True
    other = state(client, code, tokens[1])
    text = str(other)
    assert not any(w in text for w in words_for(0))
    assert other["hat"]["writing"]["doneCount"] == 1 and "myWords" not in other["hat"]["writing"]


def test_words_can_be_rewritten_until_everyone_is_done(client):
    code, tokens = make_room(client)
    post(client, f"/rooms/{code}/start", token=tokens[0])
    post(client, f"/rooms/{code}/words", token=tokens[0], words=words_for(0))
    new = ["яблоко", "груша", "слива", "вишня", "абрикос"]
    assert post(client, f"/rooms/{code}/words", token=tokens[0], words=new).status_code == 200
    assert state(client, code, tokens[0])["hat"]["writing"]["myWords"] == new


def test_teams_are_drawn_when_the_last_player_is_done(client):
    code, tokens = start_to_teams(client, players=4)
    hat = state(client, code, tokens[0])["hat"]
    assert hat["phase"] == "teams"
    assert sorted(len(t["players"]) for t in hat["teams"]) == [2, 2]
    assert hat["wordsTotal"] == 20


def test_odd_number_of_players_gives_one_team_of_three(client):
    code, tokens = start_to_teams(client, players=5)
    hat = state(client, code, tokens[0])["hat"]
    assert sorted(len(t["players"]) for t in hat["teams"]) == [2, 3]


def test_a_turn_scores_guesses_and_penalties(client):
    code, tokens = start_to_teams(client)
    host = tokens[0]
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200  # teams -> round 1 rules
    assert state(client, code, host)["hat"]["phase"] == "round_intro"
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200  # rules -> first turn
    exp, hat = explainer_token(client, code, tokens)
    assert hat["phase"] == "turn_ready"

    other = next(t for t in tokens if t != exp)
    assert post(client, f"/rooms/{code}/start-turn", token=other).status_code == 400  # not their turn
    assert post(client, f"/rooms/{code}/start-turn", token=exp).status_code == 200

    me = state(client, code, exp)["hat"]
    assert me["phase"] == "turn_running" and me["currentWord"]
    # only the explainer sees the word
    assert "currentWord" not in state(client, code, other)["hat"]

    assert post(client, f"/rooms/{code}/guess", token=exp).status_code == 200
    assert post(client, f"/rooms/{code}/guess", token=exp).status_code == 200
    skipped = state(client, code, exp)["hat"]["currentWord"]
    assert post(client, f"/rooms/{code}/skip-word", token=exp).status_code == 200
    after = state(client, code, exp)["hat"]
    assert after["currentWord"] != skipped  # a different word comes
    assert post(client, f"/rooms/{code}/skip-word", token=exp, violation=True).status_code == 200

    turn = state(client, code, exp)["hat"]["turn"]
    assert len(turn["guessed"]) == 2 and turn["skipped"] == 1 and turn["violations"] == 1 and turn["points"] == 0
    assert state(client, code, exp)["hat"]["wordsInHat"] == 18  # two words are out of the hat


def test_time_up_ends_the_turn_and_the_next_team_is_up(client, raw_db):
    code, tokens = start_to_teams(client)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)
    post(client, f"/rooms/{code}/advance", token=host)
    exp, hat = explainer_token(client, code, tokens)
    first_team = hat["currentTeam"]
    post(client, f"/rooms/{code}/start-turn", token=exp)
    post(client, f"/rooms/{code}/guess", token=exp)

    # too early to end it
    assert post(client, f"/rooms/{code}/end-turn", token=exp).status_code == 400
    raw_db.execute(
        "UPDATE hat_state SET turn_started_at = ? WHERE room_id = (SELECT id FROM rooms WHERE code = ?)",
        (time.time() - hg.TURN_SECONDS - 1, code),
    )
    raw_db.commit()
    assert post(client, f"/rooms/{code}/end-turn", token=exp).status_code == 200

    after = state(client, code, host)["hat"]
    assert after["phase"] == "turn_ready" and after["currentTeam"] != first_team
    assert after["lastTurn"]["points"] == 1 and after["lastTurn"]["reason"] == "time"
    # the word in play went back: 19 in the hat
    assert after["wordsInHat"] == 19
    scores = {t["idx"]: t["score"] for t in after["teams"]}
    assert scores[first_team] == 1


def test_a_lost_phone_does_not_freeze_the_turn(client, raw_db):
    code, tokens = start_to_teams(client)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)
    post(client, f"/rooms/{code}/advance", token=host)
    exp, _ = explainer_token(client, code, tokens)
    post(client, f"/rooms/{code}/start-turn", token=exp)
    raw_db.execute(
        "UPDATE hat_state SET turn_started_at = ? WHERE room_id = (SELECT id FROM rooms WHERE code = ?)",
        (time.time() - hg.TURN_SECONDS - hg.TURN_GRACE_SECONDS - 5, code),
    )
    raw_db.commit()
    # anybody's next poll settles it
    assert state(client, code, host)["hat"]["phase"] == "turn_ready"


def test_explainer_rotates_inside_a_team(client, raw_db):
    code, tokens = start_to_teams(client, players=4)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)
    post(client, f"/rooms/{code}/advance", token=host)
    seen = {}
    for _ in range(4):  # two turns for each of the two teams
        exp, hat = explainer_token(client, code, tokens)
        seen.setdefault(hat["currentTeam"], []).append(hat["explainerId"])
        post(client, f"/rooms/{code}/start-turn", token=exp)
        assert post(client, f"/rooms/{code}/skip-turn", token=host).status_code == 200
    for team, explainers in seen.items():
        assert len(explainers) == 2 and explainers[0] != explainers[1]


def play_round(client, code, tokens):
    """Everyone's words are guessed, turn after turn, until the hat is empty."""
    host = tokens[0]
    for _ in range(50):
        hat = state(client, code, host)["hat"]
        if hat["phase"] == "round_result":
            return hat
        exp, hat = explainer_token(client, code, tokens)
        assert hat["phase"] == "turn_ready", hat["phase"]
        post(client, f"/rooms/{code}/start-turn", token=exp)
        while state(client, code, exp)["hat"]["phase"] == "turn_running":
            assert post(client, f"/rooms/{code}/guess", token=exp).status_code in (200, 400)
    raise AssertionError("the round never ended")


def test_three_rounds_to_a_finished_game(client):
    code, tokens = start_to_teams(client, players=4)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)  # to round 1 rules
    for round_no in (1, 2, 3):
        hat = state(client, code, host)["hat"]
        assert hat["phase"] == "round_intro" and hat["roundNumber"] == round_no
        assert hat["round"]["title"]
        assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200  # first turn
        hat = play_round(client, code, tokens)
        assert hat["wordsInHat"] == 0
        assert sum(t["roundScores"].get(str(round_no), 0) for t in hat["teams"]) == 20
        assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200  # next round / finish
    final = state(client, code, host)
    assert final["room"]["status"] == "finished"
    assert sum(t["score"] for t in final["hat"]["teams"]) == 60


def test_all_words_are_back_in_the_hat_each_round(client):
    code, tokens = start_to_teams(client, players=4)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)
    post(client, f"/rooms/{code}/advance", token=host)
    play_round(client, code, tokens)
    post(client, f"/rooms/{code}/advance", token=host)  # round 2 rules
    assert state(client, code, host)["hat"]["wordsInHat"] == 20


def test_hat_room_is_limited_to_twelve_players(client):
    code, tokens = make_room(client, players=hg.MAX_PLAYERS)
    resp = client.post(
        f"/api/rooms/{code}/join",
        json={"name": "Лишний", "avatarType": "emoji", "avatarValue": "🦄", "deviceId": "dev-extra"},
    )
    assert resp.status_code == 400


def test_nobody_new_can_join_once_the_game_started(client):
    code, tokens = make_room(client)
    post(client, f"/rooms/{code}/start", token=tokens[0])
    resp = client.post(
        f"/api/rooms/{code}/join",
        json={"name": "Опоздавший", "avatarType": "emoji", "avatarValue": "🦄", "deviceId": "dev-late"},
    )
    assert resp.status_code == 400


def test_removing_a_player_while_writing_drops_their_words_and_can_start_the_game(client):
    code, tokens = make_room(client, players=5)
    post(client, f"/rooms/{code}/start", token=tokens[0])
    # four of five have written; the fifth never will
    for i in range(4):
        assert post(client, f"/rooms/{code}/words", token=tokens[i], words=words_for(i)).status_code == 200
    laggard = state(client, code, tokens[4])["me"]["id"]
    assert state(client, code, tokens[0])["hat"]["phase"] == "writing"

    resp = client.post(f"/api/rooms/{code}/kick", json={"token": tokens[0], "playerId": laggard})
    assert resp.status_code == 200
    hat = state(client, code, tokens[0])["hat"]
    assert hat["phase"] == "teams"
    assert sorted(len(t["players"]) for t in hat["teams"]) == [2, 2]


def test_a_player_cannot_be_removed_once_the_teams_are_drawn(client):
    code, tokens = start_to_teams(client, players=5)
    victim = state(client, code, tokens[1])["me"]["id"]
    resp = client.post(f"/api/rooms/{code}/kick", json={"token": tokens[0], "playerId": victim})
    assert resp.status_code == 400


def test_host_can_end_the_game_early(client):
    code, tokens = start_to_teams(client)
    assert post(client, f"/rooms/{code}/end", token=tokens[1]).status_code == 403
    assert post(client, f"/rooms/{code}/end", token=tokens[0]).status_code == 200
    assert state(client, code, tokens[0])["room"]["status"] == "finished"
