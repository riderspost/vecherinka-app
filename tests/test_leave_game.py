"""A player leaves the game for good ("Выйти из игры"), and the host ends it for everybody."""

import time

from tests import test_hat, test_mirage, test_reverse_game, test_seats
from tests.test_seats import make_room, state

# ---- helpers ----


def leave(client, code, token):
    return client.post(f"/api/rooms/{code}/leave", json={"token": token})


def end_sentence(client, code, token):
    return client.post(f"/api/rooms/{code}/end", json={"token": token})


# ---- «Панчер» ----


def test_a_member_can_leave_and_the_game_goes_on_without_them(client):
    code, people = make_room(client, players=5)
    assert leave(client, code, people[4]["token"]).status_code == 200
    s = state(client, code, people[0]["token"])
    assert [p["name"] for p in s["players"]] == ["Хост", "И1", "И2", "И3"]
    assert s["room"]["status"] == "answering"
    assert [p["name"] for p in s["leftPlayers"]] == ["И4"]
    # everybody who is left can answer and the game moves to voting without waiting for the one who left
    test_seats.answer_everything(client, code, people[:4])
    assert state(client, code, people[0]["token"])["room"]["status"] in ("voting", "voting_results")


def test_who_left_and_who_was_removed_are_told_apart(client):
    code, people = make_room(client, players=6)
    assert leave(client, code, people[4]["token"]).status_code == 200
    assert test_seats.kick(client, code, people[0]["token"], people[5]["playerId"]).status_code == 200
    mine = client.get(f"/api/rooms/{code}/state?token={people[4]['token']}")
    assert mine.status_code == 403 and mine.get_json()["removed"] == "left"
    removed = client.get(f"/api/rooms/{code}/state?token={people[5]['token']}")
    assert removed.status_code == 403 and removed.get_json()["removed"] == "kicked"
    assert "Хост убрал вас" in removed.get_json()["error"]


def test_the_host_cannot_leave(client):
    code, people = make_room(client, players=5)
    resp = leave(client, code, people[0]["token"])
    assert resp.status_code == 403
    assert state(client, code, people[0]["token"])["room"]["status"] == "answering"


def test_leaving_the_lobby_just_frees_the_seat(client):
    code, people = make_room(client, players=3, start=False)
    assert leave(client, code, people[2]["token"]).status_code == 200
    s = state(client, code, people[0]["token"])
    assert len(s["players"]) == 2 and s["leftPlayers"] == []  # never played: not in the results


def test_leaving_below_the_minimum_ends_the_game_with_results(client):
    code, people = make_room(client, players=4)
    assert leave(client, code, people[3]["token"]).status_code == 200
    s = state(client, code, people[0]["token"])
    assert s["room"]["status"] == "final_results"
    assert s["endReason"] == "min_players"
    board = {r["name"]: r for r in s["finalResults"]["leaderboard"]}
    assert len(board) == 4 and board["И3"]["left"] is True and board["Хост"]["left"] is False


def test_the_host_ends_the_game_for_everybody(client):
    code, people = make_room(client, players=5)
    assert end_sentence(client, code, people[1]["token"]).status_code == 403
    assert end_sentence(client, code, people[0]["token"]).status_code == 200
    for p in people:
        s = state(client, code, p["token"])
        assert s["room"]["status"] == "final_results" and s["endReason"] == "host"
        assert len(s["finalResults"]["leaderboard"]) == 5


def test_leaving_after_the_end_does_nothing(client):
    code, people = make_room(client, players=5)
    end_sentence(client, code, people[0]["token"])
    assert leave(client, code, people[2]["token"]).status_code == 200
    s = state(client, code, people[0]["token"])
    assert len(s["finalResults"]["leaderboard"]) == 5
    assert not any(r["left"] for r in s["finalResults"]["leaderboard"])
    assert state(client, code, people[2]["token"])["room"]["status"] == "final_results"  # still in


def test_ending_the_lobby_is_refused(client):
    code, people = make_room(client, players=3, start=False)
    assert end_sentence(client, code, people[0]["token"]).status_code == 400


# ---- «Реверс» ----


def test_reverse_with_two_players_ends_when_one_leaves(client):
    code, people = make_room(client, kind="reverse", players=2)
    assert leave(client, code, people[1]["token"]).status_code == 200
    s = state(client, code, people[0]["token"], kind="reverse")
    assert s["room"]["status"] == "finished" and s["endReason"] == "min_players"
    assert [p["name"] for p in s["leftPlayers"]] == ["И1"]


def test_reverse_round_does_not_wait_for_somebody_who_left(client):
    code, people = make_room(client, kind="reverse", players=3)
    by_id = {p["playerId"]: p for p in people}
    rnd = state(client, code, people[0]["token"], kind="reverse")["reverse"]
    # the one who has to record right now leaves (the host cannot): the round is dropped
    victim_id = next(i for i in (rnd["speakerId"], rnd["imitatorId"]) if i != people[0]["playerId"])
    assert leave(client, code, by_id[victim_id]["token"]).status_code == 200
    s = state(client, code, people[0]["token"], kind="reverse")
    assert s["room"]["status"] == "playing"  # two players are enough for Реверс
    new = s["reverse"]
    assert new["roundNumber"] > rnd["roundNumber"]
    assert victim_id not in (new["speakerId"], new["imitatorId"])
    assert [p["id"] for p in s["leftPlayers"]] == [victim_id]


def test_reverse_host_ends_the_game(client):
    code, people = make_room(client, kind="reverse", players=3)
    resp = client.post(f"/api/reverse/rooms/{code}/end", json={"token": people[0]["token"]})
    assert resp.status_code == 200
    s = state(client, code, people[1]["token"], kind="reverse")
    assert s["room"]["status"] == "finished" and s["endReason"] == "host"


# ---- «Шляпа» ----


def hat_ids(client, code, tokens):
    return {t: test_hat.state(client, code, t)["me"]["id"] for t in tokens}


def test_hat_four_players_end_when_one_leaves(client):
    code, tokens = test_hat.start_to_teams(client, players=4)
    assert leave(client, code, tokens[3]).status_code == 200
    s = test_hat.state(client, code, tokens[0])
    assert s["room"]["status"] == "finished" and s["endReason"] == "min_players"
    assert len(s["leftPlayers"]) == 1


def test_hat_leaving_while_writing_drops_the_words(client):
    code, tokens = test_hat.make_room(client, players=5)
    test_hat.post(client, f"/rooms/{code}/start", token=tokens[0])
    for i in range(4):
        test_hat.post(client, f"/rooms/{code}/words", token=tokens[i], words=test_hat.words_for(i))
    assert leave(client, code, tokens[4]).status_code == 200
    hat = test_hat.state(client, code, tokens[0])["hat"]
    assert hat["phase"] == "teams"


def pair_breaks(client):
    """Six players in three pairs; one of the first pair leaves. Returns the details."""
    code, tokens = test_hat.start_to_teams(client, players=6)
    ids = hat_ids(client, code, tokens)
    by_id = {v: k for k, v in ids.items()}
    teams = test_hat.state(client, code, tokens[0])["hat"]["teams"]
    pair = teams[0]["players"]
    leaver, stayer = by_id[pair[0]["id"]], by_id[pair[1]["id"]]
    if tokens[0] in (leaver, stayer):  # the host may not leave: use the other pair
        pair = teams[1]["players"]
        leaver, stayer = by_id[pair[0]["id"]], by_id[pair[1]["id"]]
    assert leave(client, code, leaver).status_code == 200
    return code, tokens, leaver, stayer, by_id


def test_hat_a_pair_loses_one_and_the_game_waits_for_the_host(client):
    code, tokens, leaver, stayer, ids = pair_breaks(client)
    hat = test_hat.state(client, code, tokens[0])["hat"]
    rb = hat["rebalance"]
    assert rb and rb["playerId"] == test_hat.state(client, code, stayer)["me"]["id"]
    assert len(rb["options"]) == 2  # the two other pairs
    assert len(rb["oldTeam"]["players"]) == 2  # the old team is named after the whole pair
    # the game is on pause: nobody moves on
    assert test_hat.post(client, f"/rooms/{code}/advance", token=tokens[0]).status_code == 400
    # everybody sees the same card
    assert test_hat.state(client, code, stayer)["hat"]["rebalance"]["playerId"] == rb["playerId"]


def test_hat_the_host_picks_the_team(client):
    code, tokens, leaver, stayer, ids = pair_breaks(client)
    hat = test_hat.state(client, code, tokens[0])["hat"]
    rb = hat["rebalance"]
    target = rb["options"][0]["idx"]
    # only the host can
    other = next(t for t in tokens if t not in (tokens[0], leaver))
    assert test_hat.post(client, f"/rooms/{code}/rebalance", token=other, playerId=rb["playerId"], teamIdx=target).status_code == 403
    # not into the team the player is in, and not into a made-up one
    assert test_hat.post(client, f"/rooms/{code}/rebalance", token=tokens[0], playerId=rb["playerId"], teamIdx=99).status_code == 400
    assert test_hat.post(client, f"/rooms/{code}/rebalance", token=tokens[0], playerId=rb["playerId"], teamIdx=rb["oldTeam"]["idx"]).status_code == 400
    assert test_hat.post(client, f"/rooms/{code}/rebalance", token=tokens[0], playerId=rb["playerId"], teamIdx=target).status_code == 200
    hat = test_hat.state(client, code, tokens[0])["hat"]
    assert hat["rebalance"] is None
    by_idx = {t["idx"]: t for t in hat["teams"]}
    assert len(by_idx[target]["players"]) == 3
    assert by_idx[rb["oldTeam"]["idx"]]["frozen"] is True  # stays in the table, takes no more turns
    # the game goes on
    assert test_hat.post(client, f"/rooms/{code}/advance", token=tokens[0]).status_code == 200
    # the frozen team never gets the turn
    hat = test_hat.state(client, code, tokens[0])["hat"]
    assert hat["currentTeam"] != rb["oldTeam"]["idx"]


def test_hat_the_game_keeps_waiting_for_the_host(client, raw_db):
    code, tokens, leaver, stayer, ids = pair_breaks(client)
    time.sleep(0.05)
    # no automatic move: the pause stays until the host chooses
    assert test_hat.state(client, code, tokens[0])["hat"]["rebalance"] is not None
    assert test_hat.post(client, f"/rooms/{code}/advance", token=tokens[0]).status_code == 400


def test_hat_both_of_a_pair_leave_and_the_team_just_falls_apart(client):
    code, tokens = test_hat.start_to_teams(client, players=8)
    by_id = {v: k for k, v in hat_ids(client, code, tokens).items()}
    teams = test_hat.state(client, code, tokens[0])["hat"]["teams"]
    pair = next(t for t in teams if tokens[0] not in (by_id[p["id"]] for p in t["players"]))
    for p in pair["players"]:
        assert leave(client, code, by_id[p["id"]]).status_code == 200
    hat = test_hat.state(client, code, tokens[0])["hat"]
    assert hat["rebalance"] is None
    assert {t["idx"]: t for t in hat["teams"]}[pair["idx"]]["frozen"] is True
    assert test_hat.state(client, code, tokens[0])["room"]["status"] == "playing"


def test_hat_too_few_teams_end_the_game(client):
    code, tokens = test_hat.start_to_teams(client, players=6)
    by_id = {v: k for k, v in hat_ids(client, code, tokens).items()}
    teams = test_hat.state(client, code, tokens[0])["hat"]["teams"]
    # one player from two different pairs (not the host) leaves: only one pair can still play
    victims = [by_id[t["players"][1]["id"]] if by_id[t["players"][1]["id"]] != tokens[0] else by_id[t["players"][0]["id"]] for t in teams[:2]]
    for v in victims:
        assert leave(client, code, v).status_code == 200
    s = test_hat.state(client, code, tokens[0])
    assert s["room"]["status"] == "finished" and s["endReason"] == "min_players"


def test_hat_a_player_who_left_stays_in_the_results_and_the_host_ends_it(client):
    code, tokens, leaver, stayer, ids = pair_breaks(client)
    assert test_hat.post(client, f"/rooms/{code}/end", token=tokens[0]).status_code == 200
    s = test_hat.state(client, code, stayer)  # not tokens[1]: they may be the one who left
    assert s["room"]["status"] == "finished" and s["endReason"] == "host"
    assert len(s["leftPlayers"]) == 1


# ---- «Миражи» ----


def test_mirage_three_players_end_when_one_leaves(client):
    code, tokens = test_mirage.started(client, players=3)
    assert leave(client, code, tokens[2]).status_code == 200
    s = test_mirage.state(client, code, tokens[0])
    assert s["room"]["status"] == "finished" and s["endReason"] == "min_players"
    assert [p["name"] for p in s["leftPlayers"]] == ["Игрок 3"]


def test_mirage_the_storyteller_leaves_and_the_turn_moves_on(client):
    code, tokens = test_mirage.started(client, players=4)
    teller, others, by_id = test_mirage.roles(client, code, tokens)
    if teller == tokens[0]:  # the host cannot leave: make somebody else the storyteller
        assert test_mirage.post(client, f"/rooms/{code}/skip", token=tokens[0]).status_code == 200
        teller, others, by_id = test_mirage.roles(client, code, tokens)
    assert leave(client, code, teller).status_code == 200
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "clue"
    new_teller, others, by_id = test_mirage.roles(client, code, [t for t in tokens if t != teller])
    assert new_teller != teller
    # the round plays through with three players
    test_mirage.tell(client, code, new_teller)
    test_mirage.place_all(client, code, others)
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "vote"


def test_mirage_somebody_leaves_while_cards_are_being_put_down(client):
    code, tokens = test_mirage.started(client, players=5)
    teller, others, by_id = test_mirage.roles(client, code, tokens)
    test_mirage.tell(client, code, teller)
    quitter = next(t for t in others if t != tokens[0])
    rest = [t for t in others if t != quitter]
    test_mirage.place_all(client, code, rest[:-1])
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "pick"
    # the last person still to put a card leaves: the round does not wait for them
    pending_token = rest[-1]
    assert leave(client, code, quitter).status_code == 200
    test_mirage.place_all(client, code, [pending_token])
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "vote"


def test_mirage_somebody_leaves_while_voting_and_the_last_vote_counts(client):
    code, tokens = test_mirage.started(client, players=5)
    teller, others, by_id = test_mirage.roles(client, code, tokens)
    test_mirage.tell(client, code, teller)
    test_mirage.place_all(client, code, others)
    quitter = next(t for t in others if t != tokens[0])
    voters = [t for t in others if t != quitter]
    for t in voters[:-1]:
        table = test_mirage.table_cards(client, code, t)
        card = next(c for c in table if not c["mine"])["cardId"]
        assert test_mirage.vote_for(client, code, t, card).status_code == 200
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "vote"
    t = voters[-1]
    table = test_mirage.table_cards(client, code, t)
    card = next(c for c in table if not c["mine"])["cardId"]
    # the quitter never voted; once they leave the last vote ends the round
    assert leave(client, code, quitter).status_code == 200
    assert test_mirage.vote_for(client, code, t, card).status_code == 200
    assert test_mirage.state(client, code, tokens[0])["mirage"]["phase"] == "result"


def test_mirage_the_host_ends_the_game_and_it_is_counted_as_the_hosts_choice(client):
    code, tokens = test_mirage.started(client, players=4)
    assert test_mirage.post(client, f"/rooms/{code}/end", token=tokens[1]).status_code == 403
    assert test_mirage.post(client, f"/rooms/{code}/end", token=tokens[0]).status_code == 200
    s = test_mirage.state(client, code, tokens[2])
    assert s["room"]["status"] == "finished" and s["endReason"] == "host"


def test_mirage_somebody_who_left_cannot_come_back_with_the_old_token(client):
    code, tokens = test_mirage.started(client, players=4)
    assert leave(client, code, tokens[3]).status_code == 200
    resp = client.get(f"/api/mirage/rooms/{code}/state?token={tokens[3]}")
    assert resp.status_code == 403 and resp.get_json()["removed"] == "left"
    # leaving twice is harmless
    assert leave(client, code, tokens[3]).status_code == 200
