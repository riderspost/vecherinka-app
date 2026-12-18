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

    # too early to end it. The host may end any turn at any time, so this only
    # applies when the explainer is somebody else (who explains is random).
    if exp != host:
        assert post(client, f"/rooms/{code}/end-turn", token=exp).status_code == 400
    raw_db.execute(
        "UPDATE hat_state SET turn_started_at = ? WHERE room_id = (SELECT id FROM rooms WHERE code = ?)",
        (time.time() - hg.TURN_SECONDS - 1, code),
    )
    raw_db.commit()
    assert post(client, f"/rooms/{code}/end-turn", token=exp).status_code == 200

    # the turn ends on a dedicated result screen; the host's "Далее" moves on
    after = state(client, code, host)["hat"]
    assert after["phase"] == "turn_result"
    assert after["lastTurn"]["points"] == 1 and after["lastTurn"]["reason"] == "time"
    # the word in play went back: 19 in the hat
    assert after["wordsInHat"] == 19
    scores = {t["idx"]: t["score"] for t in after["teams"]}
    assert scores[first_team] == 1

    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    next_hat = state(client, code, host)["hat"]
    assert next_hat["phase"] == "turn_ready" and next_hat["currentTeam"] != first_team


def test_turn_result_pauses_the_room_and_only_the_host_moves_on(client):
    """Variant C: every turn closes on a dedicated screen with the last-turn
    summary attached. The next team is already lined up; nobody explains until
    the host clicks "Далее"."""
    code, tokens = start_to_teams(client)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)  # teams -> round 1 rules
    post(client, f"/rooms/{code}/advance", token=host)  # rules -> first turn
    exp, hat = explainer_token(client, code, tokens)
    first_team = hat["currentTeam"]
    post(client, f"/rooms/{code}/start-turn", token=exp)
    post(client, f"/rooms/{code}/guess", token=exp)
    # The host may end the turn at any moment.
    assert post(client, f"/rooms/{code}/end-turn", token=host).status_code == 200

    st = state(client, code, host)["hat"]
    assert st["phase"] == "turn_result"
    assert st["lastTurn"]["teamIdx"] == first_team
    assert st["lastTurn"]["points"] == 1 and st["lastTurn"]["reason"] == "host"
    # The next team is already lined up; nobody is explaining.
    assert st["currentTeam"] != first_team
    assert st["explainerId"] is None
    # No word is shown to anyone now, not even the explainer who just played.
    assert "currentWord" not in state(client, code, exp)["hat"]

    # A non-host's "Далее" is refused.
    assert post(client, f"/rooms/{code}/advance", token=tokens[1]).status_code == 403
    # The host's Далее starts the next turn.
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    assert state(client, code, host)["hat"]["phase"] == "turn_ready"


def test_turn_result_with_an_empty_hat_closes_the_round(client):
    """If the last turn of a round empties the hat, the host's Далее goes
    straight to the round's overall results instead of another turn."""
    code, tokens = start_to_teams(client)
    host = tokens[0]
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    play_round(client, code, tokens)  # ends on round_result after the final Далее
    assert state(client, code, host)["hat"]["phase"] == "round_result"
    assert state(client, code, host)["hat"]["wordsInHat"] == 0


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
    # anybody's next poll settles it — onto the turn-result screen
    assert state(client, code, host)["hat"]["phase"] == "turn_result"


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
        # the host clicks "Далее" past the turn-result screen
        assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    for team, explainers in seen.items():
        assert len(explainers) == 2 and explainers[0] != explainers[1]


def play_round(client, code, tokens):
    """Everyone's words are guessed, turn after turn, until the hat is empty."""
    host = tokens[0]
    for _ in range(50):
        hat = state(client, code, host)["hat"]
        if hat["phase"] == "round_result":
            return hat
        if hat["phase"] == "turn_result":
            # the host clicks "Далее"; with an empty hat this closes the round
            assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
            continue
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


# ---- pairs, reported violations, team names ----


def _to_turn(client, players=4):
    code, tokens = start_to_teams(client, players)
    host = tokens[0]
    post(client, f"/rooms/{code}/advance", token=host)
    post(client, f"/rooms/{code}/advance", token=host)
    return code, tokens


def test_word_is_explained_to_one_teammate(client):
    code, tokens = _to_turn(client)
    exp, hat = explainer_token(client, code, tokens)
    team = next(t for t in hat["teams"] if t["idx"] == hat["currentTeam"])
    ids = [p["id"] for p in team["players"]]
    assert hat["guesserId"] in ids and hat["guesserId"] != hat["explainerId"]
    guesser = {state(client, code, t)["me"]["id"]: t for t in tokens}[hat["guesserId"]]
    assert state(client, code, guesser)["hat"]["isGuesser"] is True
    assert state(client, code, exp)["hat"]["isGuesser"] is False


def test_pairs_go_round_a_team_of_three(client):
    code, tokens = _to_turn(client, players=5)
    host = tokens[0]
    pairs = {}
    for _ in range(10):  # two teams, so a team of three plays every second turn
        exp, hat = explainer_token(client, code, tokens)
        if len(next(t for t in hat["teams"] if t["idx"] == hat["currentTeam"])["players"]) == 3:
            pairs.setdefault(hat["currentTeam"], []).append((hat["explainerId"], hat["guesserId"]))
        post(client, f"/rooms/{code}/start-turn", token=exp)
        post(client, f"/rooms/{code}/skip-turn", token=host)
        post(client, f"/rooms/{code}/advance", token=host)
    (seq,) = pairs.values()
    first_three = seq[:3]
    assert len({e for e, _ in first_three}) == 3  # everyone explains once
    assert [g for _, g in first_three] == [first_three[1][0], first_three[2][0], first_three[0][0]]


def test_violation_needs_more_than_half_of_the_other_teams(client):
    code, tokens = _to_turn(client, players=6)  # three teams of two: four voters
    exp, hat = explainer_token(client, code, tokens)
    by_id = {state(client, code, t)["me"]["id"]: t for t in tokens}
    own = {p["id"] for t in hat["teams"] if t["idx"] == hat["currentTeam"] for p in t["players"]}
    voters = [t for pid, t in by_id.items() if pid not in own]
    assert len(voters) == 4
    post(client, f"/rooms/{code}/start-turn", token=exp)
    word = state(client, code, exp)["hat"]["currentWord"]
    # the playing team can't report
    assert post(client, f"/rooms/{code}/violation", token=exp).status_code == 400
    for t in voters[:2]:
        assert post(client, f"/rooms/{code}/violation", token=t).status_code == 200
    v = state(client, code, voters[0])["hat"]["violation"]
    assert v["votes"] == 2 and v["need"] == 3 and v["voted"] is True
    assert state(client, code, exp)["hat"]["currentWord"] == word  # not yet
    assert post(client, f"/rooms/{code}/violation", token=voters[2]).status_code == 200
    hat = state(client, code, exp)["hat"]
    assert hat["currentWord"] != word  # went back into the hat, another one drawn
    assert hat["turn"]["violations"] == 1 and hat["turn"]["points"] == -1
    assert hat["turn"]["lastBack"]["kind"] == "violation"
    assert hat["violation"]["votes"] == 0  # a new word, a fresh count


def test_one_vote_is_enough_when_one_player_is_on_the_other_side(client):
    code, tokens = _to_turn(client, players=5)  # teams of two and three
    exp, hat = explainer_token(client, code, tokens)
    if len(next(t for t in hat["teams"] if t["idx"] == hat["currentTeam"])["players"]) == 3:
        return  # the other team has two players: covered by the test above
    by_id = {state(client, code, t)["me"]["id"]: t for t in tokens}
    own = {p["id"] for t in hat["teams"] if t["idx"] == hat["currentTeam"] for p in t["players"]}
    voters = [t for pid, t in by_id.items() if pid not in own]
    post(client, f"/rooms/{code}/start-turn", token=exp)
    for t in voters:
        post(client, f"/rooms/{code}/violation", token=t)
    assert state(client, code, exp)["hat"]["turn"]["violations"] == 1


def test_team_can_be_named_while_teams_form(client):
    code, tokens = start_to_teams(client)
    host = tokens[0]
    assert post(client, f"/rooms/{code}/team-name", token=host, name="Шустрые хомяки").status_code == 200
    teams = state(client, code, host)["hat"]["teams"]
    mine = state(client, code, host)["hat"]["myTeam"]
    assert next(t for t in teams if t["idx"] == mine)["name"] == "Шустрые хомяки"
    assert post(client, f"/rooms/{code}/team-name", token=host, name="я").status_code == 400
    assert post(client, f"/rooms/{code}/team-name", token=host, name="х" * 30).status_code == 400
    # an empty name goes back to the players' names
    assert post(client, f"/rooms/{code}/team-name", token=host, name="").status_code == 200
    teams = state(client, code, host)["hat"]["teams"]
    assert next(t for t in teams if t["idx"] == mine)["name"] is None


# ---- words set aside in round 1 ----


def _running_turn(client, players=4):
    code, tokens = _to_turn(client, players)
    exp, hat = explainer_token(client, code, tokens)
    post(client, f"/rooms/{code}/start-turn", token=exp)
    return code, tokens, exp


def _end_turn_now(client, code, tokens):
    assert post(client, f"/rooms/{code}/skip-turn", token=tokens[0]).status_code == 200


def test_bad_word_is_set_aside_without_points(client):
    code, tokens, exp = _running_turn(client)
    other = next(t for t in tokens if t != exp)
    first = state(client, code, exp)["hat"]
    assert post(client, f"/rooms/{code}/bad-word", token=other).status_code == 400  # only the explainer
    assert post(client, f"/rooms/{code}/bad-word", token=exp).status_code == 200
    after = state(client, code, exp)["hat"]
    assert after["currentWord"] != first["currentWord"]
    assert after["wordsInHat"] == first["wordsInHat"] - 1  # the set-aside word is out of the hat for now
    assert after["turn"]["points"] == 0 and after["turn"]["skipped"] == 0 and after["turn"]["violations"] == 0


def test_set_aside_words_are_reviewed_by_the_host_and_banned_words_leave_the_game(client):
    code, tokens, exp = _running_turn(client)
    host = tokens[0]
    word_a = state(client, code, exp)["hat"]["currentWord"]
    post(client, f"/rooms/{code}/bad-word", token=exp)
    word_b = state(client, code, exp)["hat"]["currentWord"]
    post(client, f"/rooms/{code}/bad-word", token=exp)
    _end_turn_now(client, code, tokens)

    for t in tokens:  # everybody sees the list, only the host may mark
        review = state(client, code, t)["hat"]["review"]
        assert {w["text"] for w in review["words"]} == {word_a, word_b}
        assert review["canReview"] is (t == host)
        assert all(w["author"] for w in review["words"]) and all(w["verdict"] == "normal" for w in review["words"])
    review = state(client, code, host)["hat"]["review"]
    wid = {w["text"]: w["id"] for w in review["words"]}
    assert post(client, f"/rooms/{code}/review-word", token=tokens[1], wordId=wid[word_a], verdict="proper").status_code == 403
    assert post(client, f"/rooms/{code}/review-word", token=host, wordId=wid[word_a], verdict="nonsense").status_code == 400
    assert post(client, f"/rooms/{code}/review-word", token=host, wordId=wid[word_a], verdict="proper").status_code == 200
    verdicts = {w["text"]: w["verdict"] for w in state(client, code, tokens[2])["hat"]["review"]["words"]}
    assert verdicts == {word_a: "proper", word_b: "normal"}

    hat_before = state(client, code, host)["hat"]["wordsInHat"]
    assert post(client, f"/rooms/{code}/advance", token=host).status_code == 200
    hat = state(client, code, host)["hat"]
    assert "review" not in hat
    assert hat["wordsInHat"] == hat_before + 1  # the normal word came back, the bad one did not
    # banned for good: later rounds don't bring it back
    played = play_round(client, code, tokens)
    assert played["wordsInHat"] == 0
    post(client, f"/rooms/{code}/advance", token=host)
    assert state(client, code, host)["hat"]["wordsInHat"] == 19  # 4 players x 5 words, minus the banned one


def test_bad_word_is_only_for_round_one(client):
    code, tokens = _to_turn(client)
    host = tokens[0]
    play_round(client, code, tokens)
    post(client, f"/rooms/{code}/advance", token=host)  # round 2 rules
    post(client, f"/rooms/{code}/advance", token=host)
    exp, _ = explainer_token(client, code, tokens)
    post(client, f"/rooms/{code}/start-turn", token=exp)
    assert post(client, f"/rooms/{code}/bad-word", token=exp).status_code == 400
