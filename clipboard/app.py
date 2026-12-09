"""LAN clipboard: drop a bit of text or a file, and anyone on the home network
can open the page and grab it. Every item deletes itself after 24 hours.

Storage is plain files, one folder per item:
    <DATA_DIR>/<id>/meta.json   what it is, when it expires
    <DATA_DIR>/<id>/payload     the uploaded file (file items only)

Photos (JPEG, PNG, GIF, WebP) get a preview on the page. Whether a file is a
photo is decided from its first bytes, never from its name or the browser's
claimed type, so a renamed .html or .svg can't sneak into an <img> preview.
"""

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from flask import Flask, abort, redirect, render_template, request, send_file, url_for

ITEM_ID = re.compile(r"^[0-9a-f]{32}$")


def detect_image_type(path):
    """Return the MIME type if the file is an image browsers can preview
    safely, else None. Looks at the file's signature ("magic bytes")."""
    with open(path, "rb") as f:
        head = f.read(12)
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    # Deliberately not SVG (it can contain scripts) and not HEIC (most
    # browsers can't show it); those still upload fine as plain files.
    return None


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DATA_DIR=os.environ.get("CLIPBOARD_DATA_DIR", "/data"),
        TTL_SECONDS=int(float(os.environ.get("CLIPBOARD_TTL_HOURS", "24")) * 3600),
        MAX_CONTENT_LENGTH=int(os.environ.get("CLIPBOARD_MAX_UPLOAD_MB", "100")) * 1024 * 1024,
        MAX_TEXT_CHARS=100_000,
        CLOCK=time.time,  # swapped out in tests to fake the passing of time
    )
    if config:
        app.config.update(config)

    data_dir = Path(app.config["DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)

    def now():
        return app.config["CLOCK"]()

    # ---- storage helpers -------------------------------------------------

    def item_dir(item_id):
        # Only accept ids we generated, so a crafted URL can't reach
        # outside DATA_DIR (e.g. "../../etc").
        if not ITEM_ID.match(item_id):
            abort(404)
        return data_dir / item_id

    def read_meta(folder):
        try:
            return json.loads((folder / "meta.json").read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def save_item(meta, payload=None):
        item_id = uuid.uuid4().hex
        folder = data_dir / item_id
        folder.mkdir()
        if payload is not None:
            payload.save(folder / "payload")
            meta["size"] = (folder / "payload").stat().st_size
            image_type = detect_image_type(folder / "payload")
            if image_type:
                meta["image_type"] = image_type
        meta.update(id=item_id, created_at=now(), expires_at=now() + app.config["TTL_SECONDS"])
        # meta.json is written last: a folder without it is an upload still
        # in progress (or one that failed) and is never shown.
        tmp = folder / "meta.json.tmp"
        tmp.write_text(json.dumps(meta))
        tmp.replace(folder / "meta.json")
        return item_id

    def get_item_or_404(item_id):
        meta = read_meta(item_dir(item_id))
        if meta is None or meta["expires_at"] <= now():
            abort(404)
        return meta

    def purge_expired():
        for folder in data_dir.iterdir():
            if not folder.is_dir():
                continue
            meta = read_meta(folder)
            if meta is not None:
                expired = meta["expires_at"] <= now()
            else:
                # Half-written upload: give it a TTL from when it started.
                expired = folder.stat().st_mtime + app.config["TTL_SECONDS"] <= now()
            if expired:
                shutil.rmtree(folder, ignore_errors=True)

    def list_items():
        items = [m for m in (read_meta(f) for f in data_dir.iterdir() if f.is_dir()) if m]
        return sorted(items, key=lambda m: m["created_at"], reverse=True)

    def render_index(error=None, status=200):
        return render_template("index.html", items=list_items(), error=error, now=now()), status

    # ---- routes ------------------------------------------------------------

    @app.before_request
    def _purge():
        purge_expired()

    @app.get("/")
    def index():
        return render_index()

    @app.post("/text")
    def add_text():
        text = request.form.get("text", "")
        if not text.strip():
            return render_index("Type or paste some text first.", 400)
        if len(text) > app.config["MAX_TEXT_CHARS"]:
            return render_index("That text is too long. Upload it as a file instead.", 400)
        save_item({"kind": "text", "text": text})
        return redirect(url_for("index"))

    @app.post("/file")
    def add_file():
        # Several files can come in one request (e.g. photos picked
        # together from a phone's camera roll); each becomes its own item.
        uploads = [u for u in request.files.getlist("file") if u.filename]
        if not uploads:
            return render_index("Choose a file first.", 400)
        for upload in uploads:
            save_item({"kind": "file", "filename": os.path.basename(upload.filename)}, payload=upload)
        return redirect(url_for("index"))

    @app.get("/items/<item_id>/raw")
    def raw_text(item_id):
        meta = get_item_or_404(item_id)
        if meta["kind"] != "text":
            abort(404)
        return meta["text"], 200, {
            "Content-Type": "text/plain; charset=utf-8",
            "X-Content-Type-Options": "nosniff",
        }

    @app.get("/items/<item_id>/download")
    def download(item_id):
        meta = get_item_or_404(item_id)
        if meta["kind"] != "file":
            abort(404)
        # Always a download, never rendered in the browser: an uploaded
        # .html file can't run scripts on this page.
        return send_file(
            item_dir(item_id) / "payload",
            as_attachment=True,
            download_name=meta["filename"],
            mimetype="application/octet-stream",
        )

    @app.get("/items/<item_id>/view")
    def view_image(item_id):
        meta = get_item_or_404(item_id)
        if not meta.get("image_type"):
            abort(404)
        response = send_file(item_dir(item_id) / "payload", mimetype=meta["image_type"])
        # Belt and braces: the browser must treat this as exactly that image
        # type, and even if it didn't, nothing in it may run.
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response

    @app.post("/items/<item_id>/delete")
    def delete(item_id):
        folder = item_dir(item_id)
        if read_meta(folder) is None:
            abort(404)
        shutil.rmtree(folder, ignore_errors=True)
        return redirect(url_for("index"))

    @app.errorhandler(413)
    def too_large(_error):
        limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return render_index(
            f"That upload is bigger than the {limit_mb} MB limit. Try fewer files at once.", 413
        )

    # ---- template helpers --------------------------------------------------

    @app.template_filter("time_left")
    def time_left(expires_at):
        seconds = max(0, int(expires_at - now()))
        hours, remainder = divmod(seconds, 3600)
        minutes = remainder // 60
        return f"{hours}h {minutes}m" if hours else f"{minutes}m"

    @app.template_filter("filesize")
    def filesize(num_bytes):
        size = float(num_bytes or 0)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=5000)
