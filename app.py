import os
import sqlite3
import secrets
import hmac
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# Base paths and upload configuration
BASE = Path(__file__).resolve().parent
DATA_DIR = Path("/tmp") if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID") else BASE
DB_PATH = DATA_DIR / "suma_capital.db"
UPLOAD_DIR = BASE / "static" / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

# Crypto wallet addresses shown on the checkout page.
WALLET_ADDRESSES = {
    "Bitcoin (BTC)": os.environ.get("BTC_WALLET", "YOUR_BTC_WALLET_ADDRESS_HERE"),
    "Ethereum (ETH)": os.environ.get("ETH_WALLET", "YOUR_ETH_WALLET_ADDRESS_HERE"),
    "Tether (USDT)": os.environ.get("USDT_WALLET", "YOUR_USDT_TRC20_WALLET_ADDRESS_HERE"),
}

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "development-only-change-this-secret")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    try:
        with db() as con:
            con.execute(
                """CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    referral_code TEXT UNIQUE,
                    referred_by INTEGER,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    FOREIGN KEY (referred_by) REFERENCES users (id)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    price TEXT NOT NULL DEFAULT '',
                    image TEXT NOT NULL DEFAULT '',
                    published INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS investments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    plan_title TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    crypto TEXT NOT NULL,
                    tx_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (id)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS subscribers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    entity TEXT NOT NULL,
                    email TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS site_content (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    headline TEXT NOT NULL,
                    subheadline TEXT NOT NULL,
                    about TEXT NOT NULL
                )"""
            )
            con.execute(
                """INSERT OR IGNORE INTO site_content
                (id, headline, subheadline, about)
                VALUES (
                    1,
                    'An investment manager with purpose.',
                    'A clear, professional home for digital asset, sustainability, and crypto investments.',
                    'We are an independent manager in responsible investment, a leader in sustainability committed to environmental impact. We draw on deep experience to deploy the best sustainability and digital asset practices.'
                )"""
            )
            cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
            if "status" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"
                )
            if "referral_code" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN referral_code TEXT"
                )
            if "referred_by" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN referred_by INTEGER"
                )
            con.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)"
            )
            users_without_code = con.execute(
                "SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''"
            ).fetchall()
            for u in users_without_code:
                code = f"SCV-{secrets.token_hex(3).upper()}"
                con.execute(
                    "UPDATE users SET referral_code=? WHERE id=?",
                    (code, u["id"]),
                )
    except sqlite3.Error as exc:
        app.logger.error("Database initialization warning: %s", exc)


init_db()


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


@app.context_processor
def inject_csrf():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_posts():
    if request.method == "POST":
        supplied = request.form.get("_csrf", "")
        expected = session.get("_csrf", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400, "Invalid or expired form token. Refresh and try again.")


def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped


def member_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        with db() as con:
            user = con.execute(
                "SELECT * FROM users WHERE id=?", (session["user_id"],)
            ).fetchone()
        if not user or user["status"] != "active":
            session.pop("user_id", None)
            flash("Your account is unavailable. Please contact the site administrator.")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def get_content():
    with db() as con:
        return con.execute("SELECT * FROM site_content WHERE id=1").fetchone()


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


@app.route("/")
def home():
    with db() as con:
        listings = con.execute(
            "SELECT * FROM listings WHERE published=1 ORDER BY id DESC"
        ).fetchall()
    return render_template("home.html", content=get_content(), listings=listings)


@app.route("/subscribe", methods=["POST"])
def subscribe():
    full_name = request.form.get("full_name", "").strip()
    entity = request.form.get("entity", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not full_name or not entity or not email:
        flash("Please fill in your full name, entity, and email to subscribe.")
    else:
        with db() as con:
            con.execute(
                "INSERT INTO subscribers(full_name, entity, email, created_at) VALUES(?, ?, ?, ?)",
                (full_name, entity, email, datetime.now(timezone.utc).isoformat()),
            )
        flash("Thank you for joining our community! You are now subscribed.")
    return redirect(url_for("home") + "#community")


@app.route("/register", methods=["GET", "POST"])
def register():
    ref_code = (request.args.get("ref") or request.form.get("ref") or "").strip().upper()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 10:
            flash("Enter your name and email. Passwords must be at least 10 characters.")
            return render_template("register.html", ref_code=ref_code)
        try:
            with db() as con:
                referrer = None
                if ref_code:
                    referrer = con.execute(
                        "SELECT id FROM users WHERE UPPER(referral_code)=?",
                        (ref_code,),
                    ).fetchone()
                new_code = f"SCV-{secrets.token_hex(3).upper()}"
                con.execute(
                    """INSERT INTO users(name,email,password_hash,referral_code,referred_by,created_at)
                       VALUES(?,?,?,?,?,?)""",
                    (
                        name,
                        email,
                        generate_password_hash(password),
                        new_code,
                        referrer["id"] if referrer else None,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            flash("Account created. You can now log in.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("An account with that email already exists.")
    return render_template("register.html", ref_code=ref_code)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if (
            user
            and user["status"] == "active"
            and check_password_hash(user["password_hash"], password)
        ):
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("member_dashboard"))
        flash("Login failed. Check your details or contact the administrator.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/member")
@member_required
def member_dashboard():
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        referral_code = user["referral_code"]
        if not referral_code:
            referral_code = f"SCV-{secrets.token_hex(3).upper()}"
            con.execute("UPDATE users SET referral_code=? WHERE id=?", (referral_code, user["id"]))
            user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        referral_count = con.execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (session["user_id"],)).fetchone()[0]
        count = con.execute("SELECT COUNT(*) FROM listings WHERE published=1").fetchone()[0]
        investments = con.execute("SELECT * FROM investments WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    referral_link = url_for("register", ref=referral_code, _external=True)
    return render_template("member.html", user=user, listing_count=count, investments=investments, referral_code=referral_code, referral_link=referral_link, referral_count=referral_count)


@app.route("/member/profile", methods=["POST"])
@member_required
def update_profile():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Display name cannot be blank.")
    else:
        with db() as con:
            con.execute("UPDATE users SET name=? WHERE id=?", (name, session["user_id"]))
        flash("Profile updated.")
    return redirect(url_for("member_dashboard"))


@app.route("/member/password", methods=["POST"])
@member_required
def change_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not check_password_hash(user["password_hash"], current):
            flash("Current password is incorrect.")
        elif len(new) < 10:
            flash("New password must be at least 10 characters.")
        else:
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(new), session["user_id"]))
            flash("Password changed.")
    return redirect(url_for("member_dashboard"))


@app.route("/checkout", methods=["GET", "POST"])
@app.route("/checkout/<int:item_id>", methods=["GET", "POST"])
def checkout(item_id=None):
    p = ("Investment Plan", "Crypto Investment", "Suma Capital Venture", "$0.00")
    if item_id is not None:
        with db() as con:
            item = con.execute("SELECT title, description, price FROM listings WHERE id=? AND published=1", (item_id,)).fetchone()
        if item:
            p = (item["title"], item["description"], "Crypto Investment", item["price"] or "$0.00")

    if request.method == "POST":
        plan_title = request.form.get("plan_title", p[0]).strip() or p[0]
        amount = request.form.get("amount", p[3]).strip() or p[3]
        crypto = request.form.get("crypto", "Bitcoin (BTC)").strip()
        tx_hash = request.form.get("tx_hash", "").strip()
        user_id = session.get("user_id")
        with db() as con:
            con.execute(
                "INSERT INTO investments(user_id, plan_title, amount, crypto, tx_hash, status, created_at) VALUES(?, ?, ?, ?, ?, 'pending', ?)",
                (user_id, plan_title, amount, crypto, tx_hash, datetime.now(timezone.utc).isoformat()),
            )
        flash(f"Thank you for investing! Your {crypto} request for {plan_title} ({amount}) has been received and is pending review.")
        if user_id:
            return redirect(url_for("member_dashboard"))
        return redirect(url_for("checkout", item_id=item_id) if item_id else url_for("checkout"))

    return render_template("checkout.html", p=p, wallets=WALLET_ADDRESSES, item_id=item_id)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        expected_user = os.environ.get("ADMIN_USERNAME", "")
        expected_pass = os.environ.get("ADMIN_PASSWORD", "")
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if not expected_user or not expected_pass:
            flash("Admin credentials are not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD.")
        elif hmac.compare_digest(username, expected_user) and hmac.compare_digest(password, expected_pass):
            session.clear()
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        else:
            flash("Invalid admin credentials.")
    return render_template("admin_login.html")


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    with db() as con:
        users = con.execute("SELECT id,name,email,created_at,status FROM users ORDER BY id DESC").fetchall()
        listings = con.execute("SELECT * FROM listings ORDER BY id DESC").fetchall()
        investments = con.execute(
            "SELECT i.*, u.name AS user_name, u.email AS user_email FROM investments i LEFT JOIN users u ON i.user_id = u.id ORDER BY i.id DESC"
        ).fetchall()
        total = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active = con.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
    return render_template("admin.html", users=users, listings=listings, investments=investments, total=total, active=active, content=get_content())


@app.route("/admin/investment/<int:inv_id>/status", methods=["POST"])
@admin_required
def update_investment_status(inv_id):
    status = request.form.get("status")
    if status not in {"pending", "approved", "rejected"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE investments SET status=? WHERE id=?", (status, inv_id))
    flash("Investment request status updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing", methods=["POST"])
@admin_required
def add_listing():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    price = request.form.get("price", "").strip()
    published = 1 if request.form.get("published") else 0
    image_name = ""
    upload = request.files.get("image")
    if upload and upload.filename:
        if not allowed_file(upload.filename):
            flash("Image must be PNG, JPG, JPEG, WEBP or GIF.")
            return redirect(url_for("admin_dashboard"))
        image_name = secrets.token_hex(8) + "_" + secure_filename(upload.filename)
        upload.save(UPLOAD_DIR / image_name)
    if title and description:
        with db() as con:
            con.execute(
                "INSERT INTO listings(title,description,price,image,published,created_at) VALUES(?,?,?,?,?,?)",
                (title, description, price, image_name, published, datetime.now(timezone.utc).isoformat()),
            )
        flash("Listing added.")
    else:
        flash("Title and description are required.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_listing(item_id):
    with db() as con:
        item = con.execute("SELECT image FROM listings WHERE id=?", (item_id,)).fetchone()
        con.execute("DELETE FROM listings WHERE id=?", (item_id,))
    if item and item["image"]:
        try:
            (UPLOAD_DIR / item["image"]).unlink(missing_ok=True)
        except OSError:
            pass
    flash("Listing deleted.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/toggle", methods=["POST"])
@admin_required
def toggle_listing(item_id):
    with db() as con:
        con.execute("UPDATE listings SET published=CASE published WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (item_id,))
    flash("Listing visibility updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/content", methods=["POST"])
@admin_required
def update_content():
    headline = request.form.get("headline", "").strip()
    subheadline = request.form.get("subheadline", "").strip()
    about = request.form.get("about", "").strip()
    if headline and subheadline and about:
        with db() as con:
            con.execute("UPDATE site_content SET headline=?,subheadline=?,about=? WHERE id=1", (headline, subheadline, about))
        flash("Homepage content updated.")
    else:
        flash("All homepage content fields are required.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/<int:user_id>/status", methods=["POST"])
@admin_required
def update_user_status(user_id):
    status = request.form.get("status")
    if status not in {"active", "suspended"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))
    flash("Member status updated.")
    return redirect(url_for("admin_dashboard"))


@app.errorhandler(400)
def bad_request(

import os
import sqlite3
import secrets
import hmac
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# Base paths and upload configuration
BASE = Path(__file__).resolve().parent
DATA_DIR = Path("/tmp") if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID") else BASE
DB_PATH = DATA_DIR / "suma_capital.db"
UPLOAD_DIR = BASE / "static" / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

# Crypto wallet addresses shown on the checkout page.
WALLET_ADDRESSES = {
    "Bitcoin (BTC)": os.environ.get("BTC_WALLET", "YOUR_BTC_WALLET_ADDRESS_HERE"),
    "Ethereum (ETH)": os.environ.get("ETH_WALLET", "YOUR_ETH_WALLET_ADDRESS_HERE"),
    "Tether (USDT)": os.environ.get("USDT_WALLET", "YOUR_USDT_TRC20_WALLET_ADDRESS_HERE"),
}

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "development-only-change-this-secret")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    try:
        with db() as con:
            con.execute(
                """CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    referral_code TEXT UNIQUE,
                    referred_by INTEGER,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    FOREIGN KEY (referred_by) REFERENCES users (id)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    price TEXT NOT NULL DEFAULT '',
                    image TEXT NOT NULL DEFAULT '',
                    published INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS investments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    plan_title TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    crypto TEXT NOT NULL,
                    tx_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (id)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS subscribers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    entity TEXT NOT NULL,
                    email TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS site_content (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    headline TEXT NOT NULL,
                    subheadline TEXT NOT NULL,
                    about TEXT NOT NULL
                )"""
            )
            con.execute(
                """INSERT OR IGNORE INTO site_content
                (id, headline, subheadline, about)
                VALUES (
                    1,
                    'An investment manager with purpose.',
                    'A clear, professional home for digital asset, sustainability, and crypto investments.',
                    'We are an independent manager in responsible investment, a leader in sustainability committed to environmental impact. We draw on deep experience to deploy the best sustainability and digital asset practices.'
                )"""
            )
            cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
            if "status" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"
                )
            if "referral_code" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN referral_code TEXT"
                )
            if "referred_by" not in cols:
                con.execute(
                    "ALTER TABLE users ADD COLUMN referred_by INTEGER"
                )
            con.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)"
            )
            users_without_code = con.execute(
                "SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''"
            ).fetchall()
            for u in users_without_code:
                code = f"SCV-{secrets.token_hex(3).upper()}"
                con.execute(
                    "UPDATE users SET referral_code=? WHERE id=?",
                    (code, u["id"]),
                )
    except sqlite3.Error as exc:
        app.logger.error("Database initialization warning: %s", exc)


init_db()


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


@app.context_processor
def inject_csrf():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_posts():
    if request.method == "POST":
        supplied = request.form.get("_csrf", "")
        expected = session.get("_csrf", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400, "Invalid or expired form token. Refresh and try again.")


def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped


def member_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        with db() as con:
            user = con.execute(
                "SELECT * FROM users WHERE id=?", (session["user_id"],)
            ).fetchone()
        if not user or user["status"] != "active":
            session.pop("user_id", None)
            flash("Your account is unavailable. Please contact the site administrator.")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def get_content():
    with db() as con:
        return con.execute("SELECT * FROM site_content WHERE id=1").fetchone()


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


@app.route("/")
def home():
    with db() as con:
        listings = con.execute(
            "SELECT * FROM listings WHERE published=1 ORDER BY id DESC"
        ).fetchall()
    return render_template("home.html", content=get_content(), listings=listings)


@app.route("/subscribe", methods=["POST"])
def subscribe():
    full_name = request.form.get("full_name", "").strip()
    entity = request.form.get("entity", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not full_name or not entity or not email:
        flash("Please fill in your full name, entity, and email to subscribe.")
    else:
        with db() as con:
            con.execute(
                "INSERT INTO subscribers(full_name, entity, email, created_at) VALUES(?, ?, ?, ?)",
                (full_name, entity, email, datetime.now(timezone.utc).isoformat()),
            )
        flash("Thank you for joining our community! You are now subscribed.")
    return redirect(url_for("home") + "#community")


@app.route("/register", methods=["GET", "POST"])
def register():
    ref_code = (request.args.get("ref") or request.form.get("ref") or "").strip().upper()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 10:
            flash("Enter your name and email. Passwords must be at least 10 characters.")
            return render_template("register.html", ref_code=ref_code)
        try:
            with db() as con:
                referrer = None
                if ref_code:
                    referrer = con.execute(
                        "SELECT id FROM users WHERE UPPER(referral_code)=?",
                        (ref_code,),
                    ).fetchone()
                new_code = f"SCV-{secrets.token_hex(3).upper()}"
                con.execute(
                    """INSERT INTO users(name,email,password_hash,referral_code,referred_by,created_at)
                       VALUES(?,?,?,?,?,?)""",
                    (
                        name,
                        email,
                        generate_password_hash(password),
                        new_code,
                        referrer["id"] if referrer else None,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            flash("Account created. You can now log in.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("An account with that email already exists.")
    return render_template("register.html", ref_code=ref_code)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if (
            user
            and user["status"] == "active"
            and check_password_hash(user["password_hash"], password)
        ):
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("member_dashboard"))
        flash("Login failed. Check your details or contact the administrator.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/member")
@member_required
def member_dashboard():
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        referral_code = user["referral_code"]
        if not referral_code:
            referral_code = f"SCV-{secrets.token_hex(3).upper()}"
            con.execute("UPDATE users SET referral_code=? WHERE id=?", (referral_code, user["id"]))
            user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        referral_count = con.execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (session["user_id"],)).fetchone()[0]
        count = con.execute("SELECT COUNT(*) FROM listings WHERE published=1").fetchone()[0]
        investments = con.execute("SELECT * FROM investments WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    referral_link = url_for("register", ref=referral_code, _external=True)
    return render_template("member.html", user=user, listing_count=count, investments=investments, referral_code=referral_code, referral_link=referral_link, referral_count=referral_count)


@app.route("/member/profile", methods=["POST"])
@member_required
def update_profile():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Display name cannot be blank.")
    else:
        with db() as con:
            con.execute("UPDATE users SET name=? WHERE id=?", (name, session["user_id"]))
        flash("Profile updated.")
    return redirect(url_for("member_dashboard"))


@app.route("/member/password", methods=["POST"])
@member_required
def change_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not check_password_hash(user["password_hash"], current):
            flash("Current password is incorrect.")
        elif len(new) < 10:
            flash("New password must be at least 10 characters.")
        else:
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(new), session["user_id"]))
            flash("Password changed.")
    return redirect(url_for("member_dashboard"))


@app.route("/checkout", methods=["GET", "POST"])
@app.route("/checkout/<int:item_id>", methods=["GET", "POST"])
def checkout(item_id=None):
    p = ("Investment Plan", "Crypto Investment", "Suma Capital Venture", "$0.00")
    if item_id is not None:
        with db() as con:
            item = con.execute("SELECT title, description, price FROM listings WHERE id=? AND published=1", (item_id,)).fetchone()
        if item:
            p = (item["title"], item["description"], "Crypto Investment", item["price"] or "$0.00")

    if request.method == "POST":
        plan_title = request.form.get("plan_title", p[0]).strip() or p[0]
        amount = request.form.get("amount", p[3]).strip() or p[3]
        crypto = request.form.get("crypto", "Bitcoin (BTC)").strip()
        tx_hash = request.form.get("tx_hash", "").strip()
        user_id = session.get("user_id")
        with db() as con:
            con.execute(
                "INSERT INTO investments(user_id, plan_title, amount, crypto, tx_hash, status, created_at) VALUES(?, ?, ?, ?, ?, 'pending', ?)",
                (user_id, plan_title, amount, crypto, tx_hash, datetime.now(timezone.utc).isoformat()),
            )
        flash(f"Thank you for investing! Your {crypto} request for {plan_title} ({amount}) has been received and is pending review.")
        if user_id:
            return redirect(url_for("member_dashboard"))
        return redirect(url_for("checkout", item_id=item_id) if item_id else url_for("checkout"))

    return render_template("checkout.html", p=p, wallets=WALLET_ADDRESSES, item_id=item_id)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        expected_user = os.environ.get("ADMIN_USERNAME", "")
        expected_pass = os.environ.get("ADMIN_PASSWORD", "")
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if not expected_user or not expected_pass:
            flash("Admin credentials are not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD.")
        elif hmac.compare_digest(username, expected_user) and hmac.compare_digest(password, expected_pass):
            session.clear()
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        else:
            flash("Invalid admin credentials.")
    return render_template("admin_login.html")


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    with db() as con:
        users = con.execute("SELECT id,name,email,created_at,status FROM users ORDER BY id DESC").fetchall()
        listings = con.execute("SELECT * FROM listings ORDER BY id DESC").fetchall()
        investments = con.execute(
            "SELECT i.*, u.name AS user_name, u.email AS user_email FROM investments i LEFT JOIN users u ON i.user_id = u.id ORDER BY i.id DESC"
        ).fetchall()
        total = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active = con.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
    return render_template("admin.html", users=users, listings=listings, investments=investments, total=total, active=active, content=get_content())


@app.route("/admin/investment/<int:inv_id>/status", methods=["POST"])
@admin_required
def update_investment_status(inv_id):
    status = request.form.get("status")
    if status not in {"pending", "approved", "rejected"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE investments SET status=? WHERE id=?", (status, inv_id))
    flash("Investment request status updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing", methods=["POST"])
@admin_required
def add_listing():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    price = request.form.get("price", "").strip()
    published = 1 if request.form.get("published") else 0
    image_name = ""
    upload = request.files.get("image")
    if upload and upload.filename:
        if not allowed_file(upload.filename):
            flash("Image must be PNG, JPG, JPEG, WEBP or GIF.")
            return redirect(url_for("admin_dashboard"))
        image_name = secrets.token_hex(8) + "_" + secure_filename(upload.filename)
        upload.save(UPLOAD_DIR / image_name)
    if title and description:
        with db() as con:
            con.execute(
                "INSERT INTO listings(title,description,price,image,published,created_at) VALUES(?,?,?,?,?,?)",
                (title, description, price, image_name, published, datetime.now(timezone.utc).isoformat()),
            )
        flash("Listing added.")
    else:
        flash("Title and description are required.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_listing(item_id):
    with db() as con:
        item = con.execute("SELECT image FROM listings WHERE id=?", (item_id,)).fetchone()
        con.execute("DELETE FROM listings WHERE id=?", (item_id,))
    if item and item["image"]:
        try:
            (UPLOAD_DIR / item["image"]).unlink(missing_ok=True)
        except OSError:
            pass
    flash("Listing deleted.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/toggle", methods=["POST"])
@admin_required
def toggle_listing(item_id):
    with db() as con:
        con.execute("UPDATE listings SET published=CASE published WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (item_id,))
    flash("Listing visibility updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/content", methods=["POST"])
@admin_required
def update_content():
    headline = request.form.get("headline", "").strip()
    subheadline = request.form.get("subheadline", "").strip()
    about = request.form.get("about", "").strip()
    if headline and subheadline and about:
        with db() as con:
            con.execute("UPDATE site_content SET headline=?,subheadline=?,about=? WHERE id=1", (headline, subheadline, about))
        flash("Homepage content updated.")
    else:
        flash("All homepage content fields are required.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/<int:user_id>/status", methods=["POST"])
@admin_required
def update_user_status(user_id):
    status = request.form.get("status")
    if status not in {"active", "suspended"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))
    flash("Member status updated.")
    return redirect(url_for("admin_dashboard"))


@app.errorhandler(400)
def bad_request(
