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


# ---- photos ------------------------------------------------------------------
# Only the first bytes matter for detection, so tiny fake "images" are enough.

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
GIF = b"GIF89a" + b"\x00" * 100
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 100
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def upload_many(client, files):
    return client.post(
        "/file",
        data={"file": [(io.BytesIO(content), name) for name, content in files]},
        content_type="multipart/form-data",
    )


def test_photo_picker_opens_the_camera_roll(client):
    page = client.get("/").get_data(as_text=True)

    photo_input = re.search(r'<input id="photos"[^>]*>', page).group(0)
    assert 'accept="image/*"' in photo_input
    assert "multiple" in photo_input
    assert "capture" not in photo_input  # would force the camera instead


def test_several_photos_in_one_upload_become_separate_items(client, tmp_path):
    response = upload_many(client, [("IMG_0001.jpg", JPEG), ("IMG_0002.png", PNG)])

    assert response.status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "IMG_0001.jpg" in page
    assert "IMG_0002.png" in page
    assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 2


@pytest.mark.parametrize(
    "name, content, mime",
    [("a.jpg", JPEG, "image/jpeg"), ("b.png", PNG, "image/png"),
     ("c.gif", GIF, "image/gif"), ("d.webp", WEBP, "image/webp")],
)
def test_photos_get_an_inline_preview(client, name, content, mime):
    upload(client, content, name)
    (item_id,) = set(item_ids(client))
    page = client.get("/").get_data(as_text=True)

    assert f'src="/items/{item_id}/view"' in page

    response = client.get(f"/items/{item_id}/view")
    assert response.status_code == 200
    assert response.mimetype == mime
    assert response.data == content
    assert "attachment" not in response.headers.get("Content-Disposition", "")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in response.headers["Content-Security-Policy"]


def test_photos_can_still_be_downloaded(client):
    upload(client, JPEG, "IMG_0001.jpg")
    (item_id,) = set(item_ids(client))

    response = client.get(f"/items/{item_id}/download")

    assert response.data == JPEG
    assert "attachment" in response.headers["Content-Disposition"]


@pytest.mark.parametrize(
    "name, content",
    [
        ("photo.jpg", b"<html><script>alert(1)</script></html>"),  # renamed HTML
        ("logo.png", SVG),  # SVG can carry scripts
        ("drawing.svg", SVG),
        ("IMG_0003.heic", HEIC),  # most browsers can't display HEIC
        ("notes.txt", b"just text"),
    ],
)
def test_non_previewable_files_get_no_preview(client, name, content):
    upload(client, content, name)
    (item_id,) = set(item_ids(client))
    page = client.get("/").get_data(as_text=True)

    assert "/view" not in page
    assert client.get(f"/items/{item_id}/view").status_code == 404
    # ...but they are still on the clipboard as a normal download.
    assert name in page
    assert client.get(f"/items/{item_id}/download").data == content


def test_text_items_have_no_view(client):
    client.post("/text", data={"text": "hi"})
    (item_id,) = set(item_ids(client))

    assert client.get(f"/items/{item_id}/view").status_code == 404


def test_expired_photo_preview_is_gone(client, clock):
    upload(client, JPEG, "IMG_0001.jpg")
    (item_id,) = set(item_ids(client))

    clock.advance(24 * HOUR)

    assert client.get(f"/items/{item_id}/view").status_code == 404


def test_empty_entries_in_a_multi_upload_are_ignored(client):
    response = upload_many(client, [("", b""), ("IMG_0001.jpg", JPEG)])

    assert response.status_code == 302
    assert len(set(item_ids(client))) == 1
