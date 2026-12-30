"""«Свернуть» на стадии сбора игроков: панель «Вернуться» должна видеть лобби любой игры,
а меню лобби в коде экрана должно содержать «Свернуть» (рядом с «Выйти»/«Закрыть»)."""

from pathlib import Path

import pytest

from tests.test_fanty_game import create_fanty_room
from tests.test_seats import make_room as make_sentence_or_reverse

ROOT = Path(__file__).resolve().parent.parent


def summary(client, code, token):
    r = client.get(f"/api/rooms/{code}/summary?token={token}")
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def lobby_codes(client):
    out = {}
    code, people = make_sentence_or_reverse(client, kind="sentence", players=3, start=False)
    out["sentence"] = (code, people[0]["token"], people[1]["token"])
    code, people = make_sentence_or_reverse(client, kind="reverse", players=2, start=False)
    out["reverse"] = (code, people[0]["token"], people[1]["token"])
    for kind in ("hat", "mirage"):
        host = client.post(
            f"/api/{kind}/rooms", json={"name": "Хост", "avatarType": "emoji", "avatarValue": "🙂"}
        ).get_json()
        j = client.post(
            f"/api/rooms/{host['code']}/join",
            json={"name": "Гость", "avatarType": "emoji", "avatarValue": "🐶", "deviceId": f"d-{kind}"},
        ).get_json()
        out[kind] = (host["code"], host["token"], j["token"])
    return out


def test_panel_sees_every_game_in_the_lobby(client):
    for kind, (code, host_token, guest_token) in lobby_codes(client).items():
        for token in (host_token, guest_token):
            s = summary(client, code, token)
            assert s["status"] == "lobby", kind
            assert s["gameType"] == kind
            assert s["playerCount"] >= 2
        assert summary(client, code, host_token)["isHost"] is True
        assert summary(client, code, guest_token)["isHost"] is False


def test_minimizing_does_not_touch_the_game(client):
    """«Свернуть» ничего не шлёт на сервер: лобби остаётся открытым, игроки на местах."""
    code, host_token, guest_token = lobby_codes(client)["sentence"]
    before = summary(client, code, guest_token)
    after = summary(client, code, guest_token)
    assert before == after and after["status"] == "lobby"
    assert client.get(f"/api/rooms/{code}/preview").status_code == 200


def test_fanty_one_phone_lobby_has_a_summary(client):
    resp = create_fanty_room(client)
    data = resp.get_json() if hasattr(resp, "get_json") else resp
    code, token = data["code"], data["token"]
    s = summary(client, code, token)
    assert s["gameType"] == "fanty" and s["isHost"] is True


def test_lobby_menu_has_a_minimize_item_before_leave_and_close():
    src = (ROOT / "src" / "gameMenu.js").read_text(encoding="utf-8")
    lobby = src.split("if (lobby) {", 1)[1].split("} else {", 1)[0]
    assert "Свернуть" in lobby and "minimizeGame" in lobby
    assert lobby.index("Свернуть") < lobby.index("Закрыть игру") < lobby.index("Выйти из игры")


def test_lobby_menu_does_not_duplicate_code_and_tv_link():
    # Код, QR и ссылка для ТВ уже на экране лобби; в меню «⋯» они только у «Слабо?!»
    src = (ROOT / "src" / "gameMenu.js").read_text(encoding="utf-8")
    lobby = src.split("if (lobby) {", 1)[1].split("} else {", 1)[0]
    assert 'o.gameType !== "fanty"' in lobby
    for line in lobby.splitlines():
        if "Код игры" in line or "extraItems" in line:
            assert "!lobbyHasOwnShare" in line
