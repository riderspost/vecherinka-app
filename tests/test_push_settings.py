"""Переключатель уведомлений в «Настройках»: ручка статуса и логика состояний строки."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_friends import client_for, make_user, subscribe

ROOT = Path(__file__).resolve().parent.parent


def test_status_follows_subscribe_and_unsubscribe(raw_db):
    uid = make_user(raw_db, "p1@x.ru")
    c = client_for(uid)
    ep = "https://push.example/phone1"
    assert c.get("/api/push/status", query_string={"endpoint": ep}).get_json() == {"subscribed": False}
    assert subscribe(c, ep).status_code == 200
    assert c.get("/api/push/status", query_string={"endpoint": ep}).get_json() == {"subscribed": True}
    c.post("/api/push/unsubscribe", json={"endpoint": ep})
    assert c.get("/api/push/status", query_string={"endpoint": ep}).get_json() == {"subscribed": False}


def test_status_is_private_to_the_owner_and_guests(raw_db, client):
    a, b = make_user(raw_db, "p2@x.ru"), make_user(raw_db, "p3@x.ru")
    ep = "https://push.example/phone2"
    subscribe(client_for(a), ep)
    assert client_for(b).get("/api/push/status", query_string={"endpoint": ep}).get_json() == {"subscribed": False}
    assert client.get("/api/push/status", query_string={"endpoint": ep}).get_json() == {"subscribed": False}


BASE = dict(signedIn=True, supported=True, ios=False, standalone=False, permission="default", serverEnabled=True, subscribed=False)

CASES = [
    ({"signedIn": False}, "login", "login"),
    ({"supported": False, "ios": True}, "install", "install"),
    ({"supported": False, "ios": True, "standalone": True}, "unsupported", None),
    ({"supported": False}, "unsupported", None),
    ({"permission": "denied"}, "denied", None),
    ({"serverEnabled": False}, "unavailable", None),
    ({}, "off", "enable"),
    ({"permission": "granted"}, "off", "enable"),  # разрешение есть, но человек выключил
    ({"permission": "granted", "subscribed": True}, "on", "disable"),
]


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_push_row_states():
    script = (
        "import {decidePushState as d} from %s;"
        "const cases=%s;"
        "console.log(JSON.stringify(cases.map(c=>{const r=d({...%s,...c});return [r.kind,r.action]})));"
    ) % (
        json.dumps((ROOT / "src/pushState.js").as_uri()),
        json.dumps([c[0] for c in CASES]),
        json.dumps(BASE),
    )
    out = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True, cwd="/tmp"
    ).stdout
    assert json.loads(out) == [[kind, action] for _, kind, action in CASES]


def test_settings_tab_has_push_row():
    src = (ROOT / "src/pages/profileSettings.js").read_text()
    assert "pushRow()" in src and (ROOT / "src/pages/hub/pushRow.js").exists()
