"""«Наоборот»: режим «свои фразы» (голосом, с голосованием) и смешные записи раундов."""
import math

from server.reverse_game import cut_by_length, find_cut, own_piece_count
from test_reverse_game import (
    EMOJIS,
    create_room,
    distinct_chunk,
    get_state,
    join,
    make_wav,
    read_samples,
    round_roles,
    upload,
)

RATE = 16000


def setup_own(client, players=3):
    host = client.post(
        "/api/reverse/rooms",
        json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂", "mode": "own"},
    ).get_json()
    code = host["code"]
    tokens = {host["playerId"]: host["token"]}
    for i in range(players - 1):
        res = join(client, code, f"P{i}", EMOJIS[i]).get_json()
        tokens[res["playerId"]] = res["token"]
    resp = client.post(f"/api/reverse/rooms/{code}/start", json={"token": host["token"]})
    assert resp.status_code == 200, resp.get_json()
    return code, tokens, host["token"]


def speech(seconds, seed=1):
    """Speech with a short pause every ~2.5 s, like a phrase or a song with breaths."""
    out = []
    n = 0
    while len(out) < int(seconds * RATE):
        out += distinct_chunk(int(2.3 * RATE), seed + n) + [0] * int(0.4 * RATE)
        n += 1
    return out[: int(seconds * RATE)]


def play_to_voting(client, code, tokens, seconds=6):
    speaker, imitator, rv = round_roles(client, code, tokens)
    resp = upload(client, code, tokens[speaker], "original", make_wav(speech(seconds)))
    assert resp.status_code == 200, resp.get_json()
    rv = get_state(client, code, tokens[imitator])["reverse"]
    for i in range(rv["chunkCount"]):
        resp = upload(client, code, tokens[imitator], "imitation", make_wav(distinct_chunk(5000, 50 + i)), index=i)
        assert resp.status_code == 200, resp.get_json()
    resp = upload(client, code, tokens[imitator], "guess", make_wav(distinct_chunk(6000, 99)))
    assert resp.status_code == 200, resp.get_json()
    return speaker, imitator


def vote(client, code, token, accept):
    return client.post(f"/api/reverse/rooms/{code}/vote", json={"token": token, "accept": accept})


def scores(client, code, token):
    return {p["id"]: p["totalScore"] for p in get_state(client, code, token)["players"]}


# --- создание и режим ---


def test_mode_is_stored_and_shown_in_state(client):
    code, tokens, host = setup_own(client)
    st = get_state(client, code, host)
    assert st["room"]["reverseMode"] == "own"
    assert st["reverse"]["mode"] == "own"
    assert "phrase" not in st["reverse"] and "chunks" not in st["reverse"]


def test_default_mode_is_computer_and_bad_mode_is_refused(client):
    host = create_room(client)
    assert get_state(client, host["code"], host["token"])["room"]["reverseMode"] == "computer"
    resp = client.post("/api/reverse/rooms", json={"name": "H", "avatarType": "emoji", "avatarValue": "🙂", "mode": "x"})
    assert resp.status_code == 400


def test_own_mode_needs_no_phrase_blocks(client, raw_db):
    raw_db.execute("UPDATE reverse_blocks SET status = 'off' WHERE status = 'active'")
    raw_db.commit()
    try:
        code, tokens, host = setup_own(client)
        assert get_state(client, code, host)["room"]["status"] == "playing"
    finally:
        raw_db.execute("UPDATE reverse_blocks SET status = 'active' WHERE status = 'off'")
        raw_db.commit()


def test_own_mode_hidden_block_is_not_offered_to_the_admin_or_the_game(client, raw_db):
    setup_own(client)
    row = raw_db.execute("SELECT status FROM reverse_blocks WHERE status = 'own'").fetchone()
    assert row is not None


# --- нарезка по времени ---


def test_piece_count_follows_length():
    assert own_piece_count([0] * (3 * RATE), RATE) == 2
    assert own_piece_count([0] * (7 * RATE), RATE) == 3
    assert own_piece_count([0] * (12 * RATE), RATE) == 5


def test_pieces_are_two_to_three_seconds_and_glue_back_exactly():
    take = speech(10)
    pieces = cut_by_length(take, RATE)
    assert [s for p in pieces for s in p] == take
    assert len(pieces) == 4
    for p in pieces:
        assert 1.5 <= len(p) / RATE <= 3.5


def test_cuts_move_to_the_pauses():
    take = speech(10)
    pieces = cut_by_length(take, RATE)
    edge = 0
    for p in pieces[:-1]:
        edge += len(p)
        window = take[edge - 800 : edge + 800]
        assert window.count(0) > 400  # the cut sits inside a silent stretch


def test_short_take_still_splits_in_two():
    pieces = cut_by_length(speech(1.0), RATE)
    assert len(pieces) == 2


# --- раунд ---


def test_round_goes_through_recording_guess_and_voting(client):
    code, tokens, host = setup_own(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    assert rv["phase"] == "recording_original"
    upload(client, code, tokens[speaker], "original", make_wav(speech(7)))
    rv = get_state(client, code, tokens[imitator])["reverse"]
    assert rv["phase"] == "recording_imitation" and rv["chunkCount"] == 3
    for i in range(3):
        upload(client, code, tokens[imitator], "imitation", make_wav(distinct_chunk(5000, i)), index=i)
    assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "recording_guess"
    # only the one who repeated may record the guess
    other = next(t for pid, t in tokens.items() if pid not in (speaker, imitator))
    assert upload(client, code, other, "guess", make_wav(distinct_chunk(5000, 7))).status_code == 400
    assert upload(client, code, tokens[imitator], "guess", make_wav(distinct_chunk(5000, 7))).status_code == 200
    assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "voting"
    # and only once
    assert upload(client, code, tokens[imitator], "guess", make_wav(distinct_chunk(5000, 8))).status_code == 400


def test_guess_upload_only_in_its_phase(client):
    code, tokens, host = setup_own(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    assert upload(client, code, tokens[imitator], "guess", make_wav(distinct_chunk(5000, 1))).status_code == 400


def test_voting_screen_audio_visibility(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    voter = next(iter(set(tokens) - {imitator}))
    rv = get_state(client, code, tokens[voter])["reverse"]
    assert rv["originalUrl"] and rv["funnyUrl"] and rv["guessAudioUrl"]
    assert rv["voterCount"] == 2 and rv["votedCount"] == 0
    mine = get_state(client, code, tokens[imitator])["reverse"]
    assert mine["guessAudioUrl"] and "originalUrl" not in mine and "funnyUrl" not in mine


def test_guesser_cannot_vote_and_votes_are_validated(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    assert vote(client, code, tokens[imitator], True).status_code == 400
    assert vote(client, code, tokens[speaker], "yes").status_code == 400
    assert vote(client, code, tokens[speaker], True).status_code == 200
    assert vote(client, code, tokens[speaker], False).status_code == 400  # already voted


def test_votes_stay_hidden_until_the_end(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    vote(client, code, tokens[voters[0]], True)
    rv = get_state(client, code, tokens[voters[1]])["reverse"]
    assert rv["phase"] == "voting" and rv["votedCount"] == 1 and "yesCount" not in rv
    assert rv["myVote"] is None
    assert get_state(client, code, tokens[voters[0]])["reverse"]["myVote"] is True


def test_accepted_by_majority_scores_2_and_1(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    for pid, yes in zip(voters, (True, True, False)):
        vote(client, code, tokens[pid], yes)
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is True
    assert (rv["yesCount"], rv["noCount"]) == (2, 1)
    sc = scores(client, code, host)
    assert sc[imitator] == 2 and sc[speaker] == 1


def test_tie_counts_as_guessed(client):
    code, tokens, host = setup_own(client, players=3)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    vote(client, code, tokens[voters[0]], True)
    vote(client, code, tokens[voters[1]], False)
    rv = get_state(client, code, host)["reverse"]
    assert rv["accepted"] is True
    assert scores(client, code, host)[imitator] == 2


def test_rejected_gives_no_points(client):
    code, tokens, host = setup_own(client, players=3)
    speaker, imitator = play_to_voting(client, code, tokens)
    for pid in tokens:
        if pid != imitator:
            vote(client, code, tokens[pid], False)
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is False
    assert set(scores(client, code, host).values()) == {0}


def test_two_players_the_speaker_decides(client):
    code, tokens, host = setup_own(client, players=2)
    speaker, imitator = play_to_voting(client, code, tokens)
    assert get_state(client, code, tokens[speaker])["reverse"]["voterCount"] == 1
    vote(client, code, tokens[speaker], True)
    assert scores(client, code, host)[imitator] == 2


def test_vote_cannot_be_closed_early_even_by_the_host(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    vote(client, code, tokens[voters[0]], True)
    resp = client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host})
    assert resp.status_code == 400
    assert get_state(client, code, host)["reverse"]["phase"] == "voting"
    other = next(t for t in tokens.values() if t != host)
    assert client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": other}).status_code == 400


def test_removing_the_stalled_voter_closes_the_vote(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    host_id = next(pid for pid, t in tokens.items() if t == host)
    stalled = next(pid for pid in voters if pid != host_id)
    for pid in voters:
        if pid != stalled:
            vote(client, code, tokens[pid], True)
    assert get_state(client, code, host)["reverse"]["phase"] == "voting"
    resp = client.post(f"/api/rooms/{code}/kick", json={"token": host, "playerId": stalled})
    assert resp.status_code == 200, resp.get_json()
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is True


def test_reveal_gives_all_three_recordings_and_the_funny_one(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    for pid in tokens:
        if pid != imitator:
            vote(client, code, tokens[pid], True)
    rv = get_state(client, code, tokens[imitator])["reverse"]
    assert rv["originalUrl"] and rv["funnyUrl"] and rv["guessAudioUrl"]


def test_funny_recording_is_the_repeat_turned_back(client, raw_db):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    rnd = raw_db.execute("SELECT imitation_file, imitation_back_file FROM reverse_rounds").fetchone()
    assert read_samples(rnd["imitation_back_file"]) == read_samples(rnd["imitation_file"])[::-1]


def test_summary_has_funny_urls_for_every_finished_round_and_no_phrase(client):
    code, tokens, host = setup_own(client, players=2)
    for _ in range(2):
        speaker, imitator = play_to_voting(client, code, tokens)
        vote(client, code, tokens[speaker], True)
        client.post(f"/api/reverse/rooms/{code}/next", json={"token": host})
    client.post(f"/api/reverse/rooms/{code}/end", json={"token": host})
    st = get_state(client, code, host)
    assert st["room"]["status"] == "finished"
    assert len(st["summary"]) == 2
    for r in st["summary"]:
        assert r["funnyUrl"].startswith("/uploads/") and r["phrase"] is None
        assert r["correctNames"]


def test_computer_mode_exposes_funny_url_at_reveal_and_in_summary(client):
    from test_reverse_game import play_to_guessing, setup_game

    code, tokens, host = setup_game(client, players=2)
    speaker, imitator = play_to_guessing(client, code, tokens)
    client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host})
    rv = get_state(client, code, host)["reverse"]
    assert rv["funnyUrl"] and rv["funnyUrl"] == rv["guessUrl"]
    assert rv["mode"] == "computer"


def test_answer_endpoint_is_closed_in_own_mode(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    resp = client.post(f"/api/reverse/rooms/{code}/answer", json={"token": tokens[speaker], "optionIndex": 0})
    assert resp.status_code == 400


def test_discard_removes_the_guess_files(client, raw_db):
    import os
    from server.rooms_common import UPLOAD_DIR

    code, tokens, host = setup_own(client)
    play_to_voting(client, code, tokens)
    name = raw_db.execute("SELECT guess_file FROM reverse_rounds").fetchone()["guess_file"]
    assert os.path.exists(os.path.join(UPLOAD_DIR, name))
    client.post(f"/api/rooms/{code}/discard", json={"token": host})
    assert not os.path.exists(os.path.join(UPLOAD_DIR, name))


# --- выбор границ: куски от 1,2 с, разброс до 1,4 раза, самая тихая пауза ---


def lengths(pieces):
    return [len(p) / RATE for p in pieces]


def take_with_pauses(segments, pause=0.3, quiet=0, seed=1):
    """Speech segments (seconds) separated by pauses; `quiet` is the level of the pause samples."""
    out = []
    for n, seconds in enumerate(segments):
        out += distinct_chunk(int(seconds * RATE), seed + n)
        if n < len(segments) - 1:
            out += [quiet] * int(pause * RATE)
    return out


def test_picks_the_quietest_valid_pause():
    # две паузы подходят по длине кусков; первая с лёгким шумом, вторая полностью тихая
    a, b, c = distinct_chunk(int(1.8 * RATE), 1), distinct_chunk(int(0.4 * RATE), 2), distinct_chunk(int(1.8 * RATE), 3)
    noisy = [(i % 5) * 30 - 60 for i in range(int(0.3 * RATE))]
    take = a + noisy + b + [0] * int(0.3 * RATE) + c
    assert own_piece_count(take, RATE) == 2
    pieces = cut_by_length(take, RATE)
    assert [s for p in pieces for s in p] == take
    first_len = len(pieces[0])
    silent_start = len(a) + len(noisy) + len(b)
    assert silent_start <= first_len <= silent_start + int(0.3 * RATE)


def test_ignores_pause_that_leaves_a_too_short_piece():
    # самая тихая пауза на 0,5 с от начала, куски были бы 0,5 и 3 с, так нельзя
    take = take_with_pauses([0.5, 1.4, 1.4], quiet=0)
    take = take[:int(0.5 * RATE)] + [0] * int(0.3 * RATE) + take[int(0.8 * RATE):]
    pieces = cut_by_length(take, RATE)
    assert all(x >= 1.2 for x in lengths(pieces))


def test_ratio_between_longest_and_shortest_is_at_most_1_4():
    take = take_with_pauses([1.3, 0.3, 1.4, 1.9], pause=0.3)  # паузы на 1.45, 2.05+... разные
    pieces = cut_by_length(take, RATE)
    ls = lengths(pieces)
    assert min(ls) >= 1.2 and max(ls) / min(ls) <= 1.4


def test_without_a_fitting_pause_cuts_into_equal_parts():
    # пауза в самом начале и в самом конце: подходящих разрезов нет
    take = [0] * int(0.5 * RATE) + distinct_chunk(int(4 * RATE), 5) + [0] * int(0.5 * RATE)
    pieces = cut_by_length(take, RATE)
    ls = lengths(pieces)
    assert [s for p in pieces for s in p] == take
    assert abs(ls[0] - ls[1]) < 0.01


def test_continuous_speech_is_cut_into_equal_parts():
    take = distinct_chunk(6 * RATE, 9)
    pieces = cut_by_length(take, RATE)
    ls = lengths(pieces)
    assert len(pieces) == own_piece_count(take, RATE)
    assert max(ls) - min(ls) < 0.01


def test_pieces_never_shorter_than_1_2_seconds_for_minimum_take():
    pieces = cut_by_length(distinct_chunk(int(2.4 * RATE), 3), RATE)
    assert len(pieces) == 2 and all(x >= 1.2 - 1e-6 for x in lengths(pieces))


# --- минимальная длина записи ---


def test_too_short_original_is_refused_in_own_mode_and_can_be_redone(client):
    code, tokens, host = setup_own(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    resp = upload(client, code, tokens[speaker], "original", make_wav(distinct_chunk(int(2.0 * RATE), 4)))
    assert resp.status_code == 400
    assert "2,4" in resp.get_json()["error"]
    assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "recording_original"
    resp = upload(client, code, tokens[speaker], "original", make_wav(distinct_chunk(int(2.5 * RATE), 4)))
    assert resp.status_code == 200, resp.get_json()


def test_exactly_minimum_original_is_accepted_in_own_mode(client):
    code, tokens, host = setup_own(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    resp = upload(client, code, tokens[speaker], "original", make_wav(distinct_chunk(int(2.4 * RATE), 4)))
    assert resp.status_code == 200, resp.get_json()


# --- «Не могу угадать» ---


def play_to_guess(client, code, tokens, seconds=6):
    speaker, imitator, rv = round_roles(client, code, tokens)
    resp = upload(client, code, tokens[speaker], "original", make_wav(speech(seconds)))
    assert resp.status_code == 200, resp.get_json()
    rv = get_state(client, code, tokens[imitator])["reverse"]
    for i in range(rv["chunkCount"]):
        upload(client, code, tokens[imitator], "imitation", make_wav(distinct_chunk(5000, 50 + i)), index=i)
    assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "recording_guess"
    return speaker, imitator


def giveup(client, code, token):
    return client.post(f"/api/reverse/rooms/{code}/giveup", json={"token": token})


def listeners(tokens, speaker, imitator):
    return [pid for pid in tokens if pid not in (speaker, imitator)]


def test_giving_up_opens_a_vote_of_the_listeners_only(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_guess(client, code, tokens)
    assert giveup(client, code, tokens[imitator]).status_code == 200
    rv = get_state(client, code, tokens[imitator])["reverse"]
    assert rv["phase"] == "voting" and rv["gaveUp"] is True and rv["voterCount"] == 2
    # the guesser may compare the original with their own recording right away
    assert rv["originalUrl"] and rv["funnyUrl"]
    assert vote(client, code, tokens[imitator], True).status_code == 400
    assert vote(client, code, tokens[speaker], True).status_code == 400
    assert get_state(client, code, tokens[speaker])["reverse"]["voterCount"] == 2


def test_only_the_guesser_can_give_up_and_only_while_guessing(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator, rv = round_roles(client, code, tokens)
    assert giveup(client, code, tokens[imitator]).status_code == 400  # too early
    speaker, imitator = play_to_guess(client, code, tokens)
    assert giveup(client, code, tokens[speaker]).status_code == 400
    assert giveup(client, code, tokens[listeners(tokens, speaker, imitator)[0]]).status_code == 400
    assert giveup(client, code, tokens[imitator]).status_code == 200
    assert giveup(client, code, tokens[imitator]).status_code == 400  # and only once


def test_riddle_fair_by_majority_gives_the_speaker_one_point_and_the_guesser_none(client):
    code, tokens, host = setup_own(client, players=5)
    speaker, imitator = play_to_guess(client, code, tokens)
    giveup(client, code, tokens[imitator])
    a, b, c = listeners(tokens, speaker, imitator)
    vote(client, code, tokens[a], True)
    vote(client, code, tokens[b], True)
    assert get_state(client, code, host)["reverse"]["phase"] == "voting"  # waits for the third
    vote(client, code, tokens[c], False)
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is True and rv["gaveUp"] is True
    assert (rv["yesCount"], rv["noCount"]) == (2, 1)
    sc = scores(client, code, host)
    assert sc[speaker] == 1 and sc[imitator] == 0


def test_riddle_fair_tie_counts_as_fair(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_guess(client, code, tokens)
    giveup(client, code, tokens[imitator])
    a, b = listeners(tokens, speaker, imitator)
    vote(client, code, tokens[a], True)
    vote(client, code, tokens[b], False)
    assert scores(client, code, host)[speaker] == 1


def test_riddle_too_hard_gives_nobody_points(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_guess(client, code, tokens)
    giveup(client, code, tokens[imitator])
    a, b = listeners(tokens, speaker, imitator)
    vote(client, code, tokens[a], False)
    vote(client, code, tokens[b], False)
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is False
    assert set(scores(client, code, host).values()) == {0}


def test_giving_up_with_no_listeners_goes_straight_to_the_reveal(client):
    code, tokens, host = setup_own(client, players=2)
    speaker, imitator = play_to_guess(client, code, tokens)
    giveup(client, code, tokens[imitator])
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is False
    assert set(scores(client, code, host).values()) == {0}


def test_removing_a_stalled_listener_after_giving_up_closes_the_vote(client):
    code, tokens, host = setup_own(client, players=5)
    speaker, imitator = play_to_guess(client, code, tokens)
    giveup(client, code, tokens[imitator])
    host_id = next(pid for pid, t in tokens.items() if t == host)
    a, b, c = listeners(tokens, speaker, imitator)
    stalled = next(pid for pid in (a, b, c) if pid != host_id)
    for pid in (a, b, c):
        if pid != stalled:
            vote(client, code, tokens[pid], True)
    client.post(f"/api/rooms/{code}/kick", json={"token": host, "playerId": stalled})
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and scores(client, code, host)[speaker] == 1


# --- зрители при удалённой игре ---


def test_others_watch_the_guesser_in_own_mode(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload(client, code, tokens[speaker], "original", make_wav(speech(6)))
    watcher = listeners(tokens, speaker, imitator)[0]
    w = get_state(client, code, tokens[watcher])["reverse"]["watch"]
    # listeners get the reversed recording first: the straight original stays hidden until the vote
    assert w["reversedUrl"] and "originalUrl" not in w and w["pieces"] == [] and w["finalUrl"] is None
    upload(client, code, tokens[imitator], "imitation", make_wav(distinct_chunk(5000, 1)), index=0)
    w = get_state(client, code, tokens[watcher])["reverse"]["watch"]
    assert len(w["pieces"]) == 1
    # the speaker watches too, the guesser never gets the original
    assert "watch" in get_state(client, code, tokens[speaker])["reverse"]
    assert "watch" not in get_state(client, code, tokens[imitator])["reverse"]
    n = get_state(client, code, tokens[imitator])["reverse"]["chunkCount"]
    for i in range(1, n):
        upload(client, code, tokens[imitator], "imitation", make_wav(distinct_chunk(5000, 1 + i)), index=i)
    w = get_state(client, code, tokens[watcher])["reverse"]["watch"]
    assert len(w["pieces"]) == n and w["finalUrl"]
    assert "watch" not in get_state(client, code, tokens[imitator])["reverse"]


def test_nothing_is_shown_to_watchers_when_everybody_sits_together(client):
    host = client.post(
        "/api/reverse/rooms",
        json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂", "mode": "own", "together": True},
    ).get_json()
    code = host["code"]
    tokens = {host["playerId"]: host["token"]}
    for i in range(2):
        res = join(client, code, f"P{i}", EMOJIS[i]).get_json()
        tokens[res["playerId"]] = res["token"]
    client.post(f"/api/reverse/rooms/{code}/start", json={"token": host["token"]})
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload(client, code, tokens[speaker], "original", make_wav(speech(6)))
    for pid, t in tokens.items():
        assert "watch" not in get_state(client, code, t)["reverse"]


def test_computer_mode_watchers_get_only_the_reversed_original(client):
    from test_reverse_game import setup_game
    code, tokens, host = setup_game(client, players=4)
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload(client, code, tokens[speaker], "original", make_wav(distinct_chunk(8000, 3)), index=0)
    upload(client, code, tokens[speaker], "original", make_wav(distinct_chunk(8000, 4)), index=1)
    watcher = next(pid for pid in tokens if pid not in (speaker, imitator))
    w = get_state(client, code, tokens[watcher])["reverse"]["watch"]
    assert w == {"reversedUrl": w["reversedUrl"]} and w["reversedUrl"]
    assert "watch" not in get_state(client, code, tokens[speaker])["reverse"]
    assert "watch" not in get_state(client, code, tokens[imitator])["reverse"]


def test_reveal_lists_who_earned_what_in_own_mode(client):
    code, tokens, host = setup_own(client, players=3)
    speaker, imitator = play_to_voting(client, code, tokens)
    for pid in tokens:
        if pid != imitator:
            vote(client, code, tokens[pid], True)
    gains = get_state(client, code, host)["reverse"]["gains"]
    assert gains[imitator]["points"] == 2 and gains[imitator]["reasons"]
    assert gains[speaker]["points"] == 1 and gains[speaker]["reasons"]


def test_reveal_gains_are_zero_when_the_guess_is_rejected(client):
    code, tokens, host = setup_own(client, players=3)
    speaker, imitator = play_to_voting(client, code, tokens)
    for pid in tokens:
        if pid != imitator:
            vote(client, code, tokens[pid], False)
    gains = get_state(client, code, host)["reverse"]["gains"]
    assert gains[imitator]["points"] == 0 and gains[speaker]["points"] == 0
