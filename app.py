import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from urllib.parse import quote

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
IS_RENDER = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
DB_PATH = Path(
    os.environ.get(
        "DB_PATH",
        "/tmp/suma_capital.db" if IS_RENDER else str(BASE_DIR / "suma_capital.db"),
    )
)
UPLOAD_DIR = Path(
    os.environ.get(
        "UPLOAD_DIR",
        "/tmp/uploads" if IS_RENDER else str(BASE_DIR / "static" / "uploads"),
    )
)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("COOKIE_SECURE", "1" if IS_RENDER else "0") == "1"
)

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
ADMIN_PASSWORD_PLAIN = os.environ.get("ADMIN_PASSWORD", "")

WALLETS = {
    "BTC": os.environ.get("BTC_WALLET", "").strip(),
    "ETH": os.environ.get("ETH_WALLET", "").strip(),
    "USDT": os.environ.get("USDT_WALLET", "").strip(),
}

_CRYPTO_CACHE = {"ts": 0.0, "data": None}


def db():
    if "db" not in g:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(error):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _column_exists(conn, table, column):
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def _generate_unique_referral_code(conn):
    while True:
        code = "SCV-" + secrets.token_hex(3).upper()
        exists = conn.execute(
            "SELECT 1 FROM users WHERE referral_code = ?", (code,)
        ).fetchone()
        if not exists:
            return code


def init_db():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                referral_code TEXT UNIQUE,
                referred_by INTEGER REFERENCES users(id),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                price TEXT NOT NULL DEFAULT '',
                image TEXT NOT NULL DEFAULT '',
                published INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS investments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id),
                investor_name TEXT NOT NULL,
                investor_email TEXT NOT NULL,
                asset TEXT NOT NULL,
                amount TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                tx_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS newsletter (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS site_content (
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL
            );
            """
        )

        if not _column_exists(conn, "users", "referral_code"):
            conn.execute("ALTER TABLE users ADD COLUMN referral_code TEXT")
        if not _column_exists(conn, "users", "referred_by"):
            conn.execute(
                "ALTER TABLE users ADD COLUMN referred_by INTEGER REFERENCES users(id)"
            )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)"
        )

        users_without_code = conn.execute(
            "SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''"
        ).fetchall()
        for row in users_without_code:
            conn.execute(
                "UPDATE users SET referral_code = ? WHERE id = ?",
                (_generate_unique_referral_code(conn), row["id"]),
            )

        defaults = {
            "headline": "Suma Capital Venture",
            "subheadline": "Structured growth, real-world ventures, and transparent member access.",
            "about": (
                "Suma Capital Venture connects disciplined investors with vetted "
                "opportunities across emerging markets and digital settlement rails."
            ),
            "office_lat": "12.0022",
            "office_lng": "8.5920",
            "office_label": "Suma Capital Venture — Kano Hub",
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO site_content (k, v) VALUES (?, ?)", (k, v)
            )

        count = conn.execute("SELECT COUNT(*) AS c FROM listings").fetchone()[0]
        if count == 0:
            now = datetime.now(timezone.utc).isoformat()
            sample_listings = [
                (
                    "Agri-Processing & Cold Chain Note",
                    "Short-to-medium term working capital allocation supporting regional produce storage and distribution.",
                    "$500 min",
                    "",
                    1,
                    now,
                ),
                (
                    "Clean Energy Micro-Grid tranche",
                    "Commercial solar and storage deployment backing reliable power for SMEs and clinics.",
                    "$1,000 min",
                    "",
                    1,
                    now,
                ),
                (
                    "Treasury & Liquidity Reserve",
                    "Conservative multi-asset liquidity pool designed for capital preservation and steady yield.",
                    "$250 min",
                    "",
                    1,
                    now,
                ),
            ]
            conn.executemany(
                "INSERT INTO listings (title, description, price, image, published, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                sample_listings,
            )


init_db()


def get_content():
    rows = db().execute("SELECT k, v FROM site_content").fetchall()
    return {r["k"]: r["v"] for r in rows}


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_hex(24)
        session["_csrf_token"] = token
    return token


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        token = session.get("_csrf_token")
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not token or not sent or not hmac.compare_digest(token, sent):
            abort(400, description="Invalid or missing CSRF token.")


@app.context_processor
def inject_globals():
    content = get_content()
    user = None
    if session.get("user_id"):
        user = (
            db()
            .execute(
                "SELECT id, full_name, email, referral_code, referred_by, active, created_at FROM users WHERE id = ?",
                (session["user_id"],),
            )
            .fetchone()
        )
    return {
        "csrf_token": get_csrf_token(),
        "current_user": user,
        "is_admin": bool(session.get("is_admin")),
        "site": content,
        "wallets": WALLETS,
        "now_year": datetime.now(timezone.utc).year,
    }


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please log in to access your member account.")
            return redirect(url_for("login", next=request.path))
        user = (
            db()
            .execute("SELECT active FROM users WHERE id = ?", (session["user_id"],))
            .fetchone()
        )
        if not user or not user["active"]:
            session.pop("user_id", None)
            flash("Your member account is inactive. Contact support.")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            flash("Admin authentication required.")
            return redirect(url_for("admin_login", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def fetch_crypto_prices():
    now = time.time()
    if _CRYPTO_CACHE["data"] is not None and (now - _CRYPTO_CACHE["ts"]) < 60:
        return _CRYPTO_CACHE["data"]

    fallback = {
        "bitcoin": {"usd": 94500.0, "usd_24h_change": 1.4},
        "ethereum": {"usd": 3320.0, "usd_24h_change": 0.8},
        "tether": {"usd": 1.0, "usd_24h_change": 0.01},
        "source": "fallback",
    }
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=bitcoin,ethereum,tether&vs_currencies=usd&include_24hr_change=true"
    )
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "SumaCapitalVenture/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if all(k in payload and "usd" in payload[k] for k in ("bitcoin", "ethereum", "tether")):
            result = {
                "bitcoin": payload["bitcoin"],
                "ethereum": payload["ethereum"],
                "tether": payload["tether"],
                "source": "coingecko",
            }
            _CRYPTO_CACHE["ts"] = now
            _CRYPTO_CACHE["data"] = result
            return result
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        pass

    return _CRYPTO_CACHE["data"] or fallback


@app.route("/")
def home():
    listings = (
        db()
        .execute("SELECT * FROM listings WHERE published = 1 ORDER BY id DESC")
        .fetchall()
    )
    prices = fetch_crypto_prices()
    return render_template("home.html", listings=listings, prices=prices)


@app.route("/api/crypto")
def api_crypto():
    return jsonify(fetch_crypto_prices())


@app.route("/newsletter", methods=["POST"])
def newsletter_signup():
    email = request.form.get("email", "").strip().lower()
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        flash("Please enter a valid email address.")
        return redirect(url_for("home") + "#newsletter")
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        con.execute(
            "INSERT OR IGNORE INTO newsletter (email, created_at) VALUES (?, ?)",
            (email, now),
        )
    flash("Subscribed to Suma Capital Venture updates.")
    return redirect(url_for("home") + "#newsletter")


@app.route("/register", methods=["GET", "POST"])
def register():
    ref_code = (request.values.get("ref") or "").strip().upper()
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        ref_code = request.form.get("ref_code", "").strip().upper()

        if len(full_name) < 2:
            flash("Please enter your full name.")
            return render_template("register.html", ref_code=ref_code)
        if not email or "@" not in email:
            flash("Please enter a valid email address.")
            return render_template("register.html", ref_code=ref_code)
        if len(password) < 8:
            flash("Password must be at least 8 characters.")
            return render_template("register.html", ref_code=ref_code)

        con = db()
        referrer = None
        if ref_code:
            referrer = con.execute(
                "SELECT id FROM users WHERE UPPER(referral_code) = ? AND active = 1",
                (ref_code,),
            ).fetchone()

        existing = con.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("An account with that email already exists. Please log in.")
            return redirect(url_for("login"))

        pw_hash = generate_password_hash(password)
        new_code = _generate_unique_referral_code(con)
        now = datetime.now(timezone.utc).isoformat()

        with con:
            cur = con.execute(
                """
                INSERT INTO users (full_name, email, password_hash, referral_code, referred_by, active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    full_name,
                    email,
                    pw_hash,
                    new_code,
                    referrer["id"] if referrer else None,
                    now,
                ),
            )
            session["user_id"] = cur.lastrowid

        flash("Welcome to Suma Capital Venture! Your account is ready.")
        return redirect(url_for("member_dashboard"))

    return render_template("register.html", ref_code=ref_code)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.")
            return render_template("login.html")
        if not user["active"]:
            flash("This account has been suspended.")
            return render_template("login.html")

        session["user_id"] = user["id"]
        next_url = request.args.get("next") or url_for("member_dashboard")
        if not next_url.startswith("/"):
            next_url = url_for("member_dashboard")
        flash("Logged in successfully.")
        return redirect(next_url)

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    flash("You have been logged out.")
    return redirect(url_for("home"))


@app.route("/member")
@login_required
def member_dashboard():
    con = db()
    uid = session["user_id"]
    user = con.execute(
        "SELECT id, full_name, email, referral_code, referred_by, active, created_at FROM users WHERE id = ?",
        (uid,),
    ).fetchone()

    if not user["referral_code"]:
        code = _generate_unique_referral_code(con)
        with con:
            con.execute("UPDATE users SET referral_code = ? WHERE id = ?", (code, uid))
        user = con.execute(
            "SELECT id, full_name, email, referral_code, referred_by, active, created_at FROM users WHERE id = ?",
            (uid,),
        ).fetchone()

    referrals = con.execute(
        "SELECT full_name, created_at FROM users WHERE referred_by = ? ORDER BY id DESC",
        (uid,),
    ).fetchall()

    referrer = None
    if user["referred_by"]:
        referrer = con.execute(
            "SELECT full_name, referral_code FROM users WHERE id = ?",
            (user["referred_by"],),
        ).fetchone()

    investments = con.execute(
        "SELECT * FROM investments WHERE user_id = ? OR investor_email = ? ORDER BY id DESC",
        (uid, user["email"]),
    ).fetchall()

    base_url = request.host_url.rstrip("/")
    referral_link = f"{base_url}{url_for('register')}?ref={quote(user['referral_code'])}"

    return render_template(
        "member.html",
        user=user,
        referral_link=referral_link,
        referrals=referrals,
        referral_count=len(referrals),
        referrer=referrer,
        investments=investments,
    )


@app.route("/member/profile", methods=["POST"])
@login_required
def update_profile():
    full_name = request.form.get("full_name", "").strip()
    if len(full_name) < 2:
        flash("Name must be at least 2 characters.")
        return redirect(url_for("member_dashboard"))
    with db() as con:
        con.execute(
            "UPDATE users SET full_name = ? WHERE id = ?",
            (full_name, session["user_id"]),
        )
    flash("Profile updated.")
    return redirect(url_for("member_dashboard"))


@app.route("/member/password", methods=["POST"])
@login_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    if len(new_pw) < 8:
        flash("New password must be at least 8 characters.")
        return redirect(url_for("member_dashboard"))

    con = db()
    user = con.execute(
        "SELECT password_hash FROM users WHERE id = ?", (session["user_id"],)
    ).fetchone()
    if not user or not check_password_hash(user["password_hash"], current_pw):
        flash("Current password is incorrect.")
        return redirect(url_for("member_dashboard"))

    with con:
        con.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new_pw), session["user_id"]),
        )
    flash("Password updated.")
    return redirect(url_for("member_dashboard"))


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    prices = fetch_crypto_prices()
    selected_asset = (request.values.get("asset") or "USDT").upper()
    if selected_asset not in WALLETS:
        selected_asset = "USDT"

    current_user = None
    if session.get("user_id"):
        current_user = (
            db()
            .execute(
                "SELECT id, full_name, email FROM users WHERE id = ?",
                (session["user_id"],),
            )
            .fetchone()
        )

    if request.method == "POST":
        investor_name = (
            request.form.get("investor_name", "").strip()
            or (current_user["full_name"] if current_user else "")
        )
        investor_email = (
            request.form.get("investor_email", "").strip().lower()
            or (current_user["email"] if current_user else "")
        )
        asset = request.form.get("asset", "USDT").upper()
        amount = request.form.get("amount", "").strip()
        tx_ref = request.form.get("tx_ref", "").strip()

        if asset not in WALLETS:
            flash("Please select a valid cryptocurrency (BTC, ETH, or USDT).")
            return render_template(
                "checkout.html", prices=prices, selected_asset=selected_asset
            )
        wallet_addr = WALLETS[asset]
        if not wallet_addr:
            flash(
                f"{asset} deposit address is not configured yet. Please contact support."
            )
    
