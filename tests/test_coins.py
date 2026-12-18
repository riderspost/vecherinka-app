import os
from datetime import datetime, timedelta

from server import coins

ADMIN_USERNAME = os.environ["ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]


def register_and_verify(client, raw_db, email="coiner@example.com"):
    client.post("/api/auth/register", json={"email": email, "password": "supersecret1", "acceptTerms": True})
    row = raw_db.execute("SELECT verification_code FROM users WHERE email = ?", (email,)).fetchone()
    client.post("/api/auth/verify-email", json={"email": email, "code": row["verification_code"]})


def admin_login(client):
    client.post("/admin/api/logout")
    client.post("/admin/api/login", json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})


def submit(client, kind, text):
    if kind == "dare":
        body = {"type": "dare", "text": text, "categories": ["basic"], "locations": ["apartment"], "kind": "solo"}
    else:
        body = {"type": "truth", "text": text, "categories": ["basic"]}
    return client.post("/api/fanty/submit", json=body)


def my_items(client):
    return {i["type"]: i for i in client.get("/api/fanty/my-submissions").get_json()["items"]}


def test_register_requires_terms(client):
    resp = client.post("/api/auth/register", json={"email": "a@example.com", "password": "supersecret1"})
    assert resp.status_code == 400


def test_balance_requires_login(client):
    assert client.get("/api/coins/balance").status_code == 401
    assert client.get("/api/coins/history").status_code == 401


def test_approval_awards_coins_once(client, raw_db):
    register_and_verify(client, raw_db)
    submit(client, "dare", "Монетный тестовый фант номер один")
    submit(client, "truth", "Монетный тестовый вопрос номер один")
    items = my_items(client)
    assert items["dare"]["reward"] == 2 and items["truth"]["reward"] == 1
    assert client.get("/api/coins/balance").get_json()["balance"] == 0

    dare_id, truth_id = items["dare"]["id"], items["truth"]["id"]
    admin_login(client)
    assert client.post(f"/admin/api/fanty/dares/{dare_id}/activate").get_json()["coinsAwarded"] == 1
    # повторное «Одобрить» не начисляет второй раз
    assert client.post(f"/admin/api/fanty/dares/{dare_id}/activate").get_json()["coinsAwarded"] == 0
    resp = client.post("/admin/api/fanty/truths/bulk-activate", json={"ids": [truth_id]})
    assert resp.get_json()["coinsAwarded"] == 1

    client.post("/admin/api/logout")
    client.post("/api/auth/login", json={"email": "coiner@example.com", "password": "supersecret1"})
    bal = client.get("/api/coins/balance").get_json()
    assert bal["balance"] == 3 and bal["unseenCoins"] == 3
    hist = client.get("/api/coins/history").get_json()
    assert hist["balance"] == 3 and {i["delta"] for i in hist["items"]} == {2, 1}
    items = my_items(client)
    assert items["dare"]["coins"] == 2 and items["truth"]["coins"] == 1

    client.post("/api/coins/seen")
    assert client.get("/api/coins/balance").get_json()["unseenCoins"] == 0


def test_no_award_without_author_or_for_tester(client, raw_db):
    register_and_verify(client, raw_db, "tester2@example.com")
    submit(client, "truth", "Вопрос от тестового аккаунта монет")
    truth_id = my_items(client)["truth"]["id"]
    raw_db.execute("UPDATE users SET is_tester = 1 WHERE email = 'tester2@example.com'")
    raw_db.commit()
    # фант без автора (как от ИИ или админа)
    cur = raw_db.execute("INSERT INTO fanty_truths (text, status) VALUES ('Вопрос без автора монет', 'pending')")
    orphan = cur.lastrowid
    raw_db.commit()
    admin_login(client)
    resp = client.post("/admin/api/fanty/truths/bulk-activate", json={"ids": [truth_id, orphan]})
    assert resp.get_json()["coinsAwarded"] == 0
    assert raw_db.execute("SELECT COUNT(*) FROM coin_ledger").fetchone()[0] == 0


def test_reward_in_admin_list_and_settings(client, raw_db):
    register_and_verify(client, raw_db, "listed@example.com")
    submit(client, "dare", "Фант для списка проверки монет")
    admin_login(client)
    dares = client.get("/admin/api/fanty/dares").get_json()
    mine = next(d for d in dares if d["text"] == "Фант для списка проверки монет")
    assert mine["reward"] == 2
    seed = next(d for d in dares if d["createdBy"] == "admin")
    assert seed["reward"] == 0

    resp = client.put("/admin/api/coin-settings", json={"rewardDare": 4, "dailyLimit": 7})
    assert resp.get_json() == {"rewardDare": 4, "rewardTruth": 1, "dailyLimit": 7}
    assert client.put("/admin/api/coin-settings", json={"rewardDare": -1}).status_code == 400
    client.put("/admin/api/coin-settings", json={"rewardDare": 2, "dailyLimit": 5})


def test_daily_limit_per_type(client, raw_db):
    register_and_verify(client, raw_db, "limit@example.com")
    admin_login(client)
    client.put("/admin/api/coin-settings", json={"dailyLimit": 2})
    client.post("/admin/api/logout")
    client.post("/api/auth/login", json={"email": "limit@example.com", "password": "supersecret1"})
    assert submit(client, "truth", "Первый вопрос для лимита монет").status_code == 200
    assert submit(client, "truth", "Совсем другой второй вопрос про лимит").status_code == 200
    resp = submit(client, "truth", "Третий вопрос который уже не пройдёт")
    assert resp.status_code == 429 and resp.get_json()["limitReached"]
    # другой тип считается отдельно
    assert submit(client, "dare", "Фант который ещё можно отправить").status_code == 200
    admin_login(client)
    client.put("/admin/api/coin-settings", json={"dailyLimit": 5})


def test_moscow_day_boundary():
    # 21:30 UTC уже следующие сутки по Москве: день начался в 21:00 UTC
    now = datetime(2026, 12, 15, 21, 30)
    assert coins.moscow_day_start_utc(now) == "2026-12-15 21:00:00"
    now = datetime(2026, 12, 15, 20, 30)
    assert coins.moscow_day_start_utc(now) == "2026-12-14 21:00:00"


def test_admin_user_card_has_ledger(client, raw_db):
    register_and_verify(client, raw_db, "card@example.com")
    submit(client, "truth", "Вопрос для карточки игрока монет")
    tid = my_items(client)["truth"]["id"]
    admin_login(client)
    client.post(f"/admin/api/fanty/truths/{tid}/activate")
    users = client.get("/admin/api/users").get_json()
    me = next(u for u in users if u["email"] == "card@example.com")
    assert me["coins"] == 1
    card = client.get(f"/admin/api/users/{me['id']}/coins").get_json()
    assert card["balance"] == 1 and card["items"][0]["text"] == "Вопрос для карточки игрока монет"
