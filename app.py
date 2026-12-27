import os
import re
import json
import sqlite3
import secrets
import hmac
import socket
import smtplib
import urllib.request
import urllib.error
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
from functools import wraps
from pathlib import Path

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    psycopg2 = None

from flask import (
    Flask,
    render_template,
    render_template_string,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
)
from markupsafe import escape
from werkzeug.security import generate_password_hash, check_password_hash

# Base paths and upload configuration
BASE = Path(__file__).resolve().parent
DATA_DIR = Path("/tmp") if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID") else BASE
DB_PATH = DATA_DIR / "suma_capital.db"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_POSTGRES = bool(DATABASE_URL)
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


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_content():
    with db() as con:
        return con.execute("SELECT * FROM site_content WHERE id=1").fetchone()


class _DbCursorWrapper:
    """Normalizes SQLite-style '?' placeholders and cursor methods for PostgreSQL."""

    def __init__(self, cursor, is_postgres=False):
        self._cursor = cursor
        self._is_postgres = is_postgres

    def _adapt_sql(self, sql):
        if not self._is_postgres:
            return sql
        adapted = sql.replace("?", "%s")
        adapted = re.sub(
            r"\bINSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            adapted,
            flags=re.IGNORECASE,
        )
        if re.match(r"^\s*INSERT\s+INTO\b", adapted, flags=re.IGNORECASE) and not re.search(
            r"\bON\s+CONFLICT\b", adapted, flags=re.IGNORECASE
        ):
            if re.search(r"\bINTO\s+site_content\b", adapted, flags=re.IGNORECASE):
                adapted = adapted.rstrip().rstrip(";") + " ON CONFLICT (id) DO NOTHING"
            elif re.search(r"\bINTO\s+users\b", adapted, flags=re.IGNORECASE):
                adapted = adapted.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        return adapted

    def execute(self, sql, params=()):
        self._cursor.execute(self._adapt_sql(sql), params)
        return self

    def executemany(self, sql, seq_of_params):
        self._cursor.executemany(self._adapt_sql(sql), seq_of_params)
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _DbConnectionWrapper:
    """Provides a consistent context-managed connection interface for SQLite and PostgreSQL."""

    def __init__(self, raw_conn, is_postgres=False):
        self._conn = raw_conn
        self._is_postgres = is_postgres

    def cursor(self):
        if self._is_postgres:
            cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            return _DbCursorWrapper(cur, is_postgres=True)
        return _DbCursorWrapper(self._conn.cursor(), is_postgres=False)

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self.cursor().executemany(sql, seq_of_params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()
        return False

    def __getattr__(self, name):
        return getattr(self._conn, name)


def member_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped


def admin_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


def db():
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if db_url:
        if psycopg2 is None:
            raise RuntimeError(
                "DATABASE_URL is set, but psycopg2 is not installed. Add psycopg2-binary to requirements.txt."
            )
        pg_conn = psycopg2.connect(db_url)
        return _DbConnectionWrapper(pg_conn, is_postgres=True)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return _DbConnectionWrapper(conn, is_postgres=False)


def _get_table_columns(con, table_name, is_postgres=False):
    if is_postgres:
        rows = con.execute(
            """SELECT column_name AS name
               FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = ?""",
            (table_name,),
        ).fetchall()
        return {r["name"] for r in rows}
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table_name})")}


def init_db():
    is_pg = bool(os.environ.get("DATABASE_URL", "").strip())
    pk_sql = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    try:
        with db() as con:
            con.execute(
                f"""CREATE TABLE IF NOT EXISTS users (
                    id {pk_sql},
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
                f"""CREATE TABLE IF NOT EXISTS listings (
                    id {pk_sql},
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    price TEXT NOT NULL DEFAULT '',
                    image TEXT NOT NULL DEFAULT '',
                    published INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )"""
            )
            con.execute(
                f"""CREATE TABLE IF NOT EXISTS investments (
                    id {pk_sql},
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
                f"""CREATE TABLE IF NOT EXISTS withdrawals (
                    id {pk_sql},
                    user_id INTEGER NOT NULL,
                    asset TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    destination_address TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (id)
                )"""
            )
            con.execute(
                f"""CREATE TABLE IF NOT EXISTS subscribers (
                    id {pk_sql},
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
                    about TEXT NOT NULL,
                    services_eyebrow TEXT NOT NULL DEFAULT 'Explore',
                    services_heading TEXT NOT NULL DEFAULT 'Services & investment plans',
                    services_subtext TEXT NOT NULL DEFAULT 'Browse our published investment plans and services below.',
                    plans_intro TEXT NOT NULL DEFAULT 'Browse our published investment plans and services below.',
                    plan_badge TEXT NOT NULL DEFAULT 'SUMA ALLOCATION',
                    plan_cta TEXT NOT NULL DEFAULT 'Invest →'
                )"""
            )
            con.execute(
                """INSERT OR IGNORE INTO site_content
                (id, headline, subheadline, about, services_eyebrow, services_heading, services_subtext, plans_intro, plan_badge, plan_cta)
                VALUES (
                    1,
                    'An investment manager with purpose.',
                    'A clear, professional home for digital asset, sustainability, and crypto investments.',
                    'We are an independent manager in responsible investment, a leader in sustainability committed to environmental impact. We draw on deep experience to deploy the best sustainability and digital asset practices.',
                    'Explore',
                    'Services & investment plans',
                    'Browse our published investment plans and services below.',
                    'Browse our published investment plans and services below.',
                    'SUMA ALLOCATION',
                    'Invest →'
                )"""
            )
            sc_cols = _get_table_columns(con, "site_content", is_postgres=is_pg)
            extra_sc_cols = {
                "services_eyebrow": "TEXT NOT NULL DEFAULT 'Explore'",
                "services_heading": "TEXT NOT NULL DEFAULT 'Services & investment plans'",
                "services_subtext": "TEXT NOT NULL DEFAULT 'Browse our published investment plans and services below.'",
                "plans_intro": "TEXT NOT NULL DEFAULT 'Browse our published investment plans and services below.'",
                "plan_badge": "TEXT NOT NULL DEFAULT 'SUMA ALLOCATION'",
                "plan_cta": "TEXT NOT NULL DEFAULT 'Invest →'",
            }
            for col_name, col_def in extra_sc_cols.items():
                if col_name not in sc_cols:
                    con.execute(f"ALTER TABLE site_content ADD COLUMN {col_name} {col_def}")

            cols = _get_table_columns(con, "users", is_postgres=is_pg)
            if "status" not in cols:
                con.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
            if "referral_code" not in cols:
                con.execute("ALTER TABLE users ADD COLUMN referral_code TEXT")
            if "referred_by" not in cols:
                con.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER")

            con.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)"
            )
            users_without_code = con.execute(
                "SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''"
            ).fetchall()
            for u in users_without_code:
                code = f"SCV-{secrets.token_hex(3).upper()}"
                con.execute("UPDATE users SET referral_code=? WHERE id=?", (code, u["id"]))

            count_row = con.execute("SELECT COUNT(*) AS cnt FROM listings").fetchone()
            existing_listings = count_row["cnt"] if isinstance(count_row, dict) else count_row[0]
            if existing_listings == 0:
                now = datetime.now(timezone.utc).isoformat()
                default_plans = [
                    ("SC Foundation", "Entry-level allocation designed for short-term compounding and liquidity. Duration: 7 days.", "$100–$999", "", 1, now),
                    ("SC Growth", "Balanced growth plan for expanding digital asset portfolios. Duration: 14 days.", "$1,000–$9,999", "", 1, now),
                    ("SC Premium", "High-priority portfolio allocation with dedicated support. Duration: 30 days.", "$10,000–$19,999", "", 1, now),
                    ("SC Real Estate – Select", "Long-term property-backed investment tranche. Duration: 1 year.", "$20,000–$49,999", "", 1, now),
                    ("SC Real Estate – Elite", "Institutional-grade real estate allocation with priority reporting. Duration: 1 year.", "$50,000–$100,000", "", 1, now),
                ]
                con.executemany(
                    "INSERT INTO listings(title, description, price, image, published, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                    default_plans,
                )
    except Exception as exc:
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
            flash("Your session expired or the form was out of date. Please try again.")
            if request.endpoint == "admin_login":
                return redirect(url_for("admin_login"))
            if request.endpoint in ("login", "register"):
                return redirect(url_for(request.endpoint))
            if request.referrer:
                return redirect(request.referrer)
            return redirect(url_for("login"))


def _resolve_ipv4_host(host, port):
    """Resolve hostname to an IPv4 address when available to avoid unreachable IPv6 routes."""
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if infos:
            return infos[0][4][0]
    except Exception:
        pass
    return host


def _send_via_resend(to_email, subject, body):
    """Send an email over HTTPS (port 443) using Resend's API when RESEND_API_KEY is configured."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        app.logger.warning("Resend skipped for %s: RESEND_API_KEY is not set in environment.", to_email)
        return False

    sender_email = os.environ.get("RESEND_FROM", "onboarding@resend.dev").strip()
    payload = {
        "from": f"Suma Capital Venture <{sender_email}>",
        "to": [to_email],
        "subject": subject,
        "text": body,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "SumaCapitalVenture/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status_code = resp.getcode()
            resp_body = resp.read().decode("utf-8", errors="replace")
            if 200 <= status_code < 300:
                app.logger.info("Email sent via Resend to %s (%s) [response: %s]", to_email, subject, resp_body)
                return True
            app.logger.warning("Resend returned status %s for %s: %s", status_code, to_email, resp_body)
            return False
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="replace")
        app.logger.error("Resend HTTP error %s for %s: %s", exc.code, to_email, err_detail)
        return False
    except Exception as exc:
        app.logger.error("Resend request failed for %s: %s", to_email, exc)
        return False


def _send_via_brevo(to_email, subject, body):
    """Send an email over HTTPS (port 443) using Brevo's API when BREVO_API_KEY is configured."""
    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    if not api_key:
        return False

    sender_email = (
        os.environ.get("BREVO_FROM", "").strip()
        or os.environ.get("SMTP_USER", "").strip()
        or "sumacapitalventure@gmail.com"
    )
    payload = {
        "sender": {"name": "Suma Capital Venture", "email": sender_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": body,
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "SumaCapitalVenture/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status_code = resp.getcode()
            resp_body = resp.read().decode("utf-8", errors="replace")
            if 200 <= status_code < 300:
                app.logger.info("Email sent via Brevo to %s (%s) [response: %s]", to_email, subject, resp_body)
                return True
            app.logger.warning("Brevo returned status %s for %s: %s", status_code, to_email, resp_body)
            return False
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="replace")
        app.logger.error("Brevo HTTP error %s for %s: %s", exc.code, to_email, err_detail)
        return False
    except Exception as exc:
        app.logger.error("Brevo request failed for %s: %s", to_email, exc)
        return False


def send_email_notification(to_email, subject, body):
    """Send a transactional email via Brevo or Resend API first, falling back to SMTP if needed."""
    if not to_email:
        app.logger.warning("Email skipped: missing recipient email for subject '%s'", subject)
        return False

    if _send_via_brevo(to_email, subject, body):
        return True

    if _send_via_resend(to_email, subject, body):
        return True

    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    try:
        smtp_port = int(os.environ.get("SMTP_PORT", "587").strip())
    except ValueError:
        smtp_port = 587
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").replace(" ", "").strip()
    sender = os.environ.get("SMTP_FROM", smtp_user).strip()

    if not smtp_user or not smtp_pass:
        app.logger.warning("Email skipped (RESEND_API_KEY / SMTP credentials missing): %s -> %s", subject, to_email)
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Suma Capital Venture <{sender}>"
    msg["To"] = to_email
    msg.set_content(body)

    candidate_ports = [smtp_port]
    for fallback_port in (587, 465):
        if fallback_port not in candidate_ports:
            candidate_ports.append(fallback_port)

    last_error = None
    for port in candidate_ports:
        connect_host = _resolve_ipv4_host(smtp_host, port)
        try:
            if port == 465:
                with smtplib.SMTP_SSL(connect_host, port, timeout=15) as server:
                    server.ehlo(smtp_host)
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(connect_host, port, timeout=15) as server:
                    server.ehlo(smtp_host)
                    server.starttls()
                    server.ehlo(smtp_host)
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)

            app.logger.info("Email sent successfully to %s via port %s (%s)", to_email, port, subject)
            return True
        except Exception as exc:
            last_error = exc
            app.logger.warning("SMTP attempt on port %s (%s) failed for %s: %s", port, connect_host, to_email, exc)

    app.logger.error("Failed to send email to %s: %s", to_email, last_error)
    return False


def extract_duration_days(text):
    lower = (text or "").lower()
    if "7 days" in lower or "7-day" in lower or "foundation" in lower:
        return 7
    if "14 days" in lower or "14-day" in lower or "growth" in lower:
        return 14
    if "30 days" in lower or "30-day" in lower or "premium" in lower:
        return 30
    if "1 year" in lower or "365 days" in lower or "real estate" in lower:
        return 365
    return 30


def extract_plan_roi(text):
    lower = (text or "").lower()
    if "foundation" in lower or "7 days" in lower:
        return "10% Profit (7 days)"
    if "growth" in lower or "14 days" in lower:
        return "10% Profit (14 days)"
    if "premium" in lower or "30 days" in lower:
        return "10% Profit (30 days)"
    if "elite" in lower or "select" in lower or "real estate" in lower:
        return "10% Monthly Profit (1 year)"
    return "10% Profit"


def parse_amount(raw_amount):
    """Safely parse currency strings like '$1,500.50' or '500' into a float."""
    if raw_amount is None:
        return 0.0
    text = str(raw_amount).replace(",", "").strip()
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return 0.0
    try:
        return float(match.group(0))
    except ValueError:
        return 0.0


def get_member_totals(con, user_id):
    """Compute live totals from approved investments and approved withdrawals."""
    approved_invs = con.execute(
        "SELECT amount FROM investments WHERE user_id=? AND LOWER(status)='approved'",
        (user_id,),
    ).fetchall()
    approved_wds = con.execute(
        "SELECT amount FROM withdrawals WHERE user_id=? AND LOWER(status)='approved'",
        (user_id,),
    ).fetchall()

    total_invested = round(sum(parse_amount(r["amount"]) for r in approved_invs), 2)
    total_withdrawn = round(sum(parse_amount(r["amount"]) for r in approved_wds), 2)
    total_balance = round(max(0.0, total_invested - total_withdrawn), 2)
    return total_invested, total_withdrawn, total_balance


@app.route("/")
def home():
    with db() as con:
        listings = con.execute("SELECT * FROM listings WHERE published=1 ORDER BY id ASC").fetchall()
    return render_template("home.html", content=get_content(), listings=listings)


@app.route("/plans", endpoint="plans")
@app.route("/plans-list", endpoint="plans_page")
def plans():
    with db() as con:
        listings = con.execute(
            "SELECT * FROM listings WHERE published=1 AND TRIM(COALESCE(price, '')) <> '' ORDER BY id ASC"
        ).fetchall()
    site_cfg = get_content()
    plans_intro = escape(site_cfg["plans_intro"] if site_cfg and site_cfg["plans_intro"] else "Browse our published investment plans and services below.")
    plan_badge = escape(site_cfg["plan_badge"] if site_cfg and site_cfg["plan_badge"] else "SUMA ALLOCATION")
    plan_cta = escape(site_cfg["plan_cta"] if site_cfg and site_cfg["plan_cta"] else "Invest →")

    cards = []
    for item in listings:
        item_text = f"{item['title']} {item['description']}"
        roi_label = escape(extract_plan_roi(item_text))
        title = escape(item["title"])
        description = escape(item["description"])
        price_range = escape(item["price"] or "$100–$999")
        invest_url = url_for("checkout", item_id=item["id"])

        cards.append(
            f"""
            <article style="background:linear-gradient(160deg,rgba(10,52,37,0.96),rgba(7,36,26,0.97));color:#f3faf6;border:1px solid rgba(245,198,66,0.45);border-radius:16px;padding:24px;margin-bottom:8px;box-shadow:0 14px 28px rgba(0,0,0,0.28);display:flex;flex-direction:column;gap:14px;">
              <div>
                <span style="display:inline-block;padding:5px 12px;border-radius:999px;background:rgba(245,198,66,0.16);border:1px solid rgba(245,198,66,0.45);color:#fde68a;font-size:0.75rem;font-weight:800;letter-spacing:0.6px;text-transform:uppercase;">{plan_badge}</span>
              </div>
              <h2 style="margin:0;color:#ffffff;font-size:1.35rem;font-weight:800;">{title}</h2>
              <p style="margin:0;color:#b7d8c8;font-size:0.98rem;line-height:1.55;">{description}</p>
              <div style="font-weight:800;color:#f5c642;font-size:0.95rem;">Est. Profit: {roi_label}</div>
              <div style="padding:14px 16px;border-radius:10px;border:1px solid rgba(245,198,66,0.38);background:rgba(4,24,17,0.88);color:#fde68a;font-weight:800;font-size:1.15rem;text-align:center;">{price_range}</div>
              <div style="margin-top:6px;">
                <a href="{invest_url}" style="display:block;width:100%;text-align:center;padding:13px 18px;border-radius:10px;background:linear-gradient(135deg,#f5c642 0%,#d9a520 100%);color:#06281c;font-weight:900;font-size:1rem;letter-spacing:0.3px;text-decoration:none;box-shadow:0 8px 18px rgba(0,0,0,0.3);">{plan_cta}</a>
              </div>
            </article>
            """
        )

    if not cards:
        cards_html = '<div style="padding:24px;border-radius:14px;background:rgba(10,52,37,0.8);border:1px solid rgba(245,198,66,0.3);color:#b7d8c8;">No investment plans are currently published.</div>'
    else:
        cards_html = "".join(cards)

    template_src = (
        '{% extends "base.html" %}'
        '{% block title %}Plans | Suma Capital Venture{% endblock %}'
        '{% block content %}'
        f'<p style="margin:0 0 22px;color:#fde68a;font-size:1.05rem;font-weight:600;">{plans_intro}</p>'
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:26px;">'
        + cards_html
        + "</div>"
        "{% endblock %}"
    )
    return render_template_string(template_src)


@app.route("/subscribe", methods=["POST"])
def subscribe():
    full_name = request.form.get("full_name", "").strip()
    entity = request.form.get("entity", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not full_name or not entity or not email:
        flash("Please complete your name, entity/role, and email address.")
        return redirect(url_for("home") + "#community")
    with db() as con:
        con.execute(
            "INSERT INTO subscribers(full_name, entity, email, created_at) VALUES(?, ?, ?, ?)",
            (full_name, entity, email, datetime.now(timezone.utc).isoformat()),
        )
    flash("Thank you for subscribing to Suma Capital Venture updates.")
    return redirect(url_for("home") + "#community")


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


@app.route("/risk-disclosure")
def risk_disclosure():
    return render_template("risk_disclosure.html")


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
        except Exception as exc:
            is_unique_violation = isinstance(exc, sqlite3.IntegrityError) or (
                psycopg2 is not None and isinstance(exc, psycopg2.IntegrityError)
            )
            if is_unique_violation:
                flash("An account with that email already exists.")
            else:
                app.logger.error("Registration error: %s", exc)
                flash("Could not complete registration. Please try again.")
    return render_template("register.html", ref_code=ref_code)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if user and user["status"] == "active" and check_password_hash(user["password_hash"], password):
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
        if not user:
            session.clear()
            flash("Your session expired or account was not found. Please log in again.")
            return redirect(url_for("login"))
        referral_code = user["referral_code"]
        if not referral_code:
            referral_code = f"SCV-{secrets.token_hex(3).upper()}"
            con.execute("UPDATE users SET referral_code=? WHERE id=?", (referral_code, user["id"]))
            user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        ref_row = con.execute("SELECT COUNT(*) AS cnt FROM users WHERE referred_by=?", (session["user_id"],)).fetchone()
        referral_count = ref_row["cnt"] if isinstance(ref_row, dict) else ref_row[0]
        cnt_row = con.execute("SELECT COUNT(*) AS cnt FROM listings WHERE published=1").fetchone()
        count = cnt_row["cnt"] if isinstance(cnt_row, dict) else cnt_row[0]
        raw_investments = con.execute("SELECT * FROM investments WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
        withdrawals = con.execute("SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
        total_invested, total_withdrawn, total_balance = get_member_totals(con, session["user_id"])

    investment_rows = []
    approved_investment_count = 0
    for inv in raw_investments:
        if (inv["status"] or "").lower() == "approved":
            approved_investment_count += 1
        days = extract_duration_days(inv["plan_title"])
        try:
            created_dt = datetime.fromisoformat(inv["created_at"])
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            created_dt = datetime.now(timezone.utc)
        maturity_dt = created_dt + timedelta(days=days)
        now_dt = datetime.now(timezone.utc)
        remaining_days = max(0, (maturity_dt.date() - now_dt.date()).days)
        investment_rows.append({
            "inv": inv,
            "duration_days": days,
            "maturity_date": maturity_dt.strftime("%Y-%m-%d"),
            "remaining_days": remaining_days,
        })

    referral_link = url_for("register", ref=referral_code, _external=True)
    return render_template(
        "member.html",
        user=user,
        listing_count=count,
        investments=raw_investments,
        approved_investment_count=approved_investment_count,
        investment_rows=investment_rows,
        withdrawals=withdrawals,
        referral_code=referral_code,
        referral_link=referral_link,
        referral_count=referral_count,
        total_invested=total_invested,
        total_withdrawn=total_withdrawn,
        total_balance=total_balance,
    )


@app.route("/member/withdraw", methods=["POST"])
@member_required
def request_withdrawal():
    asset = request.form.get("asset", "USDT").strip()
    amount = request.form.get("amount", "").strip()
    destination = request.form.get("destination_address", "").strip()
    if not amount or not destination:
        flash("Please provide both the withdrawal amount and destination wallet address.")
        return redirect(url_for("member_dashboard"))

    requested_val = parse_amount(amount)
    if requested_val <= 0:
        flash("Please enter a valid withdrawal amount greater than $0.00.")
        return redirect(url_for("member_dashboard"))

    with db() as con:
        _, _, total_balance = get_member_totals(con, session["user_id"])
        if requested_val > total_balance:
            flash(
                f"Insufficient balance. You requested ${requested_val:,.2f}, "
                f"but your available total balance is ${total_balance:,.2f}."
            )
            return redirect(url_for("member_dashboard"))

        con.execute(
            "INSERT INTO withdrawals(user_id, asset, amount, destination_address, status, created_at) VALUES(?, ?, ?, ?, 'pending', ?)",
            (session["user_id"], asset, amount, destination, datetime.now(timezone.utc).isoformat()),
        )
    flash("Withdrawal request submitted and is pending admin review.")
    return redirect(url_for("member_dashboard"))


@app.route("/checkout", methods=["GET", "POST"])
@app.route("/checkout/<int:item_id>", methods=["GET", "POST"])
def checkout(item_id=None):
    if not session.get("user_id"):
        flash("Please log in or register for an account before investing.")
        return redirect(url_for("login"))

    p = ("Investment Plan", "Crypto Investment", "Suma Capital Venture", "$0.00")
    duration_days = 30
    if item_id is not None:
        with db() as con:
            item = con.execute("SELECT title, description, price FROM listings WHERE id=? AND published=1", (item_id,)).fetchone()
        if item:
            p = (item["title"], item["description"], "Crypto Investment", item["price"] or "$0.00")
            duration_days = extract_duration_days(f"{item['title']} {item['description']}")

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

    return render_template("checkout.html", p=p, wallets=WALLET_ADDRESSES, item_id=item_id, duration_days=duration_days)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        expected_user = os.environ.get("ADMIN_USERNAME", "").strip()
        expected_pass = os.environ.get("ADMIN_PASSWORD", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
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
        listings = con.execute("SELECT * FROM listings ORDER BY id ASC").fetchall()
        investments = con.execute(
            "SELECT i.*, u.name AS user_name, u.email AS user_email FROM investments i LEFT JOIN users u ON i.user_id = u.id ORDER BY i.id DESC"
        ).fetchall()
        withdrawals = con.execute(
            "SELECT w.*, u.name AS user_name, u.email AS user_email FROM withdrawals w LEFT JOIN users u ON w.user_id = u.id ORDER BY w.id DESC"
        ).fetchall()
        tot_row = con.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        total = tot_row["cnt"] if isinstance(tot_row, dict) else tot_row[0]
        act_row = con.execute("SELECT COUNT(*) AS cnt FROM users WHERE status='active'").fetchone()
        active = act_row["cnt"] if isinstance(act_row, dict) else act_row[0]
    return render_template(
        "admin.html",
        users=users,
        listings=listings,
        investments=investments,
        withdrawals=withdrawals,
        total=total,
        active=active,
        content=get_content(),
    )


@app.route("/admin/withdrawal/<int:wd_id>/status", methods=["POST"])
@admin_required
def update_withdrawal_status(wd_id):
    status = request.form.get("status")
    if status not in {"pending", "approved", "rejected"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE withdrawals SET status=? WHERE id=?", (status, wd_id))
        row = con.execute(
            """SELECT w.asset, w.amount, w.destination_address, u.name, u.email
               FROM withdrawals w
               LEFT JOIN users u ON w.user_id = u.id
               WHERE w.id=?""",
            (wd_id,),
        ).fetchone()
    if status == "approved" and row and row["email"]:
        member_name = row["name"] or "Member"
        send_email_notification(
            row["email"],
            "Withdrawal Approved — Suma Capital Venture",
            (
                f"Hello {member_name},\n\n"
                f"Your withdrawal request of {row['amount']} ({row['asset']}) "
                f"to wallet {row['destination_address']} has been APPROVED.\n\n"
                "You can view your updated status anytime in your member dashboard.\n\n"
                "Best regards,\nSuma Capital Venture"
            ),
        )
    flash("Withdrawal request status updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/investment/<int:inv_id>/status", methods=["POST"])
@admin_required
def update_investment_status(inv_id):
    status = request.form.get("status")
    if status not in {"pending", "approved", "rejected"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE investments SET status=? WHERE id=?", (status, inv_id))
        row = con.execute(
            """SELECT i.plan_title, i.amount, i.crypto, u.name, u.email
               FROM investments i
               LEFT JOIN users u ON i.user_id = u.id
               WHERE i.id=?""",
            (inv_id,),
        ).fetchone()
    if status == "approved" and row and row["email"]:
        member_name = row["name"] or "Member"
        send_email_notification(
            row["email"],
            "Deposit Approved — Suma Capital Venture",
            (
                f"Hello {member_name},\n\n"
                f"Your deposit/investment of {row['amount']} ({row['crypto']}) "
                f"for the {row['plan_title']} plan has been APPROVED.\n\n"
                "Your active investment is now visible in your member dashboard.\n\n"
                "Best regards,\nSuma Capital Venture"
            ),
        )
    flash("Investment request status updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/investment/<int:inv_id>/edit", methods=["POST"])
@admin_required
def edit_investment_amount(inv_id):
    amount = request.form.get("amount", "").strip()
    status = request.form.get("status", "").strip()
    if not amount:
        flash("Investment amount cannot be blank.")
        return redirect(url_for("admin_dashboard"))
    with db() as con:
        if status in {"pending", "approved", "rejected"}:
            con.execute("UPDATE investments SET amount=?, status=? WHERE id=?", (amount, status, inv_id))
        else:
            con.execute("UPDATE investments SET amount=? WHERE id=?", (amount, inv_id))
    flash("Member investment amount updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing", methods=["POST"])
@admin_required
def add_listing():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    price = request.form.get("price", "").strip()
    published = 1 if request.form.get("published") else 0
    image_name = ""

    uploaded = request.files.get("image")
    if uploaded and uploaded.filename and allowed_file(uploaded.filename):
        ext = uploaded.filename.rsplit(".", 1)[1].lower()
        image_name = f"{secrets.token_hex(8)}.{ext}"
        try:
            uploaded.save(UPLOAD_DIR / image_name)
        except OSError as exc:
            app.logger.error("Failed to save uploaded image: %s", exc)
            image_name = ""

    if not title or not description:
        flash("Plan title and description are required.")
        return redirect(url_for("admin_dashboard"))

    with db() as con:
        con.execute(
            "INSERT INTO listings(title, description, price, image, published, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (title, description, price, image_name, published, datetime.now(timezone.utc).isoformat()),
        )
    flash("New plan / service added.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/edit", methods=["POST"])
@admin_required
def edit_listing(item_id):
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    price = request.form.get("price", "").strip()
    published = 1 if request.form.get("published") else 0
    if not title or not description:
        flash("Plan title and description are required.")
        return redirect(url_for("admin_dashboard"))
    with db() as con:
        con.execute(
            "UPDATE listings SET title=?, description=?, price=?, published=? WHERE id=?",
            (title, description, price, published, item_id),
        )
    flash("Plan / service updated.")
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
    services_eyebrow = request.form.get("services_eyebrow", "Explore").strip() or "Explore"
    services_heading = request.form.get("services_heading", "Services & investment plans").strip() or "Services & investment plans"
    services_subtext = request.form.get("services_subtext", "Browse our published investment plans and services below.").strip() or "Browse our published investment plans and services below."
    plans_intro = request.form.get("plans_intro", "Browse our published investment plans and services below.").strip() or "Browse our published investment plans and services below."
    plan_badge = request.form.get("plan_badge", "SUMA ALLOCATION").strip() or "SUMA ALLOCATION"
    plan_cta = request.form.get("plan_cta", "Invest →").strip() or "Invest →"

    if headline and subheadline and about:
        with db() as con:
            con.execute(
                """UPDATE site_content
                   SET headline=?, subheadline=?, about=?,
                       services_eyebrow=?, services_heading=?, services_subtext=?,
                       plans_intro=?, plan_badge=?, plan_cta=?
                   WHERE id=1""",
                (
                    headline, subheadline, about,
                    services_eyebrow, services_heading, services_subtext,
                    plans_intro, plan_badge, plan_cta,
                ),
            )
        flash("Website text and plan labels updated.")
    else:
        flash("Hero headline, subheadline, and About text are required.")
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
def bad_request(error):
    return render_template("error.html", code=400, message=getattr(error, "description", "Bad request")), 400


@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="Page not found"), 404


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")
