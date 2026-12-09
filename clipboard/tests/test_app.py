"""Tests for the clipboard. Each test gets an empty temporary data folder and
a fake clock it can move forward, so expiry is tested without waiting."""

import io
import json
import re

import pytest

from app import create_app

HOUR = 3600


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def app(tmp_path, clock):
    return create_app({
        "TESTING": True,
        "DATA_DIR": str(tmp_path),
        "CLOCK": clock,
        "TTL_SECONDS": 24 * HOUR,
        "MAX_CONTENT_LENGTH": 1024,  # tiny limit so the 413 test is cheap
    })


@pytest.fixture
def client(app):
    return app.test_client()


def item_ids(client):
    page = client.get("/").get_data(as_text=True)
    return re.findall(r"/items/([0-9a-f]{32})/", page)


def upload(client, content=b"hello file", name="notes.txt"):
    return client.post(
        "/file",
        data={"file": (io.BytesIO(content), name)},
        content_type="multipart/form-data",
    )


# ---- text --------------------------------------------------------------------

def test_empty_page(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Nothing here yet." in response.get_data(as_text=True)


def test_saved_text_shows_up_for_everyone(client):
    response = client.post("/text", data={"text": "wifi password is on the fridge"})
    assert response.status_code == 302

    page = client.get("/").get_data(as_text=True)
    assert "wifi password is on the fridge" in page
    assert "expires in 24h 0m" in page


def test_raw_text_is_plain_text(client):
    client.post("/text", data={"text": "line one\nline two"})
    (item_id,) = set(item_ids(client))

    response = client.get(f"/items/{item_id}/raw")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "line one\nline two"
    assert response.headers["Content-Type"].startswith("text/plain")
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_text_is_html_escaped(client):
    client.post("/text", data={"text": "<script>alert(1)</script>"})

    page = client.get("/").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


@pytest.mark.parametrize("text", ["", "   \n  "])
def test_blank_text_is_rejected(client, text):
    response = client.post("/text", data={"text": text})

    assert response.status_code == 400
    assert "Type or paste some text first." in response.get_data(as_text=True)


def test_very_long_text_is_rejected(app, client):
    app.config["MAX_TEXT_CHARS"] = 10

    response = client.post("/text", data={"text": "x" * 11})

    assert response.status_code == 400


# ---- files -------------------------------------------------------------------

def test_uploaded_file_downloads_with_original_name(client):
    assert upload(client, b"hello file", "notes.txt").status_code == 302
    (item_id,) = set(item_ids(client))

    response = client.get(f"/items/{item_id}/download")

    assert response.status_code == 200
    assert response.data == b"hello file"
    assert "attachment" in response.headers["Content-Disposition"]
    assert "notes.txt" in response.headers["Content-Disposition"]


def test_file_size_is_shown(client):
    upload(client, b"x" * 500, "data.bin")

    assert "500 B" in client.get("/").get_data(as_text=True)


def test_html_upload_is_never_rendered_in_the_browser(client):
    upload(client, b"<script>alert(1)</script>", "evil.html")
    (item_id,) = set(item_ids(client))

    response = client.get(f"/items/{item_id}/download")

    assert response.mimetype == "application/octet-stream"
    assert "attachment" in response.headers["Content-Disposition"]


def test_path_in_filename_is_stripped(client):
    upload(client, b"x", "../../etc/passwd")

    page = client.get("/").get_data(as_text=True)
    assert "../" not in page
    assert "passwd" in page


def test_missing_file_is_rejected(client):
    response = client.post("/file", data={}, content_type="multipart/form-data")

    assert response.status_code == 400


def test_too_large_file_gets_a_friendly_error(client):
    response = upload(client, b"x" * 5000, "big.bin")

    assert response.status_code == 413
    assert "bigger than" in response.get_data(as_text=True)


# ---- expiry and deletion -------------------------------------------------------

def test_items_expire_after_24_hours(client, clock, tmp_path):
    client.post("/text", data={"text": "short-lived"})
    upload(client)
    ids = set(item_ids(client))

    clock.advance(24 * HOUR - 60)
    page = client.get("/").get_data(as_text=True)
    assert "short-lived" in page
    assert "expires in 1m" in page

    clock.advance(60)
    page = client.get("/").get_data(as_text=True)
    assert "short-lived" not in page
    assert "Nothing here yet." in page
    for item_id in ids:
        assert client.get(f"/items/{item_id}/download").status_code == 404
        assert not (tmp_path / item_id).exists()  # deleted from disk too


def test_newest_item_is_listed_first(client, clock):
    client.post("/text", data={"text": "first"})
    clock.advance(10)
    client.post("/text", data={"text": "second"})

    page = client.get("/").get_data(as_text=True)
    assert page.index("second") < page.index("first")


def test_delete_removes_item(client, tmp_path):
    client.post("/text", data={"text": "oops"})
    (item_id,) = set(item_ids(client))

    response = client.post(f"/items/{item_id}/delete")

    assert response.status_code == 302
    assert "oops" not in client.get("/").get_data(as_text=True)
    assert not (tmp_path / item_id).exists()


def test_half_written_upload_is_hidden_then_cleaned_up(client, clock, tmp_path):
    leftover = tmp_path / ("a" * 32)
    leftover.mkdir()
    (leftover / "payload").write_bytes(b"partial")

    assert "Nothing here yet." in client.get("/").get_data(as_text=True)
    assert leftover.exists()

    # Leftovers are aged by the folder's real mtime, so jump the fake clock
    # a day past it.
    clock.now = leftover.stat().st_mtime + 24 * HOUR
    client.get("/")
    assert not leftover.exists()


@pytest.mark.parametrize("bad_id", ["..", "not-an-id", "A" * 32])
def test_bad_item_ids_are_404(client, bad_id):
    assert client.get(f"/items/{bad_id}/download").status_code == 404
    assert client.post(f"/items/{bad_id}/delete").status_code == 404


def test_wrong_kind_is_404(client):
    client.post("/text", data={"text": "just text"})
    (item_id,) = set(item_ids(client))

    assert client.get(f"/items/{item_id}/download").status_code == 404


def test_items_survive_an_app_restart(tmp_path, clock):
    config = {"TESTING": True, "DATA_DIR": str(tmp_path), "CLOCK": clock}
    create_app(config).test_client().post("/text", data={"text": "still here"})

    page = create_app(config).test_client().get("/").get_data(as_text=True)
    assert "still here" in page


def test_meta_file_is_valid_json(client, tmp_path):
    client.post("/text", data={"text": "check"})
    (item_id,) = set(item_ids(client))

    meta = json.loads((tmp_path / item_id / "meta.json").read_text())
    assert meta["kind"] == "text"
    assert meta["expires_at"] - meta["created_at"] == 24 * HOUR
