"""Экран-табло (ТВ) в Шляпе, Реверсе и Миражах: подключается без имени и ничего лишнего не видит."""
from tests import test_hat, test_mirage


def _display(client, code):
    r = client.post(f"/api/rooms/{code}/join", json={"name": "Экран", "isDisplay": True})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"]


def test_hat_display_sees_no_word(client):
    code, tokens = test_hat.start_to_teams(client)
    tv = _display(client, code)
    st = client.get(f"/api/hat/rooms/{code}/state?token={tv}").get_json()
    assert st["me"]["isDisplay"] and "together" in st["room"]
    assert st["hat"]["phase"] in ("teams", "round_intro")
    # дойти до хода и убедиться, что слова нет
    host = tokens[0]
    for _ in range(3):
        cur = test_hat.state(client, code, host)["hat"]["phase"]
        if cur in ("turn_ready", "turn_running"):
            break
        test_hat.post(client, f"/rooms/{code}/advance", token=host)
    test_hat.post(client, f"/rooms/{code}/start-turn", token=host)
    st = client.get(f"/api/hat/rooms/{code}/state?token={tv}").get_json()
    assert "currentWord" not in st["hat"]


def test_mirage_display_state(client):
    code, tokens = test_mirage.started(client, one_room=True)
    tv = _display(client, code)
    st = client.get(f"/api/mirage/rooms/{code}/state?token={tv}").get_json()
    assert st["me"]["isDisplay"] and st["mirage"]["oneRoom"] is True


def test_mirage_table_slots_skip_the_display(client):
    """Слоты стола (фаза «выбирают карты») — только игроки, без экрана."""
    code, tokens = test_mirage.started(client, players=4, one_room=True)
    tv = _display(client, code)
    teller, others, by_id = test_mirage.roles(client, code, tokens)
    test_mirage.tell(client, code, teller)
    ids = {test_mirage.state(client, code, t)["me"]["id"] for t in tokens}
    for token in (tv, teller, others[0]):
        st = client.get(f"/api/mirage/rooms/{code}/state?token={token}").get_json()
        assert st["mirage"]["phase"] == "pick"
        slot_ids = {s["playerId"] for s in st["mirage"]["slots"]}
        assert slot_ids == ids
        assert len(st["mirage"]["slots"]) == 4
        assert all(pid in ids for pid in (x["playerId"] for x in st["mirage"]["placed"]))


def test_mirage_display_gets_no_votes_while_voting(client):
    """ТВ во время голосования не получает, кто за какую карту голосует."""
    code, tokens = test_mirage.started(client, players=4, one_room=True)
    tv = _display(client, code)
    teller, others, _ = test_mirage.roles(client, code, tokens)
    target = test_mirage.tell(client, code, teller)
    test_mirage.place_all(client, code, others)
    table = test_mirage.table_cards(client, code, others[0])
    assert test_mirage.vote_for(client, code, others[0], target).status_code == 200
    st = client.get(f"/api/mirage/rooms/{code}/state?token={tv}").get_json()
    assert st["mirage"]["phase"] == "vote"
    assert all("voterIds" not in c for c in st["mirage"]["table"])
    assert any(v["done"] for v in st["mirage"]["voters"])
