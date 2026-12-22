import json
import re
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from flask import Flask, jsonify, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB max upload

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = BASE_DIR / "keepsake.db"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS keepsakes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                sender TEXT NOT NULL,
                recipient TEXT NOT NULL,
                intro_note TEXT DEFAULT '',
                theme TEXT DEFAULT 'blush',
                effect TEXT DEFAULT 'hearts',
                event_date TEXT DEFAULT '',
                event_label TEXT DEFAULT 'Days since we met',
                lock_question TEXT DEFAULT '',
                lock_answer TEXT DEFAULT '',
                spotify_url TEXT DEFAULT '',
                audio_file TEXT DEFAULT '',
                voice_file TEXT DEFAULT '',
                scratch_message TEXT DEFAULT '',
                polaroids_json TEXT DEFAULT '[]',
                envelopes_json TEXT DEFAULT '[]',
                timeline_json TEXT DEFAULT '[]',
                reasons_json TEXT DEFAULT '[]',
                lyrics_json TEXT DEFAULT '[]',
                unlock_at TEXT DEFAULT '',
                cert_title TEXT DEFAULT 'Certified Fav Human',
                views INTEGER DEFAULT 0,
                last_opened TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Auto-migrate older databases if columns don't exist yet
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(keepsakes)").fetchall()}
        migrations = {
            "timeline_json": "TEXT DEFAULT '[]'",
            "reasons_json": "TEXT DEFAULT '[]'",
            "lyrics_json": "TEXT DEFAULT '[]'",
            "unlock_at": "TEXT DEFAULT ''",
            "cert_title": "TEXT DEFAULT 'Certified Fav Human'",
        }
        for col, col_def in migrations.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE keepsakes ADD COLUMN {col} {col_def}")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL,
                author TEXT NOT NULL,
                message TEXT NOT NULL,
                emoji TEXT DEFAULT '❤️',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


init_db()


def clean_slug(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9-]+", "-", raw.strip().lower()).strip("-")
    return s or f"gift-{uuid.uuid4().hex[:6]}"


def to_spotify_embed(url: str) -> str:
    if not url:
        return ""
    if "open.spotify.com/embed/" in url:
        return url
    m = re.search(r"open\.spotify\.com/(track|album|playlist)/([a-zA-Z0-9]+)", url)
    if m:
        return f"https://open.spotify.com/embed/{m.group(1)}/{m.group(2)}?utm_source=generator"
    return ""


def save_upload(file_obj) -> str:
    if not file_obj or not file_obj.filename:
        return ""
    ext = Path(secure_filename(file_obj.filename)).suffix.lower()
    if ext not in {".mp3", ".wav", ".ogg", ".m4a", ".webm", ".png", ".jpg", ".jpeg", ".gif", ".webp"}:
        return ""
    name = f"{uuid.uuid4().hex}{ext}"
    file_obj.save(UPLOAD_DIR / name)
    return name


def parse_card_row(row):
    card = dict(row)
    for key, src in [
        ("polaroids", "polaroids_json"),
        ("envelopes", "envelopes_json"),
        ("timeline", "timeline_json"),
        ("reasons", "reasons_json"),
        ("lyrics", "lyrics_json"),
    ]:
        card[key] = json.loads(card.get(src) or "[]")
    return card


@app.route("/")
def home():
    with get_db() as conn:
        cards = conn.execute("SELECT * FROM keepsakes ORDER BY id DESC").fetchall()
        replies = conn.execute("SELECT * FROM replies ORDER BY id DESC").fetchall()
    replies_by_slug = {}
    for r in replies:
        replies_by_slug.setdefault(r["slug"], []).append(dict(r))
    return render_template("index.html", cards=[dict(c) for c in cards], replies_by_slug=replies_by_slug, edit_card=None)


@app.route("/edit/<slug>")
def edit_card(slug):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM keepsakes WHERE slug = ?", (slug,)).fetchone()
        if not row:
            return redirect(url_for("home"))
        cards = conn.execute("SELECT * FROM keepsakes ORDER BY id DESC").fetchall()
        replies = conn.execute("SELECT * FROM replies ORDER BY id DESC").fetchall()
    replies_by_slug = {}
    for r in replies:
        replies_by_slug.setdefault(r["slug"], []).append(dict(r))
    return render_template("index.html", cards=[dict(c) for c in cards], replies_by_slug=replies_by_slug, edit_card=parse_card_row(row))


@app.route("/create", methods=["POST"])
def create_card():
    slug = clean_slug(request.form.get("slug") or request.form.get("title", ""))
    with get_db() as conn:
        if conn.execute("SELECT 1 FROM keepsakes WHERE slug = ?", (slug,)).fetchone():
            slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    audio_file = save_upload(request.files.get("audio_file"))
    voice_file = save_upload(request.files.get("voice_file"))

    captions = request.form.getlist("polaroid_caption")
    photos = request.files.getlist("polaroid_photo")
    polaroids = []
    for i, cap in enumerate(captions):
        photo_name = save_upload(photos[i]) if i < len(photos) else ""
        if photo_name or cap.strip():
            polaroids.append({"photo": photo_name, "caption": cap.strip()})

    env_titles = request.form.getlist("env_title")
    env_bodies = request.form.getlist("env_body")
    envelopes = [{"title": t.strip(), "body": b.strip()} for t, b in zip(env_titles, env_bodies) if t.strip() and b.strip()]

    tl_dates = request.form.getlist("tl_date")
    tl_titles = request.form.getlist("tl_title")
    tl_descs = request.form.getlist("tl_desc")
    timeline = [
        {"date": d.strip(), "title": t.strip(), "desc": ds.strip()}
        for d, t, ds in zip(tl_dates, tl_titles, tl_descs)
        if t.strip() or ds.strip()
    ]

    reasons = [ln.strip() for ln in request.form.get("reasons_text", "").splitlines() if ln.strip()]
    lyrics = [ln.strip() for ln in request.form.get("lyrics_text", "").splitlines() if ln.strip()]
    spotify_embed = to_spotify_embed(request.form.get("spotify_url", ""))

    with get_db() as conn:
        conn.execute("""
            INSERT INTO keepsakes (
                slug, title, sender, recipient, intro_note, theme, effect,
                event_date, event_label, lock_question, lock_answer,
                spotify_url, audio_file, voice_file, scratch_message,
                polaroids_json, envelopes_json, timeline_json, reasons_json,
                lyrics_json, unlock_at, cert_title
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            slug,
            request.form.get("title", "A Little Gift").strip(),
            request.form.get("sender", "Someone who cares").strip(),
            request.form.get("recipient", "You").strip(),
            request.form.get("intro_note", "").strip(),
            request.form.get("theme", "blush"),
            request.form.get("effect", "hearts"),
            request.form.get("event_date", "").strip(),
            request.form.get("event_label", "Days together").strip(),
            request.form.get("lock_question", "").strip(),
            request.form.get("lock_answer", "").strip().lower(),
            spotify_embed,
            audio_file,
            voice_file,
            request.form.get("scratch_message", "").strip(),
            json.dumps(polaroids),
            json.dumps(envelopes),
            json.dumps(timeline),
            json.dumps(reasons),
            json.dumps(lyrics),
            request.form.get("unlock_at", "").strip(),
            request.form.get("cert_title", "Certified Fav Human").strip() or "Certified Fav Human",
        ))

    return redirect(url_for("home") + f"?created={slug}")


@app.route("/update/<slug>", methods=["POST"])
def update_card(slug):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM keepsakes WHERE slug = ?", (slug,)).fetchone()
        if not row:
            return redirect(url_for("home"))
        old = parse_card_row(row)

    new_audio = save_upload(request.files.get("audio_file")) or old["audio_file"]
    new_voice = save_upload(request.files.get("voice_file")) or old["voice_file"]

    # Keep existing polaroids unless replaced + add new ones
    existing_photos = request.form.getlist("existing_photo")
    captions = request.form.getlist("polaroid_caption")
    photos = request.files.getlist("polaroid_photo")
    polaroids = []
    for i, cap in enumerate(captions):
        uploaded = save_upload(photos[i]) if i < len(photos) else ""
        kept = existing_photos[i] if i < len(existing_photos) else ""
        photo_name = uploaded or kept
        if photo_name or cap.strip():
            polaroids.append({"photo": photo_name, "caption": cap.strip()})

    env_titles = request.form.getlist("env_title")
    env_bodies = request.form.getlist("env_body")
    envelopes = [{"title": t.strip(), "body": b.strip()} for t, b in zip(env_titles, env_bodies) if t.strip() and b.strip()]

    tl_dates = request.form.getlist("tl_date")
    tl_titles = request.form.getlist("tl_title")
    tl_descs = request.form.getlist("tl_desc")
    timeline = [
        {"date": d.strip(), "title": t.strip(), "desc": ds.strip()}
        for d, t, ds in zip(tl_dates, tl_titles, tl_descs)
        if t.strip() or ds.strip()
    ]

    reasons = [ln.strip() for ln in request.form.get("reasons_text", "").splitlines() if ln.strip()]
    lyrics = [ln.strip() for ln in request.form.get("lyrics_text", "").splitlines() if ln.strip()]
    spotify_embed = to_spotify_embed(request.form.get("spotify_url", ""))

    with get_db() as conn:
        conn.execute("""
            UPDATE keepsakes SET
                title=?, sender=?, recipient=?, intro_note=?, theme=?, effect=?,
                event_date=?, event_label=?, lock_question=?, lock_answer=?,
                spotify_url=?, audio_file=?, voice_file=?, scratch_message=?,
                polaroids_json=?, envelopes_json=?, timeline_json=?, reasons_json=?,
                lyrics_json=?, unlock_at=?, cert_title=?
            WHERE slug=?
        """, (
            request.form.get("title", "A Little Gift").strip(),
            request.form.get("sender", "Someone who cares").strip(),
            request.form.get("recipient", "You").strip(),
            request.form.get("intro_note", "").strip(),
            request.form.get("theme", "blush"),
            request.form.get("effect", "hearts"),
            request.form.get("event_date", "").strip(),
            request.form.get("event_label", "Days together").strip(),
            request.form.get("lock_question", "").strip(),
            request.form.get("lock_answer", "").strip().lower(),
            spotify_embed,
            new_audio,
            new_voice,
            request.form.get("scratch_message", "").strip(),
            json.dumps(polaroids),
            json.dumps(envelopes),
            json.dumps(timeline),
            json.dumps(reasons),
            json.dumps(lyrics),
            request.form.get("unlock_at", "").strip(),
            request.form.get("cert_title", "Certified Fav Human").strip() or "Certified Fav Human",
            slug,
        ))

    return redirect(url_for("home") + f"?updated={slug}")


@app.route("/card/<slug>")
def view_card(slug):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM keepsakes WHERE slug = ?", (slug,)).fetchone()
        if not row:
            return "Keepsake not found", 404
        now_str = datetime.now().strftime("%d %b %Y, %I:%M %p")
        conn.execute("UPDATE keepsakes SET views = views + 1, last_opened = ? WHERE slug = ?", (now_str, slug))
        replies = conn.execute("SELECT * FROM replies WHERE slug = ? ORDER BY id DESC", (slug,)).fetchall()

    return render_template("card.html", card=parse_card_row(row), replies=[dict(r) for r in replies])


@app.route("/api/reply/<slug>", methods=["POST"])
def add_reply(slug):
    data = request.get_json() or {}
    author = (data.get("author") or "Friend").strip()[:40]
    message = (data.get("message") or "").strip()[:500]
    emoji = (data.get("emoji") or "❤️").strip()[:4]
    if not message:
        return jsonify({"error": "Message required"}), 400
    with get_db() as conn:
        conn.execute("INSERT INTO replies (slug, author, message, emoji) VALUES (?, ?, ?, ?)", (slug, author, message, emoji))
    return jsonify({"ok": True, "author": author, "message": message, "emoji": emoji})


@app.route("/delete/<slug>", methods=["POST"])
def delete_card(slug):
    with get_db() as conn:
        conn.execute("DELETE FROM keepsakes WHERE slug = ?", (slug,))
        conn.execute("DELETE FROM replies WHERE slug = ?", (slug,))
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(debug=True, port=5000)