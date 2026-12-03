import os
import re
import sqlite3
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin")

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("DATABASE_PATH", BASE_DIR / "feedback.db"))

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,79}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
CATEGORIES = {"praise", "bug", "feature", "ux", "other"}
MAX_MESSAGE = 2000


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            rating INTEGER NOT NULL,
            category TEXT NOT NULL,
            message TEXT NOT NULL,
            ip TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
        """
    )
    conn.commit()
    conn.close()


init_db()


def validate(data):
    errors = {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    category = (data.get("category") or "").strip().lower()
    message = (data.get("message") or "").strip()
    try:
        rating = int(data.get("rating") or 0)
    except (TypeError, ValueError):
        rating = 0

    if not NAME_RE.match(name):
        errors["name"] = "Enter a valid name (2–80 letters)."
    if not EMAIL_RE.match(email) or len(email) > 255:
        errors["email"] = "Enter a valid email address."
    if rating < 1 or rating > 5:
        errors["rating"] = "Choose a rating from 1 to 5."
    if category not in CATEGORIES:
        errors["category"] = "Choose a category."
    if len(message) < 10:
        errors["message"] = "Please write at least 10 characters."
    elif len(message) > MAX_MESSAGE:
        errors["message"] = f"Keep feedback under {MAX_MESSAGE} characters."

    return {
        "name": name,
        "email": email,
        "rating": rating,
        "category": category,
        "message": message,
    }, errors


def save_feedback(cleaned, ip):
    init_db()
    conn = db()
    cur = conn.execute(
        """
        INSERT INTO feedback (name, email, rating, category, message, ip)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            cleaned["name"],
            cleaned["email"],
            cleaned["rating"],
            cleaned["category"],
            cleaned["message"],
            (ip or "")[:45],
        ),
    )
    conn.commit()
    fid = cur.lastrowid
    conn.close()
    return fid


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)

    return wrapper


@app.route("/")
def index():
    return render_template("index.html", max_message=MAX_MESSAGE)


@app.route("/api/feedback", methods=["POST"])
def api_feedback():
    payload = request.get_json(silent=True) or request.form.to_dict()
    cleaned, errors = validate(payload)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    try:
        fid = save_feedback(
            cleaned, request.headers.get("X-Forwarded-For", request.remote_addr)
        )
        return jsonify({"ok": True, "id": fid})
    except Exception:
        app.logger.exception("save failed")
        return jsonify(
            {"ok": False, "errors": {"form": "Could not save right now. Try again."}}
        ), 500


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("admin"))
        error = "Incorrect password."
    return render_template("admin.html", mode="login", error=error)


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))


@app.route("/admin")
@login_required
def admin():
    q = (request.args.get("q") or "").strip()
    category = (request.args.get("category") or "").strip().lower()
    sql = "SELECT id, name, email, rating, category, message, created_at FROM feedback WHERE 1=1"
    args = []
    if category in CATEGORIES:
        sql += " AND category = ?"
        args.append(category)
    if q:
        sql += " AND (name LIKE ? OR email LIKE ? OR message LIKE ?)"
        like = f"%{q}%"
        args.extend([like, like, like])
    sql += " ORDER BY datetime(created_at) DESC LIMIT 200"

    rows, total = [], 0
    try:
        init_db()
        conn = db()
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
        total = conn.execute("SELECT COUNT(*) AS c FROM feedback").fetchone()["c"]
        conn.close()
    except Exception:
        app.logger.exception("admin list failed")
        flash("Database unavailable.", "error")

    return render_template(
        "admin.html",
        mode="list",
        rows=rows,
        total=total,
        q=q,
        category=category,
        categories=sorted(CATEGORIES),
    )


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)