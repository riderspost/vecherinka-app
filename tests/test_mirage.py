import io
import json

from server import mirage_game as mg

EMOJIS = ["🐶", "🐱", "🦊", "🐸", "🐼", "🐵"]


def post(client, path, **body):
    return client.post(f"/api/mirage{path}", json=body)


def make_room(client, players=4, one_room=False):
    host = client.post(
        "/api/mirage/rooms",
        json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🙂", "oneRoom": one_room},
    ).get_json()
    code = host["code"]
    tokens = [host["token"]]
    for i in range(players - 1):
        r = client.post(
            f"/api/rooms/{code}/join",
            json={"name": f"Игрок {i + 2}", "avatarType": "emoji", "avatarValue": EMOJIS[i], "deviceId": f"dev-{code}-{i}"},
        )
        assert r.status_code == 200, r.get_json()
        tokens.append(r.get_json()["token"])
    return code, tokens


def state(client, code, token):
    resp = client.get(f"/api/mirage/rooms/{code}/state?token={token}")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def started(client, players=4, one_room=False):
    code, tokens = make_room(client, players, one_room)
    assert post(client, f"/rooms/{code}/start", token=tokens[0]).status_code == 200
    return code, tokens


def roles(client, code, tokens):
    """(storyteller token, [other tokens], {player id: token})"""
    by_id = {state(client, code, t)["me"]["id"]: t for t in tokens}
    st = state(client, code, tokens[0])["mirage"]
    teller = by_id[st["storytellerId"]]
    return teller, [t for t in tokens if t != teller], by_id


def tell(client, code, teller, text="сон"):
    card = state(client, code, teller)["mirage"]["hand"][0]["id"]
    resp = post(client, f"/rooms/{code}/clue", token=teller, cardId=card, text=text)
    assert resp.status_code == 200, resp.get_json()
    return card


def place_all(client, code, others):
    for t in others:
        card = state(client, code, t)["mirage"]["hand"][0]["id"]
        assert post(client, f"/rooms/{code}/place", token=t, cardId=card).status_code == 200


def vote_for(client, code, token, card):
    return post(client, f"/rooms/{code}/vote", token=token, cardId=card)


def table_cards(client, code, token):
    return state(client, code, token)["mirage"]["table"]


def play_round(client, code, tokens, correct):
    """Plays one round; `correct` is how many of the guessers vote for the real card."""
    teller, others, _ = roles(client, code, tokens)
    target = tell(client, code, teller)
    place_all(client, code, others)
    for i, t in enumerate(others):
        table = table_cards(client, code, t)
        if i < correct:
            pick = target
        else:
            pick = next(c["cardId"] for c in table if c["cardId"] != target and not c["mine"])
        assert vote_for(client, code, t, pick).status_code == 200
    return teller, others, target


def scores(client, code, token):
    return {p["id"]: p["totalScore"] for p in state(client, code, token)["players"]}


def test_needs_three_players(client):
    code, tokens = make_room(client, players=2)
    assert state(client, code, tokens[0])["canStart"] is False
    assert post(client, f"/rooms/{code}/start", token=tokens[0]).status_code == 400


def test_only_the_host_starts(client):
    code, tokens = make_room(client)
    assert post(client, f"/rooms/{code}/start", token=tokens[1]).status_code == 403


def test_no_upper_limit_but_the_deck_must_be_big_enough(client):
    code, tokens = make_room(client, players=7)  # 7 players need 42 cards, the test deck has 36
    assert state(client, code, tokens[0])["canStart"] is True
    resp = post(client, f"/rooms/{code}/start", token=tokens[0])
    assert resp.status_code == 400 and "мало карт" in resp.get_json()["error"]


def test_seven_players_can_play_with_a_big_enough_deck(client, raw_db):
    for i in range(12):
        raw_db.execute("INSERT INTO mirage_cards (file, status, source) VALUES (?, 'active', 'test')", (f"test/extra_{i}.svg",))
    raw_db.commit()
    try:
        code, tokens = started(client, players=7)
        assert all(len(state(client, code, t)["mirage"]["hand"]) == 5 for t in tokens)
        st = state(client, code, tokens[0])["mirage"]
        assert st["phase"] == "clue"
    finally:
        raw_db.execute("DELETE FROM mirage_cards WHERE file LIKE 'test/extra_%'")
        raw_db.commit()


def test_everybody_gets_five_cards_and_sees_only_their_own(client):
    code, tokens = started(client)
    seen = []
    for t in tokens:
        st = state(client, code, t)["mirage"]
        assert len(st["hand"]) == 5
        seen += [c["id"] for c in st["hand"]]
    assert len(set(seen)) == 20  # no card in two hands
    assert state(client, code, tokens[0])["mirage"]["phase"] == "clue"


def test_only_the_storyteller_gives_the_clue(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    card = state(client, code, others[0])["mirage"]["hand"][0]["id"]
    assert post(client, f"/rooms/{code}/clue", token=others[0], cardId=card, text="x").status_code == 403
    # not a card of the storyteller's hand
    assert post(client, f"/rooms/{code}/clue", token=teller, cardId=card, text="x").status_code == 400
    # an empty clue is refused unless everybody sits together
    own = state(client, code, teller)["mirage"]["hand"][0]["id"]
    assert post(client, f"/rooms/{code}/clue", token=teller, cardId=own, text="  ").status_code == 400


def test_other_hands_and_owners_stay_hidden_until_the_result(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    tell(client, code, teller)
    place_all(client, code, others)
    st = state(client, code, others[0])["mirage"]
    assert st["phase"] == "vote"
    assert len(st["table"]) == 4
    assert sorted(c["pos"] for c in st["table"]) == [1, 2, 3, 4]
    assert all("ownerId" not in c for c in st["table"])
    assert sum(1 for c in st["table"] if c["mine"]) == 1


def test_cannot_place_in_the_wrong_phase_or_as_the_storyteller(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    card = state(client, code, others[0])["mirage"]["hand"][0]["id"]
    assert post(client, f"/rooms/{code}/place", token=others[0], cardId=card).status_code == 400  # not yet
    tell(client, code, teller)
    assert post(client, f"/rooms/{code}/place", token=others[0], cardId=card).status_code == 200
    card2 = state(client, code, others[0])["mirage"]["hand"][0]["id"]
    assert post(client, f"/rooms/{code}/place", token=teller, cardId=card2).status_code == 400


def test_placed_card_can_be_swapped_until_voting_starts(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    tell(client, code, teller)
    me = state(client, code, others[0])["mirage"]
    first, second = me["hand"][0]["id"], me["hand"][1]["id"]
    assert post(client, f"/rooms/{code}/place", token=others[0], cardId=first).status_code == 200
    mid = state(client, code, others[0])["mirage"]
    assert mid["myCard"]["id"] == first and len(mid["hand"]) == 4
    assert post(client, f"/rooms/{code}/place", token=others[0], cardId=second).status_code == 200
    after = state(client, code, others[0])["mirage"]
    assert after["myCard"]["id"] == second
    assert first in [c["id"] for c in after["hand"]] and second not in [c["id"] for c in after["hand"]]
    assert sum(1 for x in after["slots"] if x["done"]) == 2  # the storyteller and me, still one card each
    # once everybody has put a card down it is too late to change
    place_all(client, code, others[1:])
    assert state(client, code, others[0])["mirage"]["phase"] == "vote"
    assert post(client, f"/rooms/{code}/place", token=others[0], cardId=first).status_code == 400


def test_voting_rules(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    target = tell(client, code, teller)
    place_all(client, code, others)
    table = table_cards(client, code, others[0])
    mine = next(c["cardId"] for c in table if c["mine"])
    assert vote_for(client, code, others[0], mine).status_code == 400  # own card
    assert vote_for(client, code, teller, target).status_code == 400  # the storyteller does not vote
    assert vote_for(client, code, others[0], 999999).status_code == 400  # not on the table
    assert vote_for(client, code, others[0], target).status_code == 200
    other = next(c["cardId"] for c in table if c["cardId"] not in (mine, target))
    assert vote_for(client, code, others[0], other).status_code == 200  # changed my mind
    def votes_seen(token):
        cards = table_cards(client, code, token)
        if any("voterIds" not in c for c in cards):
            assert all("voterIds" not in c for c in cards)
            return None
        return {c["cardId"]: c["voterIds"] for c in cards}

    me = state(client, code, others[0])["me"]["id"]
    # the storyteller sees the votes at once, a player who has not voted sees nothing
    assert votes_seen(teller) == {c["cardId"]: ([me] if c["cardId"] == other else []) for c in table}
    assert votes_seen(others[1]) is None
    assert votes_seen(others[0])[other] == [me]  # the voter sees them too
    assert vote_for(client, code, others[0], target).status_code == 200  # and back again: the list follows
    assert votes_seen(others[0])[target] == [me] and votes_seen(others[0])[other] == []
    assert votes_seen(teller)[target] == [me]
    assert votes_seen(others[1]) is None
    # once the second player has voted, they see everything too
    assert vote_for(client, code, others[1], target).status_code == 200
    assert len(votes_seen(others[1])[target]) == 2


def test_some_but_not_all_guessed(client):
    code, tokens = started(client)
    before = scores(client, code, tokens[0])
    teller, others, target = play_round(client, code, tokens, correct=1)
    st = state(client, code, tokens[0])["mirage"]
    assert st["phase"] == "result" and st["result"]["kind"] == "partial"
    after = scores(client, code, tokens[0])
    ids = {state(client, code, t)["me"]["id"]: t for t in tokens}
    teller_id = next(i for i, t in ids.items() if t == teller)
    gains = {i: after[i] - before[i] for i in after}
    assert gains[teller_id] == 3
    # one correct guesser: +1; the two wrong votes went to two different players' cards
    guesser_gains = sorted(gains[i] for i in gains if i != teller_id)
    assert guesser_gains == [0, 1, 2] or guesser_gains == [1, 1, 1] or sum(guesser_gains) == 3
    assert st["result"]["targetCardId"] == target
    assert all(c["ownerId"] for c in st["result"]["cards"])


def test_everybody_guessed_gives_the_storyteller_nothing(client):
    code, tokens = started(client)
    before = scores(client, code, tokens[0])
    teller, others, _ = play_round(client, code, tokens, correct=3)
    st = state(client, code, tokens[0])["mirage"]
    assert st["result"]["kind"] == "all"
    after = scores(client, code, tokens[0])
    teller_id = state(client, code, teller)["me"]["id"]
    assert after[teller_id] == before[teller_id]
    for t in others:
        pid = state(client, code, t)["me"]["id"]
        assert after[pid] - before[pid] == 1


def test_nobody_guessed(client):
    code, tokens = started(client)
    before = scores(client, code, tokens[0])
    teller, others, _ = play_round(client, code, tokens, correct=0)
    st = state(client, code, tokens[0])["mirage"]
    assert st["result"]["kind"] == "none"
    after = scores(client, code, tokens[0])
    teller_id = state(client, code, teller)["me"]["id"]
    assert after[teller_id] == before[teller_id]
    # no points for taking part: only 1 for each vote on your own card
    wrong_votes = sum(len(c["voterIds"]) for c in st["result"]["cards"])
    assert wrong_votes >= 1
    assert sum(after.values()) - sum(before.values()) == wrong_votes


def test_only_the_host_shows_the_points(client):
    code, tokens = started(client)
    teller, others, _ = play_round(client, code, tokens, correct=1)
    rn = state(client, code, teller)["mirage"]["roundNumber"]
    assert state(client, code, tokens[1])["mirage"]["result"].get("step", 1) == 1
    assert post(client, f"/rooms/{code}/show-points", token=tokens[1], roundNumber=rn).status_code == 403
    assert post(client, f"/rooms/{code}/show-points", token=tokens[0], roundNumber=rn).status_code == 200
    for t in tokens:
        assert state(client, code, t)["mirage"]["result"]["step"] == 2


def test_next_round_refills_hands_and_passes_the_turn(client):
    code, tokens = started(client)
    teller, others, _ = play_round(client, code, tokens, correct=1)
    first = state(client, code, teller)["mirage"]
    # only the host moves the game on
    assert post(client, f"/rooms/{code}/advance", token=tokens[1], roundNumber=first["roundNumber"]).status_code == 403
    assert post(client, f"/rooms/{code}/advance", token=tokens[0], roundNumber=first["roundNumber"]).status_code == 200
    # pressing it again for the same round changes nothing
    assert post(client, f"/rooms/{code}/advance", token=tokens[0], roundNumber=first["roundNumber"]).status_code == 400
    for t in tokens:
        st = state(client, code, t)["mirage"]
        assert st["phase"] == "clue" and st["roundNumber"] == first["roundNumber"] + 1
        assert len(st["hand"]) == 5
    assert state(client, code, tokens[0])["mirage"]["storytellerId"] != first["storytellerId"]


def test_the_deck_is_reshuffled_and_no_card_is_ever_lost(client, raw_db):
    code, tokens = started(client, players=6)
    total = raw_db.execute("SELECT COUNT(*) AS c FROM mirage_deck").fetchone()["c"]
    for _ in range(12):  # more rounds than the deck lasts
        play_round(client, code, tokens, correct=1)
        st = state(client, code, tokens[0])["mirage"]
        if st["gameOver"]:
            break
        assert post(client, f"/rooms/{code}/advance", token=tokens[0], roundNumber=st["roundNumber"]).status_code == 200
        for t in tokens:
            assert len(state(client, code, t)["mirage"]["hand"]) == 5
    assert raw_db.execute("SELECT COUNT(*) AS c FROM mirage_deck").fetchone()["c"] == total
    # the discard pile has been used at least once or the deck still has cards
    assert raw_db.execute("SELECT COUNT(DISTINCT card_id) AS c FROM mirage_deck").fetchone()["c"] == total


def test_game_ends_at_thirty_points_and_is_finished(client, raw_db):
    code, tokens = started(client)
    room_id = raw_db.execute("SELECT id FROM rooms WHERE code = ?", (code,)).fetchone()["id"]
    teller, others, _ = roles(client, code, tokens)
    leader = state(client, code, others[0])["me"]["id"]
    raw_db.execute("UPDATE players SET total_score = 29 WHERE id = ?", (leader,))
    raw_db.commit()
    target = tell(client, code, teller)
    place_all(client, code, others)
    for t in others:
        assert vote_for(client, code, t, target).status_code == 200  # all guessed: +1 each
    st = state(client, code, tokens[0])["mirage"]
    assert st["gameOver"] is True and st["phase"] == "result"
    assert post(client, f"/rooms/{code}/advance", token=tokens[0], roundNumber=st["roundNumber"]).status_code == 200
    final = state(client, code, tokens[0])
    assert final["mirage"]["phase"] == "finished" and final["room"]["status"] == "finished"
    assert max(p["totalScore"] for p in final["players"]) >= 30
    assert room_id


def test_host_can_skip_a_lagging_player(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    first = state(client, code, tokens[0])["mirage"]["storytellerId"]
    assert post(client, f"/rooms/{code}/skip", token=tokens[1]).status_code == 403
    # a storyteller who has wandered off: the turn passes on
    assert post(client, f"/rooms/{code}/skip", token=tokens[0]).status_code == 200
    assert state(client, code, tokens[0])["mirage"]["storytellerId"] != first
    teller, others, _ = roles(client, code, tokens)
    tell(client, code, teller)
    place_all(client, code, others[:1])
    assert state(client, code, tokens[0])["mirage"]["phase"] == "pick"
    assert post(client, f"/rooms/{code}/skip", token=tokens[0]).status_code == 200  # the rest are put in for them
    assert state(client, code, tokens[0])["mirage"]["phase"] == "vote"
    assert post(client, f"/rooms/{code}/skip", token=tokens[0]).status_code == 200  # nobody voted: nobody guessed
    st = state(client, code, tokens[0])["mirage"]
    assert st["phase"] == "result" and st["result"]["kind"] == "none"


def test_one_room_mode_needs_no_text(client):
    code, tokens = started(client, one_room=True)
    teller, others, _ = roles(client, code, tokens)
    card = state(client, code, teller)["mirage"]["hand"][0]["id"]
    assert state(client, code, teller)["mirage"]["oneRoom"] is True
    assert post(client, f"/rooms/{code}/clue", token=teller, cardId=card).status_code == 200
    assert state(client, code, others[0])["mirage"]["clue"] == {"text": None, "audioUrl": None}


def test_the_host_sets_one_room_before_the_start_only(client):
    code, tokens = make_room(client)
    assert post(client, f"/rooms/{code}/settings", token=tokens[1], oneRoom=True).status_code == 403
    assert post(client, f"/rooms/{code}/settings", token=tokens[0], oneRoom=True).status_code == 200
    post(client, f"/rooms/{code}/start", token=tokens[0])
    assert state(client, code, tokens[0])["mirage"]["oneRoom"] is True
    assert post(client, f"/rooms/{code}/settings", token=tokens[0], oneRoom=False).status_code == 400


def test_voice_clue(client):
    code, tokens = started(client)
    teller, others, _ = roles(client, code, tokens)
    r = client.post(
        f"/api/mirage/rooms/{code}/upload-clue",
        data={"token": others[0], "file": (io.BytesIO(b"RIFFxxxx"), "clue.wav")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400  # not the storyteller's turn
    r = client.post(
        f"/api/mirage/rooms/{code}/upload-clue",
        data={"token": teller, "file": (io.BytesIO(b"RIFFxxxx"), "clue.wav")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    card = state(client, code, teller)["mirage"]["hand"][0]["id"]
    # a clue with only a recording is fine
    assert post(client, f"/rooms/{code}/clue", token=teller, cardId=card, text="").status_code == 200
    clue = state(client, code, others[0])["mirage"]["clue"]
    assert clue["audioUrl"].startswith("/uploads/") and clue["text"] is None


def test_the_clip_is_removed_with_the_room(client, raw_db):
    import os

    from server.rooms_common import UPLOAD_DIR, delete_room_and_files

    code, tokens = started(client)
    teller, _others, _ = roles(client, code, tokens)
    r = client.post(
        f"/api/mirage/rooms/{code}/upload-clue",
        data={"token": teller, "file": (io.BytesIO(b"RIFFxxxx"), "clue.wav")},
        content_type="multipart/form-data",
    )
    name = r.get_json()["url"].rsplit("/", 1)[-1]
    assert os.path.exists(os.path.join(UPLOAD_DIR, name))
    raw_db.row_factory = __import__("sqlite3").Row
    room = raw_db.execute("SELECT * FROM rooms WHERE code = ?", (code,)).fetchone()
    delete_room_and_files(raw_db, room)
    assert not os.path.exists(os.path.join(UPLOAD_DIR, name))


def test_cards_are_served_and_unrelated_files_are_not(client):
    code, tokens = started(client)
    url = state(client, code, tokens[0])["mirage"]["hand"][0]["url"]
    assert client.get(url).status_code == 200
    assert b"SECRET" not in client.get("/cards/../.env").data


def test_nobody_can_be_removed_after_the_start(client):
    code, tokens = started(client)
    pid = state(client, code, tokens[1])["me"]["id"]
    resp = client.post(f"/api/rooms/{code}/kick", json={"token": tokens[0], "playerId": pid})
    assert resp.status_code in (400, 404)


# ---- the deck in the admin panel ----


def _admin(client):
    import os

    resp = client.post(
        "/admin/api/login", json={"username": os.environ["ADMIN_USERNAME"], "password": os.environ["ADMIN_PASSWORD"]}
    )
    assert resp.status_code == 200


def _png():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (50, 70), (200, 30, 90)).save(buf, "PNG")
    buf.seek(0)
    return buf


def test_deck_admin_needs_a_login(client):
    assert client.get("/admin/api/mirage/cards").status_code == 401
    assert client.post("/admin/api/mirage/cards/1/status", json={"status": "active"}).status_code == 401


def test_uploaded_card_waits_for_approval_then_is_dealt(client, raw_db):
    _admin(client)
    r = client.post(
        "/admin/api/mirage/cards",
        data={"files": (_png(), "weird.png"), "source": "ai"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200 and r.get_json()["added"] == 1
    new = next(c for c in client.get("/admin/api/mirage/cards").get_json() if c["url"].startswith("/uploads/"))
    assert new["status"] == "review" and new["source"] == "ai"
    assert client.get(new["url"]).status_code == 200

    # a card on review is never dealt
    code, tokens = started(client)
    ids = [c["id"] for t in tokens for c in state(client, code, t)["mirage"]["hand"]]
    assert new["id"] not in ids
    row = raw_db.execute("SELECT 1 FROM mirage_deck WHERE card_id = ?", (new["id"],)).fetchone()
    assert row is None

    assert client.post(f"/admin/api/mirage/cards/{new['id']}/status", json={"status": "bogus"}).status_code == 400
    assert client.post(f"/admin/api/mirage/cards/{new['id']}/status", json={"status": "active"}).status_code == 200
    code2, _tokens2 = started(client)
    in_deck = raw_db.execute(
        "SELECT 1 FROM mirage_deck d JOIN rooms r ON r.id = d.room_id WHERE r.code = ? AND d.card_id = ?",
        (code2, new["id"]),
    ).fetchone()
    assert in_deck is not None
    # put the test deck back as it was
    client.post(f"/admin/api/mirage/cards/{new['id']}/status", json={"status": "rejected"})


def test_a_game_needs_enough_cards(client, raw_db):
    raw_db.execute("UPDATE mirage_cards SET status = 'review'")
    raw_db.commit()
    try:
        code, tokens = make_room(client)
        resp = post(client, f"/rooms/{code}/start", token=tokens[0])
        assert resp.status_code == 400
    finally:
        raw_db.execute("UPDATE mirage_cards SET status = 'active' WHERE source = 'test'")
        raw_db.commit()


def _own_card(client, code, token):
    return next(c["cardId"] for c in table_cards(client, code, token) if c["mine"])


def test_nobody_guessed_mutual_votes_give_one_point_each(client):
    """Two players voted for each other's cards and both missed: +1 each, not +2."""
    code, tokens = started(client, players=3)
    before = scores(client, code, tokens[0])
    teller, others, _ = roles(client, code, tokens)
    tell(client, code, teller)
    place_all(client, code, others)
    a, b = others
    a_id, b_id = (state(client, code, t)["me"]["id"] for t in others)
    assert vote_for(client, code, a, _own_card(client, code, b)).status_code == 200
    assert vote_for(client, code, b, _own_card(client, code, a)).status_code == 200
    assert state(client, code, tokens[0])["mirage"]["result"]["kind"] == "none"
    after = scores(client, code, tokens[0])
    assert after[a_id] - before[a_id] == 1
    assert after[b_id] - before[b_id] == 1


def test_nobody_guessed_player_without_votes_gets_nothing(client):
    code, tokens = started(client, players=4)
    before = scores(client, code, tokens[0])
    teller, others, _ = roles(client, code, tokens)
    tell(client, code, teller)
    place_all(client, code, others)
    a, b, c = others
    ids = {t: state(client, code, t)["me"]["id"] for t in others}
    assert vote_for(client, code, a, _own_card(client, code, b)).status_code == 200
    assert vote_for(client, code, b, _own_card(client, code, a)).status_code == 200
    assert vote_for(client, code, c, _own_card(client, code, a)).status_code == 200
    after = scores(client, code, tokens[0])
    gains = {t: after[i] - before[i] for t, i in ids.items()}
    assert gains == {a: 2, b: 1, c: 0}
