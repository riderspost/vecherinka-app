import array
import io
import itertools
import json
import os
import wave

from server.reverse_game import (
    MIN_PLAYERS,
    OPTIONS_COUNT,
    find_cut,
    split_chunks,
    total_rounds_for,
    roles_for_round,
)
from server.reverse_seed import BLOCKS
from server.rooms_common import UPLOAD_DIR

EMOJIS = ["🐸", "🦊", "🐼", "🐵", "🐶"]


def make_wav(samples=None, rate=16000, channels=1, seconds=1.0):
    if samples is None:
        samples = [(i * 37) % 2000 - 1000 for i in range(int(rate * seconds))]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(array.array("h", samples * channels if channels > 1 else samples).tobytes())
    return buf.getvalue()


def read_samples(filename):
    with wave.open(os.path.join(UPLOAD_DIR, filename), "rb") as w:
        arr = array.array("h")
        arr.frombytes(w.readframes(w.getnframes()))
    return list(arr)


def create_room(client, name="Host", avatar="🙂"):
    resp = client.post("/api/reverse/rooms", json={"name": name, "avatarType": "emoji", "avatarValue": avatar})
    assert resp.status_code == 200
    return resp.get_json()


def join(client, code, name, avatar, device_id=None):
    payload = {"name": name, "avatarType": "emoji", "avatarValue": avatar}
    if device_id:
        payload["deviceId"] = device_id
    return client.post(f"/api/rooms/{code}/join", json=payload)


def get_state(client, code, token):
    resp = client.get(f"/api/reverse/rooms/{code}/state?token={token}")
    assert resp.status_code == 200
    return resp.get_json()


def upload(client, code, token, kind, data, index=None):
    form = {"token": token, "file": (io.BytesIO(data), "rec.wav")}
    if index is not None:
        form["index"] = str(index)
    return client.post(f"/api/reverse/rooms/{code}/{kind}", data=form, content_type="multipart/form-data")


def setup_game(client, players=3):
    """Creates a room with `players` players, starts it; returns (code, tokens_by_id, host_token)."""
    host = create_room(client)
    code = host["code"]
    tokens = {host["playerId"]: host["token"]}
    for i in range(players - 1):
        resp = join(client, code, f"P{i}", EMOJIS[i])
        assert resp.status_code == 200
        tokens[resp.get_json()["playerId"]] = resp.get_json()["token"]
    resp = client.post(f"/api/reverse/rooms/{code}/start", json={"token": host["token"]})
    assert resp.status_code == 200
    return code, tokens, host["token"]


def round_roles(client, code, tokens):
    any_token = next(iter(tokens.values()))
    rv = get_state(client, code, any_token)["reverse"]
    return rv["speakerId"], rv["imitatorId"], rv


def distinct_chunk(n, seed):
    """A chunk whose samples are unique to (seed), so merges can be checked sample by sample."""
    return [((seed * 7919 + i * 31) % 30000) - 15000 for i in range(n)]


def upload_all(client, code, token, kind, count, seed_base=1):
    """Uploads `count` chunks in order; returns the sample lists that were sent."""
    sent = []
    for i in range(count):
        samples = distinct_chunk(4000 + 100 * i, seed_base + i)
        resp = upload(client, code, token, kind, make_wav(samples), index=i)
        assert resp.status_code == 200, resp.get_json()
        sent.append(samples)
    return sent


def speech_take(seed=1, loud=8000, pause=2400):
    """One take of a phrase: speech, a short pause in the middle, more speech."""
    return distinct_chunk(loud, seed) + [0] * pause + distinct_chunk(loud, seed + 1)


def upload_original(client, code, token, seed=1):
    """The speaker's single take; returns the samples that were sent."""
    samples = speech_take(seed)
    resp = upload(client, code, token, "original", make_wav(samples))
    assert resp.status_code == 200, resp.get_json()
    return samples


def original_pieces(raw_db):
    """The pieces the server cut the take into, in reading order."""
    rows = raw_db.execute(
        "SELECT file FROM reverse_chunks WHERE kind = 'original' ORDER BY idx"
    ).fetchall()
    return [read_samples(r["file"]) for r in rows]


def play_to_guessing(client, code, tokens):
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload_original(client, code, tokens[speaker])
    upload_all(client, code, tokens[imitator], "imitation", rv["chunkCount"])
    return speaker, imitator


def test_seed_blocks_are_loaded(raw_db):
    blocks = raw_db.execute("SELECT COUNT(*) AS c FROM reverse_blocks WHERE status = 'active'").fetchone()["c"]
    phrases = raw_db.execute("SELECT COUNT(*) AS c FROM reverse_phrases").fetchone()["c"]
    assert blocks >= len(BLOCKS) >= 20
    assert phrases >= sum(len(b) for b in BLOCKS)


def test_seed_blocks_are_made_of_lookalike_phrases():
    all_texts = [t for block in BLOCKS for t in block]
    assert len(set(all_texts)) == len(all_texts)  # a phrase lives in exactly one block
    for block in BLOCKS:
        assert len(block) >= OPTIONS_COUNT
        assert len(set(block)) == len(block)
        for a, b in itertools.combinations(block, 2):
            # Similar length, so the recording's duration alone doesn't give the answer away...
            assert abs(len(a.split()) - len(b.split())) <= 2, (a, b)
            # ...and built from largely the same words, only swapped for sound-alikes.
            assert set(a.lower().split()) & set(b.lower().split()), (a, b)


def test_join_reports_game_type(client):
    room = create_room(client)
    resp = client.get(f"/api/rooms/{room['code']}/taken-emojis")
    assert resp.get_json()["gameType"] == "reverse"


def test_start_needs_host_and_enough_players(client):
    room = create_room(client)
    code = room["code"]
    resp = client.post(f"/api/reverse/rooms/{code}/start", json={"token": room["token"]})
    assert resp.status_code == 400  # alone in the room
    guest = join(client, code, "Guest", "🐸").get_json()
    resp = client.post(f"/api/reverse/rooms/{code}/start", json={"token": guest["token"]})
    assert resp.status_code == 400  # only the host can start
    resp = client.post(f"/api/reverse/rooms/{code}/start", json={"token": room["token"]})
    assert resp.status_code == 200
    assert MIN_PLAYERS == 2


def test_two_player_game_works_end_to_end(client):
    code, tokens, host_token = setup_game(client, players=2)
    for round_number in (1, 2):
        speaker, imitator, rv = round_roles(client, code, tokens)
        assert rv["roundNumber"] == round_number
        assert speaker != imitator
        play_to_guessing(client, code, tokens)
        rv = get_state(client, code, tokens[imitator])["reverse"]
        assert rv["guesserCount"] == 1  # only the imitator can guess
        assert len(rv["options"]) == 4
        client.post(f"/api/reverse/rooms/{code}/answer", json={"token": tokens[imitator], "optionIndex": 0})
        assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "reveal"
        assert client.post(f"/api/reverse/rooms/{code}/next", json={"token": host_token}).status_code == 200
    state = get_state(client, code, host_token)
    assert state["room"]["status"] == "playing"  # no round limit: a 3rd round has started
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token}).status_code == 200
    state = get_state(client, code, host_token)
    assert state["room"]["status"] == "finished"
    assert len(state["summary"]) == 2


def test_same_device_cannot_join_twice(client):
    room = create_room(client)
    assert join(client, room["code"], "A", "🐸", device_id="dev-1").status_code == 200
    assert join(client, room["code"], "B", "🦊", device_id="dev-1").status_code == 400
    assert join(client, room["code"], "C", "🐼", device_id="dev-2").status_code == 200


def test_phrase_only_visible_to_speaker(client):
    code, tokens, _ = setup_game(client)
    speaker, _imitator, _ = round_roles(client, code, tokens)
    for pid, token in tokens.items():
        rv = get_state(client, code, token)["reverse"]
        assert rv["phase"] == "recording_original"
        if pid == speaker:
            assert rv["phrase"]
        else:
            assert "phrase" not in rv
            assert "options" not in rv


def test_split_chunks_makes_two_halves_between_words():
    assert split_chunks("Тёща купила зелёный чемодан") == ["Тёща купила", "зелёный чемодан"]
    assert split_chunks("Дядя Миша ловит синих лягушек") == ["Дядя Миша ловит", "синих лягушек"]
    assert split_chunks("Поезд опоздал из-за пингвина") == ["Поезд опоздал", "из-за пингвина"]
    # balanced by spoken length (vowels), not by word count
    assert split_chunks("Я забыл пароль от соседского самоката")[0] != "Я забыл пароль от"
    # a piece doesn't end on a preposition when there is a nearly-as-good cut
    assert split_chunks("Я забыл пароль от соседского самоката") == ["Я забыл пароль", "от соседского самоката"]
    assert split_chunks("Один") == ["Один"]
    assert split_chunks("Привет мир") == ["Привет", "мир"]
    # A dash standing alone sticks to the word before it instead of being a "word".
    assert split_chunks("Тише едешь — дальше будешь") == ["Тише едешь —", "дальше будешь"]


def test_round_has_chunks_and_only_speaker_sees_the_text(client):
    code, tokens, _ = setup_game(client)
    speaker, _imitator, _ = round_roles(client, code, tokens)
    for pid, token in tokens.items():
        rv = get_state(client, code, token)["reverse"]
        assert rv["chunkCount"] >= 2
        assert rv["originalDone"] == 0
        if pid == speaker:
            assert len(rv["chunks"]) == rv["chunkCount"]
            assert " ".join(rv["chunks"]) == rv["phrase"]
        else:
            assert "chunks" not in rv


def test_original_upload_rules(client):
    code, tokens, _ = setup_game(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    good = make_wav(speech_take())
    assert upload(client, code, tokens[imitator], "original", good).status_code == 400
    assert upload(client, code, tokens[speaker], "original", b"not a wav").status_code == 400
    assert upload(client, code, tokens[speaker], "original", make_wav(channels=2)).status_code == 400
    assert upload(client, code, tokens[speaker], "original", make_wav(seconds=0.05)).status_code == 400
    assert upload(client, code, tokens[speaker], "original", make_wav(seconds=13)).status_code == 400
    assert upload(client, code, tokens[speaker], "original", make_wav(rate=4000)).status_code == 400
    assert get_state(client, code, tokens[speaker])["reverse"]["originalDone"] == 0

    # a whole phrase may be longer than one imitation piece is allowed to be
    assert upload(client, code, tokens[speaker], "original", make_wav(seconds=10)).status_code == 200
    state = get_state(client, code, tokens[speaker])["reverse"]
    assert state["phase"] == "recording_imitation"
    assert state["originalDone"] == rv["chunkCount"]
    assert upload(client, code, tokens[speaker], "original", good).status_code == 400  # phase moved on


def test_imitation_pieces_with_a_different_sample_rate_are_rejected(client):
    code, tokens, _ = setup_game(client)
    speaker, imitator, _ = round_roles(client, code, tokens)
    upload_original(client, code, tokens[speaker])
    assert upload(client, code, tokens[imitator], "imitation", make_wav(rate=16000), index=0).status_code == 200
    resp = upload(client, code, tokens[imitator], "imitation", make_wav(rate=22050), index=1)
    assert resp.status_code == 400
    assert get_state(client, code, tokens[imitator])["reverse"]["imitationDone"] == 1


def test_take_is_cut_into_the_text_pieces_in_the_pause(client, raw_db):
    code, tokens, _ = setup_game(client)
    speaker, _imitator, rv = round_roles(client, code, tokens)
    sent = upload_original(client, code, tokens[speaker])
    pieces = original_pieces(raw_db)
    assert len(pieces) == rv["chunkCount"] == 2
    assert [x for piece in pieces for x in piece] == sent
    # the cut lands in the pause, so neither piece swallows speech from the other
    assert all(v == 0 for v in pieces[0][-200:]) or all(v == 0 for v in pieces[1][:200])
    assert max(abs(v) for v in pieces[0][:8000]) > 0 and max(abs(v) for v in pieces[1][-8000:]) > 0


def test_whole_recording_is_the_take_and_its_reverse(client, raw_db):
    code, tokens, _ = setup_game(client)
    speaker, _imitator, rv = round_roles(client, code, tokens)
    sent = upload_original(client, code, tokens[speaker])
    row = raw_db.execute("SELECT original_file, reversed_file FROM reverse_rounds").fetchone()
    assert read_samples(row["original_file"]) == sent
    assert read_samples(row["reversed_file"]) == sent[::-1]


def test_imitator_gets_whole_reversed_clip_then_pieces_last_words_first(client, raw_db):
    code, tokens, _ = setup_game(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload_original(client, code, tokens[speaker])
    sent = original_pieces(raw_db)

    for pid, token in tokens.items():
        view = get_state(client, code, token)["reverse"]
        assert view["phase"] == "recording_imitation"
        assert "originalUrl" not in view
        if pid != imitator:
            assert "reversedUrl" not in view and "portions" not in view
    view = get_state(client, code, tokens[imitator])["reverse"]
    assert view["reversedUrl"].endswith("_rev.wav")
    assert len(view["portions"]) == rv["chunkCount"]
    # Portion j is the j-th piece from the end of the phrase, itself reversed.
    for j, url in enumerate(view["portions"]):
        assert url.endswith("_rev.wav")
        assert read_samples(url.rsplit("/", 1)[1]) == sent[rv["chunkCount"] - 1 - j][::-1]


def test_imitation_chunk_upload_rules(client):
    code, tokens, _ = setup_game(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    good = make_wav(distinct_chunk(4000, 1))
    assert upload(client, code, tokens[imitator], "imitation", good, index=0).status_code == 400  # too early
    upload_original(client, code, tokens[speaker])
    assert upload(client, code, tokens[speaker], "imitation", good, index=0).status_code == 400
    assert upload(client, code, tokens[imitator], "imitation", good, index=1).status_code == 400
    assert upload(client, code, tokens[imitator], "imitation", good, index=0).status_code == 200
    state = get_state(client, code, tokens[imitator])["reverse"]
    assert state["imitationDone"] == 1 and state["phase"] == "recording_imitation"
    for i in range(1, rv["chunkCount"]):
        assert upload(client, code, tokens[imitator], "imitation", good, index=i).status_code == 200
    assert get_state(client, code, tokens[imitator])["reverse"]["phase"] == "guessing"


def test_guessers_hear_the_imitations_glued_in_order_and_reversed(client, raw_db):
    code, tokens, _ = setup_game(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    upload_original(client, code, tokens[speaker])
    heard = upload_all(client, code, tokens[imitator], "imitation", rv["chunkCount"], seed_base=50)
    row = raw_db.execute("SELECT imitation_file, imitation_back_file FROM reverse_rounds").fetchone()
    glued = [x for chunk in heard for x in chunk]
    assert read_samples(row["imitation_file"]) == glued
    # Reversing the whole turns "last words first, each reversed" back into reading order.
    assert read_samples(row["imitation_back_file"]) == glued[::-1]


def test_perfect_imitation_reproduces_the_original(client, raw_db):
    """If the imitator repeats every portion exactly, the guessers hear the original phrase."""
    code, tokens, _ = setup_game(client)
    speaker, imitator, rv = round_roles(client, code, tokens)
    sent = upload_original(client, code, tokens[speaker])
    view = get_state(client, code, tokens[imitator])["reverse"]
    for j, url in enumerate(view["portions"]):
        portion = read_samples(url.rsplit("/", 1)[1])
        assert upload(client, code, tokens[imitator], "imitation", make_wav(portion), index=j).status_code == 200
    row = raw_db.execute("SELECT imitation_back_file FROM reverse_rounds").fetchone()
    assert read_samples(row["imitation_back_file"]) == sent


def test_guessing_options_and_scoring(client, raw_db):
    code, tokens, host_token = setup_game(client)
    speaker, imitator = play_to_guessing(client, code, tokens)
    rv = get_state(client, code, tokens[imitator])["reverse"]
    assert rv["phase"] == "guessing"
    assert len(rv["options"]) == 4
    assert len(set(rv["options"])) == 4
    assert rv["guessUrl"].endswith("_rev.wav")
    assert "correctIndex" not in rv
    assert "phrase" not in rv
    assert rv["guesserCount"] == 2

    row = raw_db.execute("SELECT correct_index FROM reverse_rounds").fetchone()
    correct = row["correct_index"]
    wrong = (correct + 1) % 4
    guessers = [pid for pid in tokens if pid != speaker]

    def answer(pid, idx):
        return client.post(
            f"/api/reverse/rooms/{code}/answer", json={"token": tokens[pid], "optionIndex": idx}
        )

    assert answer(speaker, correct).status_code == 400
    assert answer(guessers[0], 9).status_code == 400
    assert answer(guessers[0], correct).status_code == 200
    assert answer(guessers[0], wrong).status_code == 400  # already answered
    mid = get_state(client, code, tokens[guessers[1]])["reverse"]
    assert mid["phase"] == "guessing"
    assert mid["answeredCount"] == 1

    assert answer(guessers[1], wrong).status_code == 200  # last guesser — auto reveal
    rv = get_state(client, code, tokens[guessers[1]])["reverse"]
    assert rv["phase"] == "reveal"
    assert rv["correctIndex"] == correct
    assert rv["phrase"] == rv["options"][correct]
    assert rv["originalUrl"] and rv["imitationUrl"]

    scores = {p["id"]: p["totalScore"] for p in get_state(client, code, host_token)["players"]}
    assert scores[guessers[0]] == 1
    assert scores[guessers[1]] == 0
    assert scores[speaker] == 1  # one correct guesser -> one point for the speaker


def test_speaker_earns_a_point_per_correct_guesser(client, raw_db):
    code, tokens, host_token = setup_game(client, players=4)
    speaker, _imitator = play_to_guessing(client, code, tokens)
    correct = raw_db.execute("SELECT correct_index FROM reverse_rounds").fetchone()["correct_index"]
    for pid, token in tokens.items():
        if pid != speaker:
            client.post(f"/api/reverse/rooms/{code}/answer", json={"token": token, "optionIndex": correct})
    scores = {p["id"]: p["totalScore"] for p in get_state(client, code, host_token)["players"]}
    assert scores[speaker] == 3
    assert sorted(scores.values()) == [1, 1, 1, 3]
    # the reveal says who got what and why
    gains = get_state(client, code, host_token)["reverse"]["gains"]
    assert gains[speaker]["points"] == 3 and gains[speaker]["reasons"]
    assert all(g["points"] == 1 for pid, g in gains.items() if pid != speaker)


def test_host_can_force_reveal(client):
    code, tokens, host_token = setup_game(client)
    speaker, imitator = play_to_guessing(client, code, tokens)
    non_host = next(t for t in tokens.values() if t != host_token)
    resp = client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": non_host})
    assert resp.status_code == 400
    resp = client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host_token})
    assert resp.status_code == 200
    assert get_state(client, code, host_token)["reverse"]["phase"] == "reveal"
    resp = client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host_token})
    assert resp.status_code == 400


def finish_round(client, code, tokens, host_token):
    speaker, imitator = play_to_guessing(client, code, tokens)
    client.post(f"/api/reverse/rooms/{code}/reveal", json={"token": host_token})
    return speaker, imitator


def test_full_game_covers_every_pair_and_finishes(client):
    code, tokens, host_token = setup_game(client, players=3)
    pairs = []
    for round_number in range(1, 7):  # 3 players -> 3 * 2 rounds
        _, _, rv = round_roles(client, code, tokens)
        assert rv["roundNumber"] == round_number
        assert rv["totalRounds"] is None  # endless
        speaker, imitator = finish_round(client, code, tokens, host_token)
        assert speaker != imitator
        pairs.append((speaker, imitator))
        resp = client.post(f"/api/reverse/rooms/{code}/next", json={"token": host_token})
        assert resp.status_code == 200
    # every ordered (speaker, imitator) pair exactly once
    assert len(set(pairs)) == 6
    assert set(pairs) == {(a, b) for a in tokens for b in tokens if a != b}
    assert get_state(client, code, host_token)["room"]["status"] == "playing"
    client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token})  # rounds are endless: the host ends the game
    state = get_state(client, code, host_token)
    assert state["room"]["status"] == "finished"
    assert len(state["summary"]) == 6
    assert all(item["phrase"] for item in state["summary"])


def test_phrases_do_not_repeat_within_a_game(client, raw_db):
    code, tokens, host_token = setup_game(client, players=3)
    for _ in range(3):
        finish_round(client, code, tokens, host_token)
        client.post(f"/api/reverse/rooms/{code}/next", json={"token": host_token})
    used = [r["phrase_id"] for r in raw_db.execute("SELECT phrase_id FROM reverse_rounds").fetchall()]
    assert len(used) >= 3
    assert len(set(used)) == len(used)


def test_next_only_from_reveal_and_only_host(client):
    code, tokens, host_token = setup_game(client)
    resp = client.post(f"/api/reverse/rooms/{code}/next", json={"token": host_token})
    assert resp.status_code == 400
    finish_round(client, code, tokens, host_token)
    non_host = next(t for t in tokens.values() if t != host_token)
    assert client.post(f"/api/reverse/rooms/{code}/next", json={"token": non_host}).status_code == 400
    assert client.post(f"/api/reverse/rooms/{code}/next", json={"token": host_token}).status_code == 200


def test_host_can_skip_a_stuck_round(client):
    code, tokens, host_token = setup_game(client)
    non_host = next(t for t in tokens.values() if t != host_token)
    assert client.post(f"/api/reverse/rooms/{code}/skip", json={"token": non_host}).status_code == 400
    assert client.post(f"/api/reverse/rooms/{code}/skip", json={"token": host_token}).status_code == 200
    assert get_state(client, code, host_token)["reverse"]["roundNumber"] == 2


def test_host_ends_the_game_after_skipped_rounds(client):
    code, tokens, host_token = setup_game(client, players=3)
    for _ in range(6):
        client.post(f"/api/reverse/rooms/{code}/skip", json={"token": host_token})
    assert get_state(client, code, host_token)["room"]["status"] == "playing"
    client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token})  # rounds are endless: the host ends the game
    state = get_state(client, code, host_token)
    assert state["room"]["status"] == "finished"
    assert state["summary"] == []


def test_discard_removes_audio_files(client, raw_db):
    code, tokens, host_token = setup_game(client)
    play_to_guessing(client, code, tokens)
    row = raw_db.execute(
        "SELECT original_file, reversed_file, imitation_file, imitation_back_file FROM reverse_rounds"
    ).fetchone()
    files = list(row)
    chunk_rows = raw_db.execute("SELECT file, reversed_file FROM reverse_chunks").fetchall()
    for chunk in chunk_rows:
        files.extend(chunk)
    assert len(chunk_rows) >= 4  # 2+ pieces, recorded by both the speaker and the imitator
    assert len(files) == 4 + 2 * len(chunk_rows)
    assert all(os.path.exists(os.path.join(UPLOAD_DIR, f)) for f in files)
    resp = client.post(f"/api/rooms/{code}/discard", json={"token": host_token})
    assert resp.status_code == 200
    assert not any(os.path.exists(os.path.join(UPLOAD_DIR, f)) for f in files)
    assert client.get(f"/api/reverse/rooms/{code}/state?token={host_token}").status_code == 404


def test_other_game_rooms_are_not_reachable_through_reverse_api(client):
    resp = client.post("/api/rooms", json={"name": "Host", "avatarType": "emoji", "avatarValue": "🙂"})
    data = resp.get_json()
    resp = client.get(f"/api/reverse/rooms/{data['code']}/state?token={data['token']}")
    assert resp.status_code == 404


def test_round_count_is_players_times_players_minus_one():
    assert [total_rounds_for(n) for n in (2, 3, 4, 5, 8)] == [2, 6, 12, 20, 56]


def test_roles_keep_cycling_without_a_limit_and_stay_fair():
    for n in (2, 3, 5):
        order = [f"p{i}" for i in range(n)]
        cycle = total_rounds_for(n)
        rounds = [roles_for_round(order, r) for r in range(1, cycle * 3 + 1)]
        assert all(speaker != imitator for speaker, imitator in rounds)
        assert rounds[:cycle] == rounds[cycle : 2 * cycle] == rounds[2 * cycle :]
        for lap_end in range(n, len(rounds) + 1, n):
            spoke = [speaker for speaker, _ in rounds[:lap_end]]
            assert all(spoke.count(p) == lap_end // n for p in order)


def test_every_pair_meets_once_and_each_lap_is_fair():
    for n in (2, 3, 4, 5, 7):
        order = [f"p{i}" for i in range(n)]
        rounds = [roles_for_round(order, r) for r in range(1, total_rounds_for(n) + 1)]
        assert len(set(rounds)) == len(rounds) == n * (n - 1)
        assert all(speaker != imitator for speaker, imitator in rounds)
        # After every full lap of n rounds everybody has spoken the same number of times,
        # so ending the game early never favours anyone.
        for lap_end in range(n, len(rounds) + 1, n):
            spoke = [speaker for speaker, _ in rounds[:lap_end]]
            assert all(spoke.count(p) == lap_end // n for p in order)
        # ...and the same goes for repeating.
        for lap_end in range(n, len(rounds) + 1, n):
            repeated = [imitator for _, imitator in rounds[:lap_end]]
            assert all(repeated.count(p) == lap_end // n for p in order)
        # Nobody speaks two rounds in a row (when there is anyone else to ask).
        if n > 2:
            assert all(rounds[i][0] != rounds[i + 1][0] for i in range(len(rounds) - 1))


def test_four_player_game_plays_all_twelve_rounds(client, raw_db):
    code, tokens, host_token = setup_game(client, players=4)
    assert get_state(client, code, host_token)["reverse"]["totalRounds"] is None
    for _ in range(12):
        assert client.post(f"/api/reverse/rooms/{code}/skip", json={"token": host_token}).status_code == 200
    # past the 12th round the game keeps going: no limit, pairs start over
    assert get_state(client, code, host_token)["room"]["status"] == "playing"
    for _ in range(12):
        assert client.post(f"/api/reverse/rooms/{code}/skip", json={"token": host_token}).status_code == 200
    assert get_state(client, code, host_token)["room"]["status"] == "playing"
    rows = raw_db.execute("SELECT * FROM reverse_rounds ORDER BY round_number").fetchall()
    assert len(rows) == 25
    pairs = [(r["speaker_id"], r["imitator_id"]) for r in rows]
    assert len(set(pairs)) == 12
    assert pairs[:12] == pairs[12:24]  # the second cycle repeats the first
    # the host can still end the game
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token}).status_code == 200
    assert get_state(client, code, host_token)["room"]["status"] == "finished"


def test_host_can_end_the_game_early(client):
    code, tokens, host_token = setup_game(client, players=4)
    non_host = next(t for t in tokens.values() if t != host_token)
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": non_host}).status_code == 400
    finish_round(client, code, tokens, host_token)
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token}).status_code == 200
    state = get_state(client, code, host_token)
    assert state["room"]["status"] == "finished"
    assert len(state["summary"]) == 1  # only the round that was actually played
    assert client.post(f"/api/reverse/rooms/{code}/end", json={"token": host_token}).status_code == 400


def block_of(raw_db, text):
    return raw_db.execute("SELECT block_id FROM reverse_phrases WHERE text = ?", (text,)).fetchone()["block_id"]


def test_options_all_come_from_one_block_and_include_the_spoken_phrase(client, raw_db):
    for _ in range(5):
        code, tokens, host_token = setup_game(client, players=3)
        speaker, imitator = play_to_guessing(client, code, tokens)
        rv = get_state(client, code, tokens[imitator])["reverse"]
        assert len(set(rv["options"])) == OPTIONS_COUNT
        assert len({block_of(raw_db, text) for text in rv["options"]}) == 1
        spoken = raw_db.execute(
            "SELECT p.text FROM reverse_rounds rr JOIN reverse_phrases p ON p.id = rr.phrase_id"
        ).fetchone()["text"]
        assert spoken in rv["options"]
        client.post(f"/api/rooms/{code}/discard", json={"token": host_token})


def test_every_phrase_of_a_block_can_be_the_spoken_one(client, raw_db):
    """No phrase is 'the real one' with the rest as decoys — the answer is a random member."""
    raw_db.execute("UPDATE reverse_blocks SET status = 'disabled'")
    block_id = raw_db.execute("INSERT INTO reverse_blocks (status) VALUES ('active')").lastrowid
    members = [f"Тестовая фраза номер {n}" for n in ("раз", "два", "три", "четыре", "пять")]
    raw_db.executemany(
        "INSERT INTO reverse_phrases (text, decoys, status, block_id) VALUES (?, '[]', 'active', ?)",
        [(t, block_id) for t in members],
    )
    raw_db.commit()
    try:
        spoken, absent = set(), []
        for _ in range(40):
            code, tokens, host_token = setup_game(client, players=2)
            speaker, _imitator, _rv = round_roles(client, code, tokens)
            rv = get_state(client, code, tokens[speaker])["reverse"]
            spoken.add(rv["phrase"])
            options = raw_db.execute("SELECT options_json FROM reverse_rounds").fetchone()["options_json"]
            absent.append(len(set(members) - set(json.loads(options))))
            client.post(f"/api/rooms/{code}/discard", json={"token": host_token})
        assert spoken == set(members)  # each of the 5 was spoken at least once in 40 games
        assert set(absent) == {1}  # 4 of 5 shown every time; exactly one member left out
    finally:
        raw_db.execute("DELETE FROM reverse_phrases WHERE block_id = ?", (block_id,))
        raw_db.execute("DELETE FROM reverse_blocks WHERE id = ?", (block_id,))
        raw_db.execute("UPDATE reverse_blocks SET status = 'active'")
        raw_db.commit()


def test_a_block_is_not_reused_within_one_game(client, raw_db):
    code, tokens, host_token = setup_game(client, players=4)  # 12 rounds, 20 blocks available
    for _ in range(11):
        client.post(f"/api/reverse/rooms/{code}/skip", json={"token": host_token})
    blocks = [
        block_of(raw_db, r["text"])
        for r in raw_db.execute(
            "SELECT p.text FROM reverse_rounds rr JOIN reverse_phrases p ON p.id = rr.phrase_id"
        ).fetchall()
    ]
    assert len(blocks) == 12
    assert len(set(blocks)) == 12


def test_blocks_with_too_few_phrases_are_never_played(client, raw_db):
    raw_db.execute("UPDATE reverse_blocks SET status = 'disabled'")
    small = raw_db.execute("INSERT INTO reverse_blocks (status) VALUES ('active')").lastrowid
    raw_db.executemany(
        "INSERT INTO reverse_phrases (text, decoys, status, block_id) VALUES (?, '[]', 'active', ?)",
        [(f"Короткий блок {i}", small) for i in range(OPTIONS_COUNT - 1)],
    )
    raw_db.commit()
    try:
        room = create_room(client)
        join(client, room["code"], "G", "🐸")
        resp = client.post(f"/api/reverse/rooms/{room['code']}/start", json={"token": room["token"]})
        assert resp.status_code == 400  # nothing playable, and it says so rather than crashing
        assert get_state(client, room["code"], room["token"])["room"]["status"] == "lobby"
    finally:
        raw_db.execute("DELETE FROM reverse_phrases WHERE block_id = ?", (small,))
        raw_db.execute("DELETE FROM reverse_blocks WHERE id = ?", (small,))
        raw_db.execute("UPDATE reverse_blocks SET status = 'active'")
        raw_db.commit()


def test_old_phrase_with_decoys_rows_become_blocks(tmp_path, monkeypatch):
    """A database from before blocks existed: each phrase + its decoys turns into a five-phrase block."""
    import sqlite3
    import server.db as dbmod

    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE reverse_phrases (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          text TEXT NOT NULL UNIQUE,
          decoys TEXT NOT NULL DEFAULT '[]',
          status TEXT NOT NULL DEFAULT 'active'
        );
        INSERT INTO reverse_phrases (text, decoys) VALUES
          ('Первая фраза', '["Первая фраза два", "Первая фраза три", "Первая фраза четыре", "Первая фраза пять"]'),
          ('Вторая фраза', '["Вторая фраза два", "Вторая фраза три", "Вторая фраза четыре"]');
        """
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(dbmod, "DATABASE_PATH", path)
    dbmod.init_db()
    dbmod.init_db()  # running again must not duplicate anything

    conn = sqlite3.connect(path)
    sizes = sorted(
        r[0] for r in conn.execute("SELECT COUNT(*) FROM reverse_phrases GROUP BY block_id").fetchall()
    )
    assert sizes == [4, 5]
    assert conn.execute("SELECT COUNT(*) FROM reverse_blocks").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM reverse_phrases WHERE block_id IS NULL").fetchone()[0] == 0
    conn.close()


# --- finding the cut ---


def tone(n, amp=8000, period=40):
    return [amp if (i // (period // 2)) % 2 == 0 else -amp for i in range(n)]


def test_find_cut_lands_in_the_middle_of_a_pause():
    rate = 16000
    # 1 s of speech, a 0.3 s pause, 1 s of speech; the text says "about half"
    samples = tone(rate) + [0] * 4800 + tone(rate)
    cut = find_cut(samples, rate, 0.5)
    assert rate <= cut <= rate + 4800
    assert abs(cut - (rate + 2400)) < 400


def test_find_cut_finds_a_pause_that_is_not_exactly_where_the_text_says():
    rate = 16000
    samples = tone(int(0.9 * rate)) + [0] * 3200 + tone(int(1.5 * rate))  # pause at ~0.4 of the take
    total = len(samples)
    cut = find_cut(samples, rate, 0.5)
    assert 0.9 * rate <= cut <= 0.9 * rate + 3200
    assert cut < 0.5 * total


def test_find_cut_without_a_pause_takes_the_quietest_spot_near_the_middle():
    rate = 16000
    quiet = [300] * 800  # a dip, not silence
    samples = tone(rate) + quiet + tone(rate)
    cut = find_cut(samples, rate, 0.5)
    assert rate - 100 <= cut <= rate + 900


def test_find_cut_keeps_both_pieces_long_enough():
    rate = 16000
    samples = [0] * 400 + tone(rate)  # the quietest spot is the very start
    cut = find_cut(samples, rate, 0.5)
    assert 0.3 * rate <= cut <= len(samples) - 0.3 * rate


def test_find_cut_on_a_flat_signal_uses_the_text_proportion():
    rate = 16000
    samples = tone(2 * rate)
    cut = find_cut(samples, rate, 0.4)
    assert abs(cut - 0.4 * len(samples)) < 0.25 * len(samples)
