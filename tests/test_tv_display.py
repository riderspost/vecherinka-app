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
