import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="node не установлен")
def test_how_we_play_logic():
    r = subprocess.run(["node", "--test", "tests/js/how_we_play.test.mjs"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_wizards_use_shared_step_and_no_old_picker():
    for f in ["src/pages/home.js", "src/pages/reverse/home.js", "src/pages/mirage/home.js"]:
        s = (ROOT / f).read_text()
        assert "showHowWePlayStep" in s and "chosenVisibility" in s, f
        assert "visibilityPicker" not in s, f
    assert 'title: "Фразы"' in (ROOT / "src/pages/reverse/home.js").read_text()
    assert "Режим можно поменять" not in (ROOT / "src/pages/mirage/home.js").read_text()


def test_lobby_shows_access_plaque():
    s = (ROOT / "src/lobby.js").read_text()
    assert "закрытая игра" in s and "открытая для друзей" in s and "открытая для всех" in s
