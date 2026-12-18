"""Кнопка игры в нижнем меню: сводка говорит «ваш ход», а стили и скрипты не оставили старую панель."""

import re
from pathlib import Path

from tests import test_mirage as mir
from tests.test_active_game import summary
from tests.test_seats import answer_everything, make_room

ROOT = Path(__file__).resolve().parent.parent


def turn(client, code, p):
    return summary(client, code, p["token"]).get_json()["yourTurn"]


def test_sentence_turn_until_the_player_has_answered(client):
    code, people = make_room(client, players=4)
    assert all(turn(client, code, p) for p in people)
    answer_everything(client, code, people[:1])
    assert turn(client, code, people[0]) is False
    assert turn(client, code, people[1]) is True


def test_no_turn_in_lobby_and_after_the_end(client):
    code, people = make_room(client, players=3, start=False)
    assert turn(client, code, people[0]) is False
    code, people = make_room(client, players=5)
    client.post(f"/api/rooms/{code}/end", json={"token": people[0]["token"]})
    assert turn(client, code, people[1]) is False


def test_mirage_turn_belongs_to_the_storyteller_first(client):
    code, tokens = mir.started(client, players=4)
    teller, others, _ = mir.roles(client, code, tokens)
    flags = {t: summary(client, code, t).get_json()["yourTurn"] for t in tokens}
    assert flags[teller] is True
    assert not any(flags[t] for t in others)


def test_reverse_turn_goes_to_speaker_and_imitator(client):
    code, people = make_room(client, kind="reverse", players=3)
    flags = [summary(client, code, p["token"]).get_json()["yourTurn"] for p in people]
    assert any(flags) and not all(flags)  # ведущая пара записывает, остальные ждут


def test_the_old_mini_panel_is_gone_and_motion_can_be_turned_off():
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    assert ".active-panel" not in css
    assert "hub-game-orb" in css
    reduced = css[css.index("prefers-reduced-motion: reduce", css.index(".hub-game-orb")) :]
    assert "animation: none !important" in reduced[:250]
    for name in ("mountActivePanel",):
        for f in (ROOT / "src").rglob("*.js"):
            assert name not in f.read_text(encoding="utf-8"), f


def test_shell_mounts_the_game_tab_with_all_four_states():
    shell = (ROOT / "src/pages/hub/shell.js").read_text(encoding="utf-8")
    assert re.search(r"mountGameTab\(nav\)", shell)
    game = (ROOT / "src/activeGame.js").read_text(encoding="utf-8")
    for label in ("Лобби", "Идёт игра", "Ваш ход", "Итоги"):
        assert label in game
