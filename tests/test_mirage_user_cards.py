import io
import os

from PIL import Image

from tests.test_admin import admin_login
from tests.test_my_rooms import login


def picture(size=(600, 840), fmt="JPEG", color=(200, 60, 120)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    buf.seek(0)
    return buf


def submit(client, data=None, name="card.jpg", confirmed=True, **kw):
    form = {"file": (data or picture(), name)}
    if confirmed:
        form["confirmed"] = "1"
    return client.post("/api/mirage/cards/submit", data=form, content_type="multipart/form-data", **kw)


def my_cards(client):
    resp = client.get("/api/mirage/my-cards")
    assert resp.status_code == 200
    return resp.get_json()["items"]


def upload_path(url):
    return os.path.join(os.environ["UPLOAD_DIR"], url.rsplit("/", 1)[-1])


def test_needs_an_account(client):
    assert submit(client).status_code == 401
    assert client.get("/api/mirage/my-cards").status_code == 401


def test_needs_the_checklist_confirmed(client, raw_db):
    login(client, raw_db)
    resp = submit(client, confirmed=False)
    assert resp.status_code == 400


def test_picture_is_saved_as_750x1050_webp_and_waits_for_review(client, raw_db):
    login(client, raw_db)
    assert submit(client, picture((1500, 2100))).status_code == 200
    [item] = my_cards(client)
    assert item["status"] == "pending"
    with Image.open(upload_path(item["url"])) as img:
        assert img.format == "WEBP" and img.size == (750, 1050)
    with Image.open(upload_path(item["thumbUrl"])) as img:
        assert img.size == (240, 336)
    row = raw_db.execute("SELECT status, source FROM mirage_cards WHERE id = ?", (item["id"],)).fetchone()
    assert (row["status"], row["source"]) == ("review", "user")


def test_wrong_proportions_are_cut_in_the_middle(client, raw_db):
    login(client, raw_db)
    wide = io.BytesIO()
    img = Image.new("RGB", (1400, 700), (255, 0, 0))
    img.paste((0, 0, 255), (500, 0, 900, 700))  # the middle is blue
    img.save(wide, "PNG")
    wide.seek(0)
    assert submit(client, wide, name="wide.png").status_code == 200
    [item] = my_cards(client)
    with Image.open(upload_path(item["url"])) as saved:
        assert saved.size == (750, 1050)
        r, g, b = saved.convert("RGB").getpixel((375, 525))
        assert b > 200 and r < 60


def test_not_a_picture_is_refused(client, raw_db):
    login(client, raw_db)
    assert submit(client, io.BytesIO(b"hello"), name="a.jpg").status_code == 400
    assert submit(client, io.BytesIO(b"hello"), name="a.txt").status_code == 400
    assert my_cards(client) == []


def test_only_five_wait_for_review(client, raw_db):
    login(client, raw_db)
    for _ in range(5):
        assert submit(client).status_code == 200
    resp = submit(client)
    assert resp.status_code == 400 and "5" in resp.get_json()["error"]
    # taking one back frees a place
    assert client.delete(f"/api/mirage/my-cards/{my_cards(client)[0]['id']}").status_code == 200
    assert submit(client).status_code == 200


def test_withdraw_removes_the_files(client, raw_db):
    login(client, raw_db)
    submit(client)
    [item] = my_cards(client)
    big, small = upload_path(item["url"]), upload_path(item["thumbUrl"])
    assert os.path.exists(big) and os.path.exists(small)
    assert client.delete(f"/api/mirage/my-cards/{item['id']}").status_code == 200
    assert not os.path.exists(big) and not os.path.exists(small)
    assert my_cards(client) == []


def test_nobody_withdraws_somebody_elses_picture(client, raw_db):
    login(client, raw_db, "a@example.com")
    submit(client)
    card_id = my_cards(client)[0]["id"]
    client.post("/api/auth/logout")
    login(client, raw_db, "b@example.com")
    assert client.delete(f"/api/mirage/my-cards/{card_id}").status_code == 404
    assert my_cards(client) == []


def test_admin_sees_the_author_and_decides(client, raw_db):
    login(client, raw_db)
    submit(client)
    card_id = my_cards(client)[0]["id"]
    admin_login(client)

    cards = client.get("/admin/api/mirage/cards").get_json()
    mine = next(c for c in cards if c["id"] == card_id)
    assert mine["status"] == "review" and mine["source"] == "user" and mine["author"]

    resp = client.post(f"/admin/api/mirage/cards/{card_id}/status", json={"status": "rejected", "reason": "Текст на картинке"})
    assert resp.status_code == 200
    item = my_cards(client)[0]
    assert item["status"] == "rejected" and item["rejectReason"] == "Текст на картинке" and item["reviewedAt"]
    # a rejected picture cannot be taken back, it is already looked at
    assert client.delete(f"/api/mirage/my-cards/{card_id}").status_code == 400

    assert client.post(f"/admin/api/mirage/cards/{card_id}/status", json={"status": "active"}).status_code == 200
    item = my_cards(client)[0]
    assert item["status"] == "approved" and item["rejectReason"] is None
    row = raw_db.execute("SELECT 1 FROM mirage_cards WHERE id = ? AND status = 'active'", (card_id,)).fetchone()
    assert row  # now it can be dealt in a game


def test_picture_in_review_is_not_dealt(client, raw_db):
    login(client, raw_db)
    submit(client)
    card_id = my_cards(client)[0]["id"]
    assert raw_db.execute("SELECT status FROM mirage_cards WHERE id = ?", (card_id,)).fetchone()["status"] == "review"
