import time

import pytest

from server import friends, push


@pytest.fixture(autouse=True)
def _push_log(monkeypatch):
    """Пуши не уходят в сеть: складываем их в список (отправка идёт сразу, без потоков)."""
    sent = []
    monkeypatch.setattr(push, "SYNC", True)
    monkeypatch.setattr(push, "webpush_send", lambda sub, payload: sent.append((sub["endpoint"], payload)))
    return sent


@pytest.fixture(autouse=True)
def _reset_link_mode(raw_db):
    raw_db.execute("DELETE FROM app_settings WHERE key = ?", (friends.LINK_MODE_KEY,))
    raw_db.commit()


@pytest.fixture()
def sent(_push_log):
    return _push_log


def make_user(raw_db, email, name=None):
    import uuid

    uid = str(uuid.uuid4())
    raw_db.execute(
        "INSERT INTO users (id, email, password_hash, email_verified, name, avatar_type, avatar_value) "
        "VALUES (?, ?, 'x', 1, ?, 'emoji', '🐼')",
        (uid, email, name or email.split("@")[0]),
    )
    raw_db.commit()
    return uid


def as_user(app_client, uid):
    with app_client.session_transaction() as s:
        s.clear()
        s["user_id"] = uid


def client_for(uid):
    from server.app import app

    c = app.test_client()
    as_user(c, uid)
    return c


def subscribe(c, endpoint="https://push.example/abc"):
    return c.post("/api/push/subscribe", json={"endpoint": endpoint, "keys": {"p256dh": "k", "auth": "a"}})


def test_request_accept_makes_mutual_friends_and_pushes_both(raw_db, sent):
    a, b = make_user(raw_db, "a@x.ru", "Олег"), make_user(raw_db, "b@x.ru", "Маша")
    ca, cb = client_for(a), client_for(b)
    subscribe(ca, "https://push.example/a")
    subscribe(cb, "https://push.example/b")

    assert ca.post("/api/friends/requests", json={"userId": b}).get_json()["status"] == "sent"
    assert [e for e, _ in sent] == ["https://push.example/b"]  # пуш получателю запроса
    assert "Олег хочет добавить" in sent[0][1]

    incoming = cb.get("/api/friends").get_json()["incoming"]
    assert [i["id"] for i in incoming] == [a]
    assert ca.get("/api/friends").get_json()["outgoing"][0]["id"] == b
    assert cb.get("/api/friends/summary").get_json()["incoming"] == 1

    assert cb.post(f"/api/friends/requests/{incoming[0]['requestId']}/accept").status_code == 200
    assert [e for e, _ in sent][-1] == "https://push.example/a"  # пуш отправителю: «принял»
    assert "Теперь вы друзья" in sent[-1][1]

    assert [f["id"] for f in ca.get("/api/friends").get_json()["friends"]] == [b]
    assert [f["id"] for f in cb.get("/api/friends").get_json()["friends"]] == [a]
    assert cb.get("/api/friends/summary").get_json()["incoming"] == 0
    assert friends.friend_ids(raw_db, a) == {b}


def test_cannot_request_self_or_twice_or_when_already_friends(raw_db):
    a, b = make_user(raw_db, "a@x.ru"), make_user(raw_db, "b@x.ru")
    ca = client_for(a)
    assert ca.post("/api/friends/requests", json={"userId": a}).status_code == 400
    assert ca.post("/api/friends/requests", json={"userId": "no-such"}).status_code == 404
    assert ca.post("/api/friends/requests", json={"userId": b}).get_json()["status"] == "sent"
    assert ca.post("/api/friends/requests", json={"userId": b}).get_json()["status"] == "exists"
    assert raw_db.execute("SELECT COUNT(*) FROM friend_requests").fetchone()[0] == 1


def test_mutual_request_becomes_friendship(raw_db):
    a, b = make_user(raw_db, "a@x.ru"), make_user(raw_db, "b@x.ru")
    client_for(a).post("/api/friends/requests", json={"userId": b})
    res = client_for(b).post("/api/friends/requests", json={"userId": a}).get_json()
    assert res["status"] == "accepted"
    assert friends.are_friends(raw_db, a, b) and friends.are_friends(raw_db, b, a)
    assert raw_db.execute("SELECT COUNT(*) FROM friend_requests").fetchone()[0] == 0
    assert client_for(b).post("/api/friends/requests", json={"userId": a}).get_json()["status"] == "friends"


def test_decline_withdraw_and_foreign_requests(raw_db):
    a, b, c = (make_user(raw_db, f"{n}@x.ru") for n in "abc")
    ca, cb, cc = client_for(a), client_for(b), client_for(c)
    ca.post("/api/friends/requests", json={"userId": b})
    rid = cb.get("/api/friends").get_json()["incoming"][0]["requestId"]
    # чужой человек не может принять и не может отменить
    assert cc.post(f"/api/friends/requests/{rid}/accept").status_code == 404
    cc.delete(f"/api/friends/requests/{rid}")
    assert raw_db.execute("SELECT COUNT(*) FROM friend_requests").fetchone()[0] == 1
    # отправитель не может принять свой же запрос
    assert ca.post(f"/api/friends/requests/{rid}/accept").status_code == 404
    # получатель отклоняет
    cb.delete(f"/api/friends/requests/{rid}")
    assert raw_db.execute("SELECT COUNT(*) FROM friend_requests").fetchone()[0] == 0
    # отправитель отзывает
    ca.post("/api/friends/requests", json={"userId": b})
    rid = ca.get("/api/friends").get_json()["outgoing"][0]["requestId"]
    ca.delete(f"/api/friends/requests/{rid}")
    assert raw_db.execute("SELECT COUNT(*) FROM friend_requests").fetchone()[0] == 0
    assert not friends.are_friends(raw_db, a, b)


def test_remove_friend_both_sides(raw_db):
    a, b = make_user(raw_db, "a@x.ru"), make_user(raw_db, "b@x.ru")
    client_for(a).post("/api/friends/requests", json={"userId": b})
    client_for(b).post("/api/friends/requests", json={"userId": a})
    assert client_for(a).delete(f"/api/friends/{b}").status_code == 200
    assert friends.friend_ids(raw_db, a) == set() and friends.friend_ids(raw_db, b) == set()


def test_requires_login(client):
    assert client.get("/api/friends").status_code == 401
    assert client.post("/api/friends/requests", json={"userId": "x"}).status_code == 401
    assert client.get("/api/friends/summary").get_json()["authenticated"] is False


def test_online_window(raw_db):
    a, b, c = (make_user(raw_db, f"{n}@x.ru") for n in "abc")
    now = time.time()
    raw_db.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (now - 60, b))  # минуту назад: в сети
    raw_db.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (now - 600, c))  # 10 минут: не в сети
    for other in (b, c):
        raw_db.execute("INSERT INTO friendships (user_id, friend_id) VALUES (?, ?)", (a, other))
        raw_db.execute("INSERT INTO friendships (user_id, friend_id) VALUES (?, ?)", (other, a))
    raw_db.commit()
    assert friends.is_online(raw_db, b) and not friends.is_online(raw_db, c)
    assert friends.online_ids(raw_db, [a, b, c]) == {b}
    got = {f["id"]: f["online"] for f in client_for(a).get("/api/friends").get_json()["friends"]}
    assert got == {b: True, c: False}


def test_touch_is_throttled(raw_db):
    a = make_user(raw_db, "a@x.ru")
    friends.touch_user(raw_db, a, now=1000.0)
    friends.touch_user(raw_db, a, now=1010.0)  # меньше 30 секунд: запись не меняется
    assert raw_db.execute("SELECT last_seen_at FROM users WHERE id = ?", (a,)).fetchone()[0] == 1000.0
    friends.touch_user(raw_db, a, now=1040.0)
    assert raw_db.execute("SELECT last_seen_at FROM users WHERE id = ?", (a,)).fetchone()[0] == 1040.0


def test_api_call_marks_user_online(raw_db):
    a = make_user(raw_db, "a@x.ru")
    client_for(a).get("/api/friends/summary")
    assert friends.is_online(raw_db, a)


def test_invite_link_info_and_request(raw_db):
    a, b = make_user(raw_db, "a@x.ru", "Олег"), make_user(raw_db, "b@x.ru")
    ca, cb = client_for(a), client_for(b)
    invite = ca.get("/api/friends/invite").get_json()
    assert invite["url"].endswith("/i/" + invite["code"])
    assert ca.get("/api/friends/invite").get_json()["code"] == invite["code"]  # постоянная
    qr = ca.get("/api/friends/invite-qr.svg")
    assert qr.status_code == 200 and b"<svg" in qr.data
    info = cb.get(f"/api/friends/invite/{invite['code']}").get_json()
    assert info["inviter"]["name"] == "Олег" and info["relation"] == "none"
    assert cb.get("/api/friends/invite/nope").status_code == 404
    assert cb.post("/api/friends/requests", json={"inviteCode": invite["code"]}).get_json()["status"] == "sent"


def test_invite_claim_creates_request_for_new_account(raw_db, sent):
    inviter, newbie = make_user(raw_db, "a@x.ru", "Ира"), make_user(raw_db, "n@x.ru", "Новичок")
    code = client_for(inviter).get("/api/friends/invite").get_json()["code"]
    cn = client_for(newbie)
    subscribe(cn, "https://push.example/n")
    res = cn.post("/api/friends/invite-claim", json={"code": code}).get_json()
    assert res["status"] == "sent"
    incoming = cn.get("/api/friends").get_json()["incoming"]
    assert incoming[0]["id"] == inviter and incoming[0]["source"] == "invite"
    assert not friends.are_friends(raw_db, inviter, newbie)  # принимать надо
    assert "Пригласил" in sent[-1][1]
    # второй раз не срабатывает
    assert cn.post("/api/friends/invite-claim", json={"code": code}).get_json()["status"] == "ignored"


def test_invite_claim_auto_mode_and_old_accounts(raw_db):
    inviter, newbie, old = (make_user(raw_db, f"{n}@x.ru") for n in "ino")
    raw_db.execute("UPDATE users SET created_at = datetime('now', '-10 days') WHERE id = ?", (old,))
    raw_db.commit()
    code = client_for(inviter).get("/api/friends/invite").get_json()["code"]
    assert client_for(old).post("/api/friends/invite-claim", json={"code": code}).get_json()["status"] == "ignored"
    friends.set_link_mode(raw_db, "auto")
    raw_db.commit()
    assert client_for(newbie).post("/api/friends/invite-claim", json={"code": code}).get_json()["status"] == "friends"
    assert friends.are_friends(raw_db, inviter, newbie)


def test_admin_setting_roundtrip(client, raw_db):
    assert friends.get_link_mode(raw_db) == "request"
    with pytest.raises(ValueError):
        friends.set_link_mode(raw_db, "weird")


def test_outgoing_requests_are_limited(raw_db, monkeypatch):
    monkeypatch.setattr(friends, "MAX_OUTGOING", 2)
    a = make_user(raw_db, "a@x.ru")
    others = [make_user(raw_db, f"u{i}@x.ru") for i in range(3)]
    ca = client_for(a)
    assert [ca.post("/api/friends/requests", json={"userId": o}).status_code for o in others] == [200, 200, 429]


def test_push_subscribe_unsubscribe_and_dead_endpoint_removed(raw_db, monkeypatch):
    a, b = make_user(raw_db, "a@x.ru"), make_user(raw_db, "b@x.ru")
    cb = client_for(b)
    assert subscribe(cb, "https://push.example/b").status_code == 200
    assert cb.post("/api/push/subscribe", json={"endpoint": "http://bad", "keys": {"p256dh": "k", "auth": "a"}}).status_code == 400

    class Gone(Exception):
        response = type("R", (), {"status_code": 410})()

    def boom(sub, payload):
        raise Gone()

    monkeypatch.setattr(push, "webpush_send", boom)
    client_for(a).post("/api/friends/requests", json={"userId": b})
    assert raw_db.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] == 0  # мёртвая подписка убрана

    subscribe(cb, "https://push.example/b2")
    cb.post("/api/push/unsubscribe", json={"endpoint": "https://push.example/b2"})
    assert raw_db.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] == 0


def test_push_subscription_moves_to_new_user_on_same_device(raw_db):
    a, b = make_user(raw_db, "a@x.ru"), make_user(raw_db, "b@x.ru")
    subscribe(client_for(a), "https://push.example/phone")
    subscribe(client_for(b), "https://push.example/phone")
    rows = raw_db.execute("SELECT user_id FROM push_subscriptions").fetchall()
    assert [r[0] for r in rows] == [b]


def test_push_key_endpoint(client):
    data = client.get("/api/push/key").get_json()
    assert data["enabled"] is True and len(data["key"]) > 40


def test_friend_list_uses_indexes(raw_db):
    plan = " ".join(
        r[3]
        for r in raw_db.execute(
            "EXPLAIN QUERY PLAN SELECT u.id FROM friendships f JOIN users u ON u.id = f.friend_id WHERE f.user_id = ?", ("x",)
        )
    )
    assert "SCAN f" not in plan and "SCAN friendships" not in plan
    plan = " ".join(
        r[3] for r in raw_db.execute("EXPLAIN QUERY PLAN SELECT * FROM players WHERE user_id = ?", ("x",))
    )
    assert "idx_players_user" in plan
