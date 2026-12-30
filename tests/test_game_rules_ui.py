"""Правила видят все: пункт «Правила» в меню игры и «Как играть» в лобби гостя
подключены ко всем играм на своих телефонах, тексты лежат в одном месте."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
GAMES = {
    "sentence": "pages/room.js",
    "reverse": "pages/reverse/room.js",
    "mirage": "pages/mirage/room.js",
    "hat": "pages/hat/room.js",
}


def test_rules_shared_module_has_every_game():
    text = (SRC / "gameRules.js").read_text(encoding="utf-8")
    for g in GAMES:
        assert f"  {g}: [" in text


def test_wizards_use_shared_slides():
    homes = {
        "sentence": "pages/home.js",
        "reverse": "pages/reverse/home.js",
        "mirage": "pages/mirage/home.js",
        "hat": "pages/hat/home.js",
    }
    for g, f in homes.items():
        text = (SRC / f).read_text(encoding="utf-8")
        assert f"RULES_SLIDES.{g}" in text
        assert "const SLIDES = [" not in text


def test_menu_and_lobby_show_rules_for_every_game():
    menu = (SRC / "gameMenu.js").read_text(encoding="utf-8")
    assert menu.count("📖 Правила") == 2  # лобби и игра идут
    assert "Как играть" in (SRC / "lobby.js").read_text(encoding="utf-8")
    for g, f in GAMES.items():
        assert f'gameType: "{g}"' in (SRC / f).read_text(encoding="utf-8")


def test_lobbies_have_no_old_rules_text():
    """В лобби нет старого текстового блока правил: есть пункт «Правила» и кнопка «Как играть»."""
    for rel in ("pages/reverse/room.js", "pages/mirage/room.js", "pages/hat/room.js"):
        text = (SRC / rel).read_text(encoding="utf-8")
        assert "notes:" not in text and "notes," not in text, rel


def test_limit_ticks_are_placed_by_value():
    """Подписи шкалы лимита стоят по значению, а не «поровну» (иначе не совпадают с ползунком)."""
    text = (SRC / "howWePlay.js").read_text(encoding="utf-8")
    assert "--hw-thumb" in text and "justify-content: space-between" not in (SRC / "online.css").read_text(encoding="utf-8").split(".hw-limit-ticks")[1].split("}")[0]
