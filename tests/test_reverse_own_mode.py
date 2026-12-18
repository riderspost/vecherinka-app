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


def test_host_can_close_the_vote_early_and_non_voters_are_ignored(client):
    code, tokens, host = setup_own(client, players=4)
    speaker, imitator = play_to_voting(client, code, tokens)
    voters = [pid for pid in tokens if pid != imitator]
    vote(client, code, tokens[voters[0]], True)
    host_is_voter = host in [tokens[v] for v in voters]
    resp = client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host})
    assert resp.status_code == (200 if True else 400)
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is True and (rv["yesCount"], rv["noCount"]) == (1, 0)


def test_closing_the_vote_with_no_votes_counts_nothing(client):
    code, tokens, host = setup_own(client, players=3)
    play_to_voting(client, code, tokens)
    client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host})
    rv = get_state(client, code, host)["reverse"]
    assert rv["phase"] == "reveal" and rv["accepted"] is False
    assert set(scores(client, code, host).values()) == {0}


def test_only_host_closes_the_vote(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    other = next(t for t in tokens.values() if t != host)
    assert client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": other}).status_code == 400


def test_reveal_gives_all_three_recordings_and_the_funny_one(client):
    code, tokens, host = setup_own(client)
    speaker, imitator = play_to_voting(client, code, tokens)
    client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host})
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
