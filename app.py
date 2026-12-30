import base64
import json
import os
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from markupsafe import escape
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = (
    os.environ.get("SECRET_KEY")
    or os.environ.get("FLASK_SECRET_KEY")
    or secrets.token_hex(32)
)

# ---------------------------------------------------------------------------
# Paths, configuration, and environment helpers
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR)))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "app.db"
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
MAX_IMAGE_BYTES = 4 * 1024 * 1024  # 4 MB limit for base64 DB storage

DEFAULT_CONTENT: Dict[str, str] = {
    "headline": "Sustainable Capital for a Changing World",
    "subheadline": "Structured digital asset and real-world investment strategies designed for disciplined, long-term growth.",
    "about": (
        "At Suma Capital Venture, we focus on responsible capital allocation across "
        "digital assets, yield strategies, and real-world tranches. Every plan is "
        "structured with transparent terms, clear timelines, and direct member support."
    ),
    "company_info": (
        "Suma Capital Venture is an investment and advisory firm headquartered at "
        "Av. Diagonal 640 5F, 08017 Barcelona. We provide structured digital asset "
        "allocations, portfolio research, and transparent member reporting across "
        "short-term and long-term strategies."
    ),
}

DEFAULT_LISTINGS: List[Tuple[str, str, str, int]] = [
    (
        "Foundation Plan",
        "Entry-level allocation designed for steady short-term participation and portfolio testing.",
        "$250 - $999",
        1,
    ),
    (
        "Growth Plan",
        "Balanced two-week strategy combining digital asset liquidity with structured yield.",
        "$1,000 - $4,999",
        1,
    ),
    (
        "Premium Plan",
        "Thirty-day allocation tailored for higher capital commitments and dedicated tracking.",
        "$5,000 - $24,999",
        1,
    ),
    (
        "Real Estate & Elite Tranche",
        "Twelve-month structured tranche with monthly return distributions and priority support.",
        "$25,000+",
        1,
    ),
]

WALLET_ADDRESSES: Dict[str, str] = {
    "Bitcoin (BTC)": os.environ.get("WALLET_BTC", "bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh"),
    "Ethereum (ETH)": os.environ.get("WALLET_ETH", "0x742d35Cc6634C0532925a3b844Bc454e4438f44e"),
    "Tether (USDT)": os.environ.get("WALLET_USDT", "TNPeeaaFB7K9cmo4uQpcU32zGK8G1NYqeL"),
}


def _env_flag(name: str, default: bool = False) -> bool:
    """Parse boolean environment variables cleanly."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_database_url() -> str:
    """Return PostgreSQL DATABASE_URL if configured, normalized for psycopg2."""
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def _is_postgres() -> bool:
    return bool(_get_database_url())


try:
    import psycopg2
    import psycopg2.extras

    HAS_PSYCOPG2 = True
except ImportError:
    psycopg2 = None  # type: ignore[assignment]
    HAS_PSYCOPG2 = False


class DBConnection:
    """Thin wrapper unifying SQLite and PostgreSQL queries with '?' placeholders."""

    def __init__(self, raw_conn: Any, is_postgres: bool) -> None:
        self._raw = raw_conn
        self.is_postgres = is_postgres

    def _adapt_sql(self, sql: str) -> str:
        if not self.is_postgres:
            return sql
        # Convert SQLite '?' placeholders to PostgreSQL '%s'
        return sql.replace("?", "%s")

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> Any:
        adapted = self._adapt_sql(sql)
        if self.is_postgres:
            cur = self._raw.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(adapted, params)
            return cur
        return self._raw.execute(adapted, params)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()

    def __enter__(self) -> "DBConnection":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        try:
            if exc_type is not None:
                self.rollback()
            else:
                self.commit()
        finally:
            self.close()
        return False


def db() -> DBConnection:
    """Open a new database connection (PostgreSQL if DATABASE_URL set, else SQLite)."""
    pg_url = _get_database_url()
    if pg_url:
        if not HAS_PSYCOPG2:
            raise RuntimeError(
                "DATABASE_URL is set for PostgreSQL, but psycopg2-binary is not installed."
            )
        conn = psycopg2.connect(pg_url)
        return DBConnection(conn, is_postgres=True)

    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return DBConnection(conn, is_postgres=False)


def _get_table_columns(con: DBConnection, table_name: str, is_postgres: bool) -> List[str]:
    """Inspect existing column names for lightweight schema migrations."""
    if is_postgres:
        rows = con.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ?
            """,
            (table_name,),
        ).fetchall()
        return [r["column_name"] for r in rows]
    rows = con.execute(f"PRAGMA table_info({table_name})").fetchall()
    return [r["name"] for r in rows]


def init_db() -> None:
    """Initialize database tables, default content, and starter plans."""
    is_pg = _is_postgres()
    pk_sql = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"

    with db() as con:
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS users (
                id {pk_sql},
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                status TEXT NOT NULL DEFAULT 'active',
                referral_code TEXT,
                referred_by INTEGER,
                phone TEXT NOT NULL DEFAULT '',
                home_address TEXT NOT NULL DEFAULT '',
                country TEXT NOT NULL DEFAULT '',
                wallet_btc TEXT NOT NULL DEFAULT '',
                wallet_eth TEXT NOT NULL DEFAULT '',
                wallet_usdt TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS listings (
                id {pk_sql},
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                price TEXT NOT NULL DEFAULT '',
                image TEXT NOT NULL DEFAULT '',
                image_data TEXT NOT NULL DEFAULT '',
                image_mime TEXT NOT NULL DEFAULT '',
                published INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS investments (
                id {pk_sql},
                user_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                plan_title TEXT NOT NULL,
                amount TEXT NOT NULL,
                crypto TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                tx_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS withdrawals (
                id {pk_sql},
                user_id INTEGER NOT NULL,
                asset TEXT NOT NULL,
                amount TEXT NOT NULL,
                destination_address TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS subscribers (
                id {pk_sql},
                full_name TEXT NOT NULL,
                entity TEXT NOT NULL,
                email TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS site_content (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS password_resets (
                id {pk_sql},
                user_id INTEGER NOT NULL,
                token TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )

        # Safe column migrations for existing deployments
        user_cols = _get_table_columns(con, "users", is_postgres=is_pg)
        if "password_hash" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")
        if "role" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'member'")
        if "status" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if "referral_code" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN referral_code TEXT")
        if "referred_by" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER")
        if "phone" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        if "home_address" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN home_address TEXT NOT NULL DEFAULT ''")
        if "country" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN country TEXT NOT NULL DEFAULT ''")
        if "wallet_btc" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN wallet_btc TEXT NOT NULL DEFAULT ''")
        if "wallet_eth" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN wallet_eth TEXT NOT NULL DEFAULT ''")
        if "wallet_usdt" not in user_cols:
            con.execute("ALTER TABLE users ADD COLUMN wallet_usdt TEXT NOT NULL DEFAULT ''")

        listing_cols = _get_table_columns(con, "listings", is_postgres=is_pg)
        if "image_data" not in listing_cols:
            con.execute("ALTER TABLE listings ADD COLUMN image_data TEXT NOT NULL DEFAULT ''")
        if "image_mime" not in listing_cols:
            con.execute("ALTER TABLE listings ADD COLUMN image_mime TEXT NOT NULL DEFAULT ''")

        inv_cols = _get_table_columns(con, "investments", is_postgres=is_pg)
        if "listing_id" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN listing_id INTEGER NOT NULL DEFAULT 0")
        if "plan_title" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN plan_title TEXT NOT NULL DEFAULT ''")
        if "crypto" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN crypto TEXT NOT NULL DEFAULT 'Bitcoin (BTC)'")
        if "wallet_address" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN wallet_address TEXT NOT NULL DEFAULT ''")
        if "tx_ref" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN tx_ref TEXT NOT NULL DEFAULT ''")
        if "status" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
        if "created_at" not in inv_cols:
            con.execute("ALTER TABLE investments ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")

        wd_cols = _get_table_columns(con, "withdrawals", is_postgres=is_pg)
        if "asset" not in wd_cols:
            con.execute("ALTER TABLE withdrawals ADD COLUMN asset TEXT NOT NULL DEFAULT 'Bitcoin (BTC)'")
        if "destination_address" not in wd_cols:
            con.execute("ALTER TABLE withdrawals ADD COLUMN destination_address TEXT NOT NULL DEFAULT ''")
        if "status" not in wd_cols:
            con.execute("ALTER TABLE withdrawals ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
        if "created_at" not in wd_cols:
            con.execute("ALTER TABLE withdrawals ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")

        # Seed default site content if missing
        for key, val in DEFAULT_CONTENT.items():
            existing = con.execute("SELECT key FROM site_content WHERE key=?", (key,)).fetchone()
            if not existing:
                con.execute("INSERT INTO site_content(key, value) VALUES(?, ?)", (key, val))

        # Backfill referral codes for any existing users
        users_without_code = con.execute(
            "SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''"
        ).fetchall()
        for u in users_without_code:
            code = f"SCV{u['id']}{secrets.token_hex(2).upper()}"
            con.execute("UPDATE users SET referral_code=? WHERE id=?", (code, u["id"]))

        # Seed starter investment plans only if listings table is completely empty
        listing_count_row = con.execute("SELECT COUNT(*) AS cnt FROM listings").fetchone()
        listing_cnt = int(listing_count_row["cnt"] if listing_count_row else 0)
        if listing_cnt == 0:
            now_iso = datetime.now(timezone.utc).isoformat()
            for title, desc, price, pub in DEFAULT_LISTINGS:
                con.execute(
                    """
                    INSERT INTO listings(title, description, price, image, image_data, image_mime, published, created_at)
                    VALUES(?, ?, ?, '', '', '', ?, ?)
                    """,
                    (title, desc, price, pub, now_iso),
                )

        # Optional admin account bootstrap from environment variables
        admin_email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
        admin_password = os.environ.get("ADMIN_PASSWORD") or ""
        admin_name = (os.environ.get("ADMIN_NAME") or "Suma Admin").strip()
        if admin_email and admin_password:
            try:
                existing_admin = con.execute(
                    "SELECT id FROM users WHERE LOWER(email)=?", (admin_email,)
                ).fetchone()
                if not existing_admin:
                    ref_code = f"SCV{secrets.token_hex(3).upper()}"
                    con.execute(
                        """
                        INSERT INTO users(name, email, password_hash, role, status, referral_code, created_at)
                        VALUES(?, ?, ?, 'admin', 'active', ?, ?)
                        """,
                        (
                            admin_name,
                            admin_email,
                            generate_password_hash(admin_password),
                            ref_code,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                else:
                    con.execute(
                        "UPDATE users SET role='admin' WHERE LOWER(email)=?",
                        (admin_email,),
                    )
            except Exception as exc:
                app.logger.error("Admin bootstrap skipped due to schema state: %s", exc)


app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES + (512 * 1024)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
SESSION_IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "15"))
if _env_flag("SESSION_COOKIE_SECURE", default=_is_postgres()):
    app.config["SESSION_COOKIE_SECURE"] = True

# Ensure database schema exists at import/startup time
try:
    init_db()
except Exception as exc:
    app.logger.error("Database initialization error: %s", exc)


def allowed_file(filename: str) -> bool:
    """Check whether an uploaded filename uses an allowed image extension."""
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS


def csrf_token() -> str:
    """Get or generate a per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(24)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


def verify_csrf() -> bool:
    """Validate CSRF token on POST requests."""
    sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("_csrf_token") or ""
    return bool(sent and expected and secrets.compare_digest(str(sent), str(expected)))


@app.before_request
def csrf_protect() -> Optional[Response]:
    # Enforce automatic logout for inactive member sessions
    if session.get("user_id") and request.endpoint not in {"static", "logout", "login", "register"}:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        last_active = session.get("last_active_ts")
        if last_active and (now_ts - int(last_active)) > (SESSION_IDLE_MINUTES * 60):
            session.pop("user_id", None)
            session.pop("last_active_ts", None)
            flash("You were logged out due to inactivity. Please log in again.")
            return redirect(url_for("login"))
        session["last_active_ts"] = now_ts

    if request.method == "POST":
        if not verify_csrf():
            flash("Your session expired or the form token was invalid. Please try again.")
            return redirect(request.referrer or url_for("home"))
    return None


def login_required(view_func: Any) -> Any:
    """Require an authenticated active member session."""

    @wraps(view_func)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user_id = session.get("user_id")
        if not user_id:
            flash("Please log in to access your member account.")
            return redirect(url_for("login"))
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            session.pop("user_id", None)
            flash("Account session not found. Please log in again.")
            return redirect(url_for("login"))
        if (user["status"] or "active").lower() != "active":
            session.pop("user_id", None)
            flash("Your account is currently suspended. Contact support for assistance.")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped


def admin_required(view_func: Any) -> Any:
    """Require an authenticated admin session."""

    @wraps(view_func)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if not session.get("is_admin"):
            flash("Admin authentication required.")
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


def get_content() -> Dict[str, str]:
    """Load editable homepage content strings with defaults."""
    data = dict(DEFAULT_CONTENT)
    try:
        with db() as con:
            cols = _get_table_columns(con, "site_content", is_postgres=_is_postgres())
            if "key" in cols and "value" in cols:
                rows = con.execute("SELECT key, value FROM site_content").fetchall()
                for r in rows:
                    if r["key"] in data and r["value"] is not None:
                        data[r["key"]] = r["value"]
    except Exception as exc:
        app.logger.error("Failed to load site_content: %s", exc)
    return data


def _parse_amount(raw: Any) -> float:
    """Extract a float USD value from formatted strings like '$1,250.50'."""
    if raw is None:
        return 0.0
    cleaned = re.sub(r"[^0-9.]", "", str(raw))
    if not cleaned:
        return 0.0
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _duration_days_for_plan(plan_title: str) -> int:
    """Map plan titles to investment duration days."""
    lower = (plan_title or "").lower()
    if "foundation" in lower:
        return 7
    if "growth" in lower:
        return 14
    if "premium" in lower:
        return 30
    if "real estate" in lower or "elite" in lower or "tranche" in lower:
        return 365
    return 14


def _profit_rate_for_plan(plan_title: str, plan_description: str = "") -> float:
    """Return the profit rate (e.g., 0.10 for 10%) for a specific investment plan."""
    combined = f"{plan_title or ''} {plan_description or ''}"
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", combined)
    if match:
        try:
            pct = float(match.group(1))
            if 0.0 < pct <= 500.0:
                return pct / 100.0
        except ValueError:
            pass

    lower = (plan_title or "").lower()
    if "foundation" in lower:
        return 0.10
    if "growth" in lower:
        return 0.15
    if "premium" in lower:
        return 0.20
    if "real estate" in lower or "elite" in lower or "tranche" in lower or "select" in lower:
        return 0.10
    return 0.10


def _compute_investment_rows(
    investments: List[Any], listing_map: Optional[Dict[int, Any]] = None
) -> List[Dict[str, Any]]:
    """Build display rows with duration, maturity date, daily accrued profit, and total profit."""
    rows: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    listing_map = listing_map or {}
    for inv in investments:
        dur_days = max(1, _duration_days_for_plan(inv["plan_title"]))
        inv_keys = set(inv.keys()) if hasattr(inv, "keys") else set()
        lid = inv["listing_id"] if "listing_id" in inv_keys else None
        listing = listing_map.get(int(lid)) if lid else None
        plan_desc = listing["description"] if listing and "description" in listing.keys() else ""
        rate = _profit_rate_for_plan(inv["plan_title"], plan_desc)
        amt = _parse_amount(inv["amount"])
        total_plan_profit = amt * rate
        daily_profit = total_plan_profit / dur_days
        try:
            start_dt = datetime.fromisoformat(str(inv["created_at"]).replace("Z", "+00:00"))
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
        except Exception:
            start_dt = now
        mat_dt = start_dt + timedelta(days=dur_days)
        elapsed_days = max(0, min(dur_days, (now.date() - start_dt.date()).days))
        rem_days = max(0, (mat_dt.date() - now.date()).days)

        status_lower = (inv["status"] or "").lower()
        if status_lower in {"approved", "active", "completed"}:
            accrued_profit = daily_profit * elapsed_days
        else:
            accrued_profit = 0.0

        rows.append(
            {
                "inv": inv,
                "duration_days": dur_days,
                "elapsed_days": elapsed_days,
                "maturity_date": mat_dt.strftime("%Y-%m-%d"),
                "remaining_days": rem_days,
                "profit_rate_pct": round(rate * 100, 2),
                "daily_profit": daily_profit,
                "accrued_profit": accrued_profit,
                "est_profit": total_plan_profit,
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Transactional email providers (Brevo, Mailjet, Resend over HTTPS)
# ---------------------------------------------------------------------------


def _build_email_html(subject: str, text_body: str) -> str:
    """Wrap plain-text email content in a branded HTML template with a header photo."""
    banner_url = os.environ.get(
        "EMAIL_BANNER_URL",
        "https://images.unsplash.com/photo-1511497584788-876760111969?auto=format&fit=crop&w=1200&q=80",
    )
    safe_subject = str(escape(subject))
    safe_body = str(escape(text_body)).replace("\n", "<br>")
    return f"""<!doctype html>
<html>
  <body style="margin:0; padding:0; background-color:#e6f2ea; font-family:Arial, Helvetica, sans-serif; color:#0f172a;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#e6f2ea; padding:24px 12px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px; background-color:#ffffff; border-radius:14px; overflow:hidden; box-shadow:0 8px 24px rgba(13,43,29,0.12); border:1px solid #bbf7d0;">
            <tr>
              <td style="padding:0; line-height:0;">
                <img src="{banner_url}" alt="Suma Capital Venture" width="600" style="width:100%; max-width:600px; height:180px; object-fit:cover; display:block; border:0;">
              </td>
            </tr>
            <tr>
              <td style="background:linear-gradient(90deg, #0d2b1d 0%, #14432d 100%); padding:18px 28px; color:#ffffff;">
                <p style="margin:0; font-size:12px; letter-spacing:2px; text-transform:uppercase; color:#86efac; font-weight:bold;">Suma Capital Venture</p>
                <h1 style="margin:6px 0 0 0; font-size:20px; line-height:1.3; color:#ffffff;">{safe_subject}</h1>
              </td>
            </tr>
            <tr>
              <td style="padding:28px; font-size:15px; line-height:1.65; color:#1e293b;">
                {safe_body}
              </td>
            </tr>
            <tr>
              <td style="background-color:#f0fdf4; padding:18px 28px; border-top:1px solid #dcfce7; font-size:12px; color:#475569; text-align:center;">
                <p style="margin:0 0 4px 0; font-weight:bold; color:#0d2b1d;">Suma Capital Venture</p>
                <p style="margin:0;">Av. Diagonal 640 5F, 08017 Barcelona</p>
                <p style="margin:6px 0 0 0;">This is an automated account notification.</p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>"""


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int = 12) -> Tuple[bool, str]:
    """Send an HTTPS JSON POST request using standard library urllib."""
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **headers}
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            resp_text = resp.read().decode("utf-8", errors="replace")
            if 200 <= status_code < 300:
                return True, f"HTTP {status_code}"
            return False, f"HTTP {status_code}: {resp_text[:200]}"
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return False, f"HTTPError {exc.code}: {err_body[:200]}"
    except Exception as exc:
        return False, str(exc)


def _send_via_brevo(to_email: str, to_name: str, subject: str, text_body: str) -> Tuple[bool, str]:
    api_key = (os.environ.get("BREVO_API_KEY") or "").strip()
    sender_email = (os.environ.get("BREVO_FROM") or os.environ.get("MAIL_FROM") or "").strip()
    sender_name = (os.environ.get("MAIL_FROM_NAME") or "Suma Capital Venture").strip()
    if not api_key or not sender_email:
        return False, "Brevo not configured"
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email, "name": to_name or to_email}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": _build_email_html(subject, text_body),
    }
    return _post_json(
        "https://api.brevo.com/v3/smtp/email",
        payload,
        {"api-key": api_key},
    )


def _send_via_mailjet(to_email: str, to_name: str, subject: str, text_body: str) -> Tuple[bool, str]:
    api_key = (os.environ.get("MAILJET_API_KEY") or "").strip()
    api_secret = (os.environ.get("MAILJET_API_SECRET") or "").strip()
    sender_email = (os.environ.get("MAILJET_FROM") or os.environ.get("MAIL_FROM") or "").strip()
    sender_name = (os.environ.get("MAIL_FROM_NAME") or "Suma Capital Venture").strip()
    if not api_key or not api_secret or not sender_email:
        return False, "Mailjet not configured"
    auth_token = base64.b64encode(f"{api_key}:{api_secret}".encode("utf-8")).decode("ascii")
    payload = {
        "Messages": [
            {
                "From": {"Email": sender_email, "Name": sender_name},
                "To": [{"Email": to_email, "Name": to_name or to_email}],
                "Subject": subject,
                "TextPart": text_body,
                "HTMLPart": _build_email_html(subject, text_body),
            }
        ]
    }
    return _post_json(
        "https://api.mailjet.com/v3.1/send",
        payload,
        {"Authorization": f"Basic {auth_token}"},
    )


def _send_via_resend(to_email: str, subject: str, text_body: str) -> Tuple[bool, str]:
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    sender_email = (os.environ.get("RESEND_FROM") or os.environ.get("MAIL_FROM") or "onboarding@resend.dev").strip()
    if not api_key:
        return False, "Resend not configured"
    payload = {
        "from": sender_email,
        "to": [to_email],
        "subject": subject,
        "text": text_body,
        "html": _build_email_html(subject, text_body),
    }
    return _post_json(
        "https://api.resend.com/emails",
        payload,
        {"Authorization": f"Bearer {api_key}"},
    )


def send_notification_email(to_email: str, to_name: str, subject: str, body: str) -> bool:
    """Attempt sending via configured HTTPS email providers (Brevo -> Mailjet -> Resend)."""
    if not to_email or "@" not in to_email:
        return False

    providers = [
        ("Brevo", lambda: _send_via_brevo(to_email, to_name, subject, body)),
        ("Mailjet", lambda: _send_via_mailjet(to_email, to_name, subject, body)),
        ("Resend", lambda: _send_via_resend(to_email, subject, body)),
    ]

    for provider_name, fn in providers:
        ok, detail = fn()
        if ok:
            app.logger.info("Sent email via %s to %s: %s", provider_name, to_email, subject)
            return True
        if "not configured" not in detail.lower():
            app.logger.warning("Email provider %s failed for %s: %s", provider_name, to_email, detail)

    app.logger.info("No active email provider succeeded for %s; notification logged in-app.", to_email)
    return False


# ---------------------------------------------------------------------------
# Public & informational routes
# ---------------------------------------------------------------------------


@app.route("/")
def home() -> str:
    with db() as con:
        listings = con.execute("SELECT * FROM listings WHERE published=1 ORDER BY id ASC").fetchall()
    return render_template("home.html", content=get_content(), listings=listings)


def _fallback_listing_svg() -> Response:
    """Return a clean branded SVG graphic when a listing has no stored image."""
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0d2b1d"/>
      <stop offset="60%" stop-color="#14532d"/>
      <stop offset="100%" stop-color="#166534"/>
    </linearGradient>
  </defs>
  <rect width="800" height="450" fill="url(#bg)"/>
  <circle cx="670" cy="85" r="120" fill="#86efac" opacity="0.10"/>
  <circle cx="130" cy="390" r="140" fill="#f5c642" opacity="0.09"/>
  <text x="56" y="195" fill="#86efac" font-family="Arial, sans-serif" font-size="18" font-weight="bold" letter-spacing="3">SUMA CAPITAL VENTURE</text>
  <text x="56" y="242" fill="#ffffff" font-family="Arial, sans-serif" font-size="36" font-weight="bold">Sustainable Capital Allocation</text>
  <text x="56" y="282" fill="#dcfce7" font-family="Arial, sans-serif" font-size="20">Long-Term Real &amp; Digital Asset Strategies</text>
</svg>"""
    return Response(svg, mimetype="image/svg+xml")


@app.route("/listing-image/<int:item_id>")
def listing_image(item_id: int) -> Response:
    """Serve listing images stored in the database, falling back to static/uploads or branded SVG."""
    try:
        with db() as con:
            listing_cols = _get_table_columns(con, "listings", is_postgres=_is_postgres())
            select_cols = [c for c in ("image", "image_data", "image_mime") if c in listing_cols]
            if select_cols:
                item = con.execute(
                    f"SELECT {', '.join(select_cols)} FROM listings WHERE id=?",
                    (item_id,),
                ).fetchone()
            else:
                item = None
    except Exception as exc:
        app.logger.error("Failed to query listing image %s: %s", item_id, exc)
        return _fallback_listing_svg()

    if not item:
        return _fallback_listing_svg()

    item_keys = set(item.keys()) if hasattr(item, "keys") else set()
    image_data_val = item["image_data"] if "image_data" in item_keys and item["image_data"] else ""
    image_mime_val = item["image_mime"] if "image_mime" in item_keys and item["image_mime"] else ""
    image_val = item["image"] if "image" in item_keys and item["image"] else ""

    if image_data_val:
        try:
            raw_bytes = base64.b64decode(image_data_val)
            if raw_bytes:
                mime = image_mime_val or "image/jpeg"
                return Response(raw_bytes, mimetype=mime)
        except Exception as exc:
            app.logger.error("Failed to decode image_data for listing %s: %s", item_id, exc)

    if image_val:
        disk_path = UPLOAD_DIR / image_val
        if disk_path.exists() and disk_path.is_file():
            ext = image_val.rsplit(".", 1)[-1].lower()
            mime_map = {
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "webp": "image/webp",
                "gif": "image/gif",
            }
            return Response(
                disk_path.read_bytes(),
                mimetype=mime_map.get(ext, "application/octet-stream"),
            )

    return _fallback_listing_svg()


@app.route("/plans", endpoint="plans")
def plans_page() -> str:
    """Dedicated investment plans page."""
    with db() as con:
        listings = con.execute("SELECT * FROM listings WHERE published=1 ORDER BY id ASC").fetchall()
    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" id="plans">
      <p class="eyebrow">Allocations</p>
      <h1>Investment Plans</h1>
      <p class="muted">Choose an investment plan to review terms and submit an allocation request.</p>
      <div class="cards" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 1.75rem; margin-top: 1.25rem;">
        {% for item in listings %}
        <article class="card" style="margin-bottom: 0.5rem;">
          {% if item.image_data or item.image %}
          <img src="{{ url_for('listing_image', item_id=item.id) }}" alt="{{ item.title }}" style="width: 100%; height: 210px; object-fit: cover; display: block;">
          {% endif %}
          <div class="card-body" style="padding: 1.75rem;">
            {% if item.price %}
            <span style="display: inline-block; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: #15803d; background: rgba(22, 163, 74, 0.12); padding: 0.25rem 0.6rem; border-radius: 999px; margin-bottom: 0.65rem;">Suma Allocation</span>
            {% endif %}
            <h2 style="margin-bottom: 0.6rem; color: #11261a; font-size: 1.25rem;">{{ item.title }}</h2>
            <p style="color: #374151; line-height: 1.6;">{{ item.description }}</p>
            {% if item.price %}
            <strong style="display: block; margin: 1rem 0 0.65rem 0; font-size: 1.25rem; color: #14532d; background: rgba(255, 255, 255, 0.92); padding: 0.65rem 0.9rem; border-radius: 10px; border: 1px solid rgba(22, 163, 74, 0.25); text-align: center;">{{ item.price }}</strong>
            {% set t = (item.title ~ ' ' ~ item.description)|lower %}
            <span style="display: inline-block; margin-bottom: 1.15rem; font-size: 0.8rem; font-weight: 700; color: #15803d; background: rgba(22, 163, 74, 0.12); padding: 0.25rem 0.65rem; border-radius: 999px;">
              Est. Profit:
              {% if 'foundation' in t %}10% (7 days)
              {% elif 'growth' in t %}10% (14 days)
              {% elif 'premium' in t %}10% (30 days)
              {% elif 'real estate' in t or 'elite' in t or 'select' in t %}10% Monthly (1 year)
              {% else %}10%
              {% endif %}
            </span>
            <span style="display: block; width: fit-content; margin-bottom: 1.15rem; font-size: 0.8rem; font-weight: 700; color: #15803d; background: rgba(22, 163, 74, 0.12); padding: 0.25rem 0.65rem; border-radius: 999px;">
              Referral Bonus: 10%
            </span>
            <a class="button" href="{{ url_for('checkout', item_id=item.id) if session.get('user_id') else url_for('login') }}" style="display: block; width: 100%; text-align: center; padding: 0.85rem 1.25rem; border-radius: 10px; background: linear-gradient(135deg, #16a34a 0%, #14532d 100%); color: #ffffff; font-weight: 800; font-size: 1rem; letter-spacing: 0.02em; text-decoration: none; box-shadow: 0 10px 22px rgba(20, 83, 45, 0.28);">Invest Now →</a>
            {% endif %}
          </div>
        </article>
        {% else %}
        <div class="empty">New investment plans will appear here when published.</div>
        {% endfor %}
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title="Investment Plans — Suma Capital Venture", listings=listings)


@app.route("/services", endpoint="services")
def services_page() -> str:
    """Dedicated services page displaying company information and available services."""
    with db() as con:
        listings = con.execute("SELECT * FROM listings WHERE published=1 ORDER BY id ASC").fetchall()
    content = get_content()
    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" id="services" style="max-width: 980px;">
      <div class="panel" style="margin-bottom: 1.75rem; padding: 2rem;">
        <p class="eyebrow">Company Information</p>
        <h1>Services &amp; About Suma Capital Venture</h1>
        <p style="line-height: 1.7; color: #1e293b; margin-top: 0.75rem;">{{ content.company_info }}</p>
        <p class="muted" style="line-height: 1.65; margin-top: 0.75rem;">{{ content.about }}</p>
      </div>

      <p class="eyebrow">Capabilities</p>
      <h2>Our Services</h2>
      <p class="muted">Explore our core offerings and operational services.</p>
      <div class="cards" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 1.5rem; margin-top: 1rem;">
        {% for item in listings %}
        <article class="card" style="margin-bottom: 0.5rem;">
          {% if item.image_data or item.image %}
          <img src="{{ url_for('listing_image', item_id=item.id) }}" alt="{{ item.title }}" style="width: 100%; height: 190px; object-fit: cover; display: block;">
          {% endif %}
          <div class="card-body" style="padding: 1.5rem;">
            <h3 style="margin-bottom: 0.5rem; color: #11261a;">{{ item.title }}</h3>
            <p style="color: #374151; line-height: 1.6;">{{ item.description }}</p>
            {% if item.price %}
            <p style="margin-top: 0.75rem; font-weight: 700; color: #14532d;">{{ item.price }}</p>
            {% endif %}
          </div>
        </article>
        {% else %}
        <div class="empty">Service details will appear here when published.</div>
        {% endfor %}
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(
        tpl, title="Services — Suma Capital Venture", content=content, listings=listings
    )


@app.route("/terms")
def terms() -> str:
    html = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 820px;">
      <div class="panel">
        <p class="eyebrow">Legal</p>
        <h1>Terms of Service</h1>
        <p class="muted">Last updated: 2026</p>
        <p>By accessing Suma Capital Venture, you agree to provide accurate registration details, maintain account security, and review investment terms before submitting requests.</p>
        <p>All allocations and withdrawal requests are subject to verification and applicable platform policies.</p>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string_safe(html, "Terms of Service")


@app.route("/privacy")
def privacy() -> str:
    html = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 820px;">
      <div class="panel">
        <p class="eyebrow">Legal</p>
        <h1>Privacy Policy</h1>
        <p class="muted">Last updated: 2026</p>
        <p>We collect only the information needed to operate member accounts, process requests, and deliver account notifications.</p>
        <p>We do not sell member contact lists to third-party marketers.</p>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string_safe(html, "Privacy Policy")


@app.route("/risk-disclosure")
def risk_disclosure() -> str:
    html = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 820px;">
      <div class="panel">
        <p class="eyebrow">Important Notice</p>
        <h1>Risk Disclosure</h1>
        <p class="muted">Digital Asset &amp; Investment Risk</p>
        <p>Digital assets and investment allocations involve market volatility and potential loss of capital. Past performance or estimated targets do not guarantee future results.</p>
        <p>Always verify wallet addresses and network selection before initiating blockchain transfers.</p>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string_safe(html, "Risk Disclosure")


def render_template_string_safe(template_src: str, page_title: str) -> str:
    """Render an inline Jinja template extending base.html."""
    from flask import render_template_string

    return render_template_string(template_src, title=page_title)


@app.route("/subscribe", methods=["POST"])
def subscribe() -> Response:
    full_name = request.form.get("full_name", "").strip()
    entity = request.form.get("entity", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not full_name or not entity or not email:
        flash("Please fill in your name, entity/role, and email address.")
        return redirect(url_for("home") + "#community")
    with db() as con:
        con.execute(
            "INSERT INTO subscribers(full_name, entity, email, created_at) VALUES(?, ?, ?, ?)",
            (full_name, entity, email, datetime.now(timezone.utc).isoformat()),
        )
    flash("Thank you for subscribing to Suma Capital Venture updates.")
    return redirect(url_for("home") + "#community")


# ---------------------------------------------------------------------------
# Member authentication, dashboard, checkout, and withdrawals
# ---------------------------------------------------------------------------


@app.route("/register", methods=["GET", "POST"])
def register() -> Any:
    ref_param = (request.args.get("ref") or "").strip().upper()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password") or ""
        ref_code_input = (request.form.get("ref") or ref_param or "").strip().upper()

        if not name or not email or not password:
            flash("Name, email, and password are required.")
            return redirect(url_for("register", ref=ref_code_input or None))
        if len(password) < 6:
            flash("Password must be at least 6 characters long.")
            return redirect(url_for("register", ref=ref_code_input or None))

        new_id = 0
        own_code = f"SCV{secrets.token_hex(3).upper()}"
        try:
            with db() as con:
                existing = con.execute("SELECT id FROM users WHERE LOWER(email)=?", (email,)).fetchone()
                if existing:
                    flash("An account with that email already exists. Please log in.")
                    return redirect(url_for("login"))

                referred_by_id: Optional[int] = None
                if ref_code_input:
                    referrer = con.execute(
                        "SELECT id FROM users WHERE UPPER(referral_code)=?", (ref_code_input,)
                    ).fetchone()
                    if referrer:
                        referred_by_id = int(referrer["id"])

                pw_hash = generate_password_hash(password)
                now_iso = datetime.now(timezone.utc).isoformat()
                user_cols = _get_table_columns(con, "users", is_postgres=_is_postgres())
                insert_cols = ["name", "email", "password_hash"]
                insert_vals: List[Any] = [name, email, pw_hash]

                if "role" in user_cols:
                    insert_cols.append("role")
                    insert_vals.append("member")
                if "status" in user_cols:
                    insert_cols.append("status")
                    insert_vals.append("active")
                if "referral_code" in user_cols:
                    insert_cols.append("referral_code")
                    insert_vals.append(own_code)
                if "referred_by" in user_cols:
                    insert_cols.append("referred_by")
                    insert_vals.append(referred_by_id)
                if "created_at" in user_cols:
                    insert_cols.append("created_at")
                    insert_vals.append(now_iso)

                placeholders = ", ".join(["?"] * len(insert_cols))
                col_list_sql = ", ".join(insert_cols)
                con.execute(
                    f"INSERT INTO users({col_list_sql}) VALUES({placeholders})",
                    tuple(insert_vals),
                )
                created = con.execute("SELECT id FROM users WHERE LOWER(email)=?", (email,)).fetchone()
                new_id = int(created["id"]) if created else 0
        except Exception as exc:
            app.logger.error("Registration error for %s: %s", email, exc)
            flash("We could not create your account right now. Please try again.")
            return redirect(url_for("register", ref=ref_code_input or None))

        try:
            send_notification_email(
                to_email=email,
                to_name=name,
                subject="Welcome to Suma Capital Venture!",
                body=(
                    f"Hello {name},\n\n"
                    f"Welcome to Suma Capital Venture! Your member account has been created successfully.\n"
                    f"Your personal referral code is: {own_code}\n\n"
                    f"You can log in anytime at:\n"
                    f"{url_for('login', _external=True)}\n\n"
                    f"— Suma Capital Venture"
                ),
            )
        except Exception as exc:
            app.logger.warning("Welcome email failed for %s: %s", email, exc)

        session["user_id"] = new_id
        flash("Welcome to Suma Capital Venture! Your member account is ready.")
        return redirect(url_for("member_dashboard"))

    referrer_name = ""
    if ref_param:
        with db() as con:
            referrer = con.execute(
                "SELECT name FROM users WHERE UPPER(referral_code)=?", (ref_param,)
            ).fetchone()
            if referrer and referrer["name"]:
                referrer_name = referrer["name"]

    return _render_auth_page("register", ref_code=ref_param, referrer_name=referrer_name)


def _render_auth_page(mode: str, ref_code: str = "", referrer_name: str = "") -> str:
    from flask import render_template_string

    if mode == "register":
        tpl = """
        {% extends "base.html" %}
        {% block content %}
        <section class="section" style="max-width: 480px;">
          <div class="panel">
            <p class="eyebrow">Member registration</p>
            <h1>Create your account</h1>
            {% if referrer_name %}
            <div style="margin-top: 0.75rem; padding: 0.7rem 0.9rem; border-radius: 8px; background: rgba(22, 163, 74, 0.12); border: 1px solid rgba(22, 163, 74, 0.3); color: #14532d; font-size: 0.92rem;">
              Referred by: <strong>{{ referrer_name }}</strong>
            </div>
            {% endif %}
            <form method="post" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
              <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
              {% if ref_code %}<input type="hidden" name="ref" value="{{ ref_code }}">{% endif %}
              <label>Full Name
                <input name="name" placeholder="Your full name" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
              </label>
              <label>Email Address
                <input type="email" name="email" placeholder="you@example.com" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
              </label>
              <label>Password
                <input type="password" name="password" placeholder="At least 6 characters" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
              </label>
              <button class="button" type="submit">Create Account</button>
            </form>
            <p class="muted" style="margin-top: 1rem;">Already registered? <a href="{{ url_for('login') }}">Log in</a>.</p>
          </div>
        </section>
        {% endblock %}
        """
        return render_template_string(
            tpl,
            title="Create Account — Suma Capital Venture",
            ref_code=ref_code,
            referrer_name=referrer_name,
        )

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 460px;">
      <div class="panel">
        <p class="eyebrow">Member portal</p>
        <h1>Log in</h1>
        <form method="post" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Email Address
            <input type="email" name="email" placeholder="you@example.com" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Password
            <input type="password" name="password" placeholder="Your password" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <button class="button" type="submit">Log in</button>
        </form>
        <p class="muted" style="margin-top: 0.75rem; font-size: 0.9rem;"><a href="{{ url_for('forgot_password') }}">Forgot your password?</a></p>
        <p class="muted" style="margin-top: 0.5rem;">New to Suma Capital Venture? <a href="{{ url_for('register') }}">Create an account</a>.</p>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title="Log in — Suma Capital Venture")


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password() -> Any:
    """Allow members to request a single-use password reset link via email."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please enter your account email address.")
            return redirect(url_for("forgot_password"))

        try:
            is_pg = _is_postgres()
            pk_sql = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
            with db() as con:
                con.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS password_resets (
                        id {pk_sql},
                        user_id INTEGER NOT NULL,
                        token TEXT NOT NULL UNIQUE,
                        expires_at TEXT NOT NULL,
                        used INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                user = con.execute("SELECT id, name, email FROM users WHERE LOWER(email)=?", (email,)).fetchone()
                if user:
                    token = secrets.token_urlsafe(32)
                    now = datetime.now(timezone.utc)
                    expires_at = (now + timedelta(hours=1)).isoformat()
                    con.execute(
                        """
                        INSERT INTO password_resets(user_id, token, expires_at, used, created_at)
                        VALUES(?, ?, ?, 0, ?)
                        """,
                        (user["id"], token, expires_at, now.isoformat()),
                    )
                    reset_link = url_for("reset_password", token=token, _external=True)
                    send_notification_email(
                        to_email=user["email"],
                        to_name=user["name"] or "",
                        subject="Reset Your Password — Suma Capital Venture",
                        body=(
                            f"Hello {user['name'] or 'Member'},\n\n"
                            f"We received a request to reset your Suma Capital Venture password.\n"
                            f"Click the link below to set a new password (valid for 1 hour):\n\n"
                            f"{reset_link}\n\n"
                            f"If you did not request this, you can safely ignore this email.\n\n"
                            f"— Suma Capital Venture"
                        ),
                    )
        except Exception as exc:
            app.logger.error("Forgot password error for %s: %s", email, exc)
            flash("We could not process the reset request right now. Please try again in a moment.")
            return redirect(url_for("forgot_password"))

        flash("If an account exists for that email, a password reset link has been sent.")
        return redirect(url_for("login"))

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 460px;">
      <div class="panel">
        <p class="eyebrow">Account recovery</p>
        <h1>Forgot password</h1>
        <p class="muted">Enter your registered email and we will send you a link to reset your password.</p>
        <form method="post" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Email Address
            <input type="email" name="email" placeholder="you@example.com" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <button class="button" type="submit">Send Reset Link</button>
        </form>
        <p class="muted" style="margin-top: 1rem;"><a href="{{ url_for('login') }}">Back to Log in</a></p>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title="Forgot Password — Suma Capital Venture")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str) -> Any:
    """Validate reset token and update the member's password."""
    now = datetime.now(timezone.utc)
    with db() as con:
        row = con.execute(
            """
            SELECT pr.*, u.name, u.email
            FROM password_resets pr
            JOIN users u ON u.id = pr.user_id
            WHERE pr.token=?
            """,
            (token,),
        ).fetchone()

    if not row or int(row["used"] or 0) == 1:
        flash("This password reset link is invalid or has already been used.")
        return redirect(url_for("forgot_password"))

    try:
        exp_dt = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
    except Exception:
        exp_dt = now - timedelta(seconds=1)

    if now > exp_dt:
        flash("This password reset link has expired. Please request a new one.")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        if len(new_password) < 6:
            flash("Password must be at least 6 characters long.")
            return redirect(url_for("reset_password", token=token))
        if new_password != confirm_password:
            flash("Passwords do not match.")
            return redirect(url_for("reset_password", token=token))

        pw_hash = generate_password_hash(new_password)
        with db() as con:
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (pw_hash, row["user_id"]))
            con.execute("UPDATE password_resets SET used=1 WHERE id=?", (row["id"],))

        send_notification_email(
            to_email=row["email"],
            to_name=row["name"] or "",
            subject="Your Password Was Changed — Suma Capital Venture",
            body=(
                f"Hello {row['name'] or 'Member'},\n\n"
                f"Your Suma Capital Venture password has been successfully updated.\n"
                f"If you did not make this change, please contact support immediately.\n\n"
                f"— Suma Capital Venture"
            ),
        )
        flash("Your password has been updated. Please log in with your new password.")
        return redirect(url_for("login"))

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 460px;">
      <div class="panel">
        <p class="eyebrow">Account recovery</p>
        <h1>Set a new password</h1>
        <form method="post" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>New Password
            <input type="password" name="password" placeholder="At least 6 characters" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Confirm New Password
            <input type="password" name="confirm_password" placeholder="Re-enter new password" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <button class="button" type="submit">Update Password</button>
        </form>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title="Reset Password — Suma Capital Venture")


@app.route("/login", methods=["GET", "POST"])
def login() -> Any:
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password") or ""
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE LOWER(email)=?", (email,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.")
            return redirect(url_for("login"))
        if (user["status"] or "active").lower() != "active":
            flash("Your account is suspended. Please contact support.")
            return redirect(url_for("login"))
        session["user_id"] = user["id"]
        flash(f"Welcome back, {user['name']}.")
        return redirect(url_for("member_dashboard"))

    return _render_auth_page("login")


@app.route("/logout", methods=["POST"])
def logout() -> Response:
    session.pop("user_id", None)
    session.pop("last_active_ts", None)
    flash("You have been logged out.")
    return redirect(url_for("home"))


@app.route("/member")
@login_required
def member_dashboard() -> str:
    user_id = session["user_id"]
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        investments = con.execute(
            "SELECT * FROM investments WHERE user_id=? ORDER BY id DESC", (user_id,)
        ).fetchall()
        withdrawals = con.execute(
            "SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC", (user_id,)
        ).fetchall()
        listings_all = con.execute("SELECT id, title, description FROM listings").fetchall()
        ref_row = con.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE referred_by=?", (user_id,)
        ).fetchone()
        list_row = con.execute(
            "SELECT COUNT(*) AS cnt FROM listings WHERE published=1"
        ).fetchone()

    listing_map = {int(l["id"]): l for l in listings_all}

    approved_invs = [
        i for i in investments if (i["status"] or "").lower() in {"approved", "active", "completed"}
    ]
    approved_wds = [
        w for w in withdrawals if (w["status"] or "").lower() in {"approved", "paid", "completed"}
    ]

    investment_rows = _compute_investment_rows(investments, listing_map=listing_map)
    approved_rows = [
        r
        for r in investment_rows
        if (r["inv"]["status"] or "").lower() in {"approved", "active", "completed"}
    ]

    total_invested = sum(_parse_amount(i["amount"]) for i in approved_invs)
    total_profit = sum(r["accrued_profit"] for r in approved_rows)
    total_projected_profit = sum(r["est_profit"] for r in approved_rows)
    total_withdrawn = sum(_parse_amount(w["amount"]) for w in approved_wds)
    # Total balance reflects approved investments + daily accrued profit minus approved withdrawals
    total_balance = max(0.0, (total_invested + total_profit) - total_withdrawn)

    ref_code = user["referral_code"] or f"SCV{user['id']}"
    referral_link = url_for("register", ref=ref_code, _external=True)

    user_keys = set(user.keys()) if hasattr(user, "keys") else set()
    saved_wallets = {
        "Bitcoin (BTC)": user["wallet_btc"] if "wallet_btc" in user_keys and user["wallet_btc"] else "",
        "Ethereum (ETH)": user["wallet_eth"] if "wallet_eth" in user_keys and user["wallet_eth"] else "",
        "Tether (USDT)": user["wallet_usdt"] if "wallet_usdt" in user_keys and user["wallet_usdt"] else "",
    }

    return render_template(
        "member.html",
        user=user,
        total_balance=total_balance,
        total_invested=total_invested,
        total_profit=total_profit,
        total_projected_profit=total_projected_profit,
        total_withdrawn=total_withdrawn,
        approved_investment_count=len(approved_invs),
        referral_count=int(ref_row["cnt"] if ref_row else 0),
        listing_count=int(list_row["cnt"] if list_row else 0),
        referral_code=ref_code,
        referral_link=referral_link,
        investment_rows=investment_rows,
        withdrawals=withdrawals,
        saved_wallets=saved_wallets,
    )


@app.route("/member/profile", methods=["POST"])
@login_required
def update_member_profile() -> Response:
    """Allow logged-in members to update their name, contact info, and saved withdrawal wallets."""
    name = request.form.get("name", "").strip()
    phone = request.form.get("phone", "").strip()
    home_address = request.form.get("home_address", "").strip()
    country = request.form.get("country", "").strip()
    wallet_btc = request.form.get("wallet_btc", "").strip()
    wallet_eth = request.form.get("wallet_eth", "").strip()
    wallet_usdt = request.form.get("wallet_usdt", "").strip()

    if not name:
        flash("Your full name cannot be empty.")
        return redirect(url_for("member_dashboard") + "#profile")

    with db() as con:
        # Ensure profile & wallet columns exist for existing deployments (e.g. Render Postgres)
        is_pg = _is_postgres()
        user_cols = _get_table_columns(con, "users", is_postgres=is_pg)
        for col_name in ("phone", "home_address", "country", "wallet_btc", "wallet_eth", "wallet_usdt"):
            if col_name not in user_cols:
                con.execute(f"ALTER TABLE users ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''")

        con.execute(
            """
            UPDATE users
            SET name=?, phone=?, home_address=?, country=?, wallet_btc=?, wallet_eth=?, wallet_usdt=?
            WHERE id=?
            """,
            (name, phone, home_address, country, wallet_btc, wallet_eth, wallet_usdt, session["user_id"]),
        )

    flash("Your profile and saved wallet addresses have been updated.")
    return redirect(url_for("member_dashboard") + "#profile")


def _is_profile_complete(user: Any) -> bool:
    """Check whether a member has filled out mandatory profile details before investing."""
    if not user:
        return False
    keys = set(user.keys()) if hasattr(user, "keys") else set()
    phone = (user["phone"] if "phone" in keys else "") or ""
    home_address = (user["home_address"] if "home_address" in keys else "") or ""
    country = (user["country"] if "country" in keys else "") or ""
    return bool(phone.strip() and home_address.strip() and country.strip())


@app.route("/invest/<int:item_id>", methods=["GET", "POST"])
@login_required
def checkout(item_id: int) -> Any:
    """Investment checkout page; requires a completed member profile."""
    user_id = session["user_id"]
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not _is_profile_complete(user):
            flash(
                "Please complete your profile (Phone Number, Home Address, and Country) before investing."
            )
            return redirect(url_for("member_dashboard") + "#profile")
        listing = con.execute(
            "SELECT * FROM listings WHERE id=? AND published=1", (item_id,)
        ).fetchone()
    if not listing:
        abort(404)

    if request.method == "POST":
        amount = request.form.get("amount", "").strip()
        crypto = request.form.get("crypto", "Bitcoin (BTC)").strip()
        tx_ref = request.form.get("tx_ref", "").strip()
        wallet_addr = WALLET_ADDRESSES.get(crypto, WALLET_ADDRESSES["Bitcoin (BTC)"])
        if not amount:
            flash("Please enter an investment amount.")
            return redirect(url_for("checkout", item_id=item_id))

        now_iso = datetime.now(timezone.utc).isoformat()
        with db() as con:
            inv_cols = _get_table_columns(con, "investments", is_postgres=_is_postgres())
            insert_cols = ["user_id", "amount"]
            insert_vals: List[Any] = [user_id, amount]
            if "listing_id" in inv_cols:
                insert_cols.append("listing_id")
                insert_vals.append(item_id)
            if "plan_title" in inv_cols:
                insert_cols.append("plan_title")
                insert_vals.append(listing["title"])
            if "crypto" in inv_cols:
                insert_cols.append("crypto")
                insert_vals.append(crypto)
            if "wallet_address" in inv_cols:
                insert_cols.append("wallet_address")
                insert_vals.append(wallet_addr)
            if "tx_ref" in inv_cols:
                insert_cols.append("tx_ref")
                insert_vals.append(tx_ref)
            if "status" in inv_cols:
                insert_cols.append("status")
                insert_vals.append("pending")
            if "created_at" in inv_cols:
                insert_cols.append("created_at")
                insert_vals.append(now_iso)

            placeholders = ", ".join(["?"] * len(insert_cols))
            col_list_sql = ", ".join(insert_cols)
            con.execute(
                f"INSERT INTO investments({col_list_sql}) VALUES({placeholders})",
                tuple(insert_vals),
            )
            member_row = con.execute(
                "SELECT name, email FROM users WHERE id=?", (user_id,)
            ).fetchone()

        if member_row and member_row["email"]:
            send_notification_email(
                to_email=member_row["email"],
                to_name=member_row["name"] or "",
                subject="Investment Request Received — Suma Capital Venture",
                body=(
                    f"Hello {member_row['name'] or 'Member'},\n\n"
                    f"We have received your investment request for {listing['title']} "
                    f"({amount} via {crypto}).\n"
                    f"Status: PENDING REVIEW\n\n"
                    f"You will receive another email once our team approves or updates your request.\n\n"
                    f"— Suma Capital Venture"
                ),
            )

        flash("Investment request submitted! An admin will review and approve it shortly.")
        return redirect(url_for("member_dashboard"))

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 620px;">
      <div class="panel">
        <p class="eyebrow">Allocation checkout</p>
        <h1>{{ listing.title }}</h1>
        <p class="muted">{{ listing.description }}</p>
        {% if listing.price %}
        <p style="font-weight: 700; color: #14532d; margin: 0.6rem 0;">Tier Range: {{ listing.price }}</p>
        {% endif %}

        <div style="margin: 1rem 0; padding: 1rem; border-radius: 10px; background: rgba(255,255,255,0.85); border: 1px solid rgba(22,163,74,0.25);">
          <p style="margin: 0 0 0.4rem 0; font-weight: 700;">Deposit Wallet Address (<span id="selectedWalletLabel">Bitcoin (BTC)</span>):</p>
          <div style="display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap;">
            <p id="selectedWalletAddress" style="margin: 0.2rem 0; font-size: 0.88rem; word-break: break-all; flex: 1; min-width: 180px;">{{ wallets['Bitcoin (BTC)'] }}</p>
            <button type="button" id="copyWalletBtn" class="button secondary" style="padding: 0.45rem 0.85rem; font-size: 0.82rem; white-space: nowrap;">Copy Wallet</button>
          </div>
        </div>

        <form method="post" style="display: grid; gap: 0.9rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Amount (USD)
            <input name="amount" placeholder="$1,000" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Payment Asset
            <select id="cryptoSelect" name="crypto" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
              <option value="Bitcoin (BTC)">Bitcoin (BTC)</option>
              <option value="Ethereum (ETH)">Ethereum (ETH)</option>
              <option value="Tether (USDT)">Tether (USDT)</option>
            </select>
          </label>
          <label>Transaction Hash / Reference (Optional)
            <input name="tx_ref" placeholder="Paste transfer reference if already sent" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <button class="button" type="submit">Submit Investment Request</button>
        </form>
        <script>
          (function () {
            const wallets = {{ wallets | tojson }};
            const selectEl = document.getElementById("cryptoSelect");
            const labelEl = document.getElementById("selectedWalletLabel");
            const addrEl = document.getElementById("selectedWalletAddress");
            const copyBtn = document.getElementById("copyWalletBtn");
            function updateWallet() {
              const selected = selectEl.value;
              labelEl.textContent = selected;
              addrEl.textContent = wallets[selected] || wallets["Bitcoin (BTC)"] || "";
            }
            if (selectEl && labelEl && addrEl) {
              selectEl.addEventListener("change", updateWallet);
              updateWallet();
            }
            if (copyBtn && addrEl) {
              copyBtn.addEventListener("click", function () {
                const text = (addrEl.textContent || "").trim();
                const original = copyBtn.textContent;
                if (navigator.clipboard && navigator.clipboard.writeText) {
                  navigator.clipboard.writeText(text).then(function () {
                    copyBtn.textContent = "Copied!";
                    setTimeout(function () { copyBtn.textContent = original; }, 1800);
                  });
                } else {
                  const tmp = document.createElement("textarea");
                  tmp.value = text;
                  document.body.appendChild(tmp);
                  tmp.select();
                  document.execCommand("copy");
                  document.body.removeChild(tmp);
                  copyBtn.textContent = "Copied!";
                  setTimeout(function () { copyBtn.textContent = original; }, 1800);
                }
              });
            }
          })();
        </script>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(
        tpl,
        title=f"Invest in {listing['title']} — Suma Capital Venture",
        listing=listing,
        wallets=WALLET_ADDRESSES,
    )


@app.route("/withdraw", methods=["POST"])
@login_required
def request_withdrawal() -> Response:
    asset = request.form.get("asset", "Bitcoin (BTC)").strip()
    amount = request.form.get("amount", "").strip()
    destination = request.form.get("destination_address", "").strip()
    if not amount or not destination:
        flash("Amount and destination wallet address are required.")
        return redirect(url_for("member_dashboard"))

    with db() as con:
        con.execute(
            """
            INSERT INTO withdrawals(user_id, asset, amount, destination_address, status, created_at)
            VALUES(?, ?, ?, ?, 'pending', ?)
            """,
            (
                session["user_id"],
                asset,
                amount,
                destination,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        member_row = con.execute(
            "SELECT name, email FROM users WHERE id=?", (session["user_id"],)
        ).fetchone()

    if member_row and member_row["email"]:
        send_notification_email(
            to_email=member_row["email"],
            to_name=member_row["name"] or "",
            subject="Withdrawal Request Received — Suma Capital Venture",
            body=(
                f"Hello {member_row['name'] or 'Member'},\n\n"
                f"We have received your withdrawal request of {amount} ({asset}) "
                f"to wallet address:\n{destination}\n\n"
                f"Status: PENDING REVIEW\n\n"
                f"If you did not submit this request, please contact support immediately.\n\n"
                f"— Suma Capital Venture"
            ),
        )

    flash("Withdrawal request submitted and pending admin review.")
    return redirect(url_for("member_dashboard"))


# ---------------------------------------------------------------------------
# Admin authentication, content management, plans, and approvals
# ---------------------------------------------------------------------------


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login() -> Any:
    if request.method == "POST":
        identifier = (
            request.form.get("username")
            or request.form.get("email")
            or request.form.get("identifier")
            or ""
        ).strip()
        ident_lower = identifier.lower()
        password = request.form.get("password") or ""

        admin_user = None
        try:
            with db() as con:
                cols = _get_table_columns(con, "users", is_postgres=_is_postgres())
                if "role" in cols:
                    admin_user = con.execute(
                        "SELECT * FROM users WHERE role='admin' AND (LOWER(email)=? OR LOWER(name)=?)",
                        (ident_lower, ident_lower),
                    ).fetchone()
                else:
                    admin_user = con.execute(
                        "SELECT * FROM users WHERE LOWER(email)=? OR LOWER(name)=?",
                        (ident_lower, ident_lower),
                    ).fetchone()
        except Exception as exc:
            app.logger.error("Admin login DB query failed: %s", exc)

        env_admin_email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
        env_admin_username = (os.environ.get("ADMIN_USERNAME") or "").strip().lower()
        env_admin_password = os.environ.get("ADMIN_PASSWORD") or ""

        valid_db_admin = False
        if admin_user and "password_hash" in admin_user.keys() and admin_user["password_hash"]:
            try:
                valid_db_admin = bool(check_password_hash(admin_user["password_hash"], password))
            except Exception as exc:
                app.logger.error("Admin password hash check failed: %s", exc)

        matched_env_ident = bool(
            identifier
            and (
                (env_admin_email and ident_lower == env_admin_email)
                or (env_admin_username and ident_lower == env_admin_username)
                or (not env_admin_email and not env_admin_username)
            )
        )
        valid_env_admin = bool(
            env_admin_password
            and matched_env_ident
            and secrets.compare_digest(password, env_admin_password)
        )

        if valid_db_admin or valid_env_admin:
            session["is_admin"] = True
            flash("Welcome to the admin dashboard.")
            return redirect(url_for("admin_dashboard"))

        flash("Invalid admin credentials.")
        return redirect(url_for("admin_login"))

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 460px;">
      <div class="panel">
        <p class="eyebrow">Restricted access</p>
        <h1>Admin Sign In</h1>
        <form method="post" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Admin Email or Username
            <input name="username" placeholder="Admin email or username" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Password
            <input type="password" name="password" placeholder="Admin password" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <button class="button" type="submit">Sign In to Admin</button>
        </form>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title="Admin Sign In — Suma Capital Venture")


@app.route("/admin/investment/<int:inv_id>/amount", methods=["POST"])
@admin_required
def update_investment_amount(inv_id: int) -> Response:
    """Allow an admin to update an investment request amount and notify the member."""
    new_amount = (request.form.get("amount") or "").strip()
    if not new_amount:
        flash("Please enter a valid amount.")
        return redirect(url_for("admin_dashboard"))

    with db() as con:
        inv = con.execute(
            """
            SELECT inv.*, u.name AS member_name, u.email AS member_email
            FROM investments inv
            LEFT JOIN users u ON u.id = inv.user_id
            WHERE inv.id=?
            """,
            (inv_id,),
        ).fetchone()
        if not inv:
            flash("Investment request not found.")
            return redirect(url_for("admin_dashboard"))
        con.execute("UPDATE investments SET amount=? WHERE id=?", (new_amount, inv_id))

    if inv["member_email"]:
        send_notification_email(
            to_email=inv["member_email"],
            to_name=inv["member_name"] or "",
            subject="Investment Amount Updated — Suma Capital Venture",
            body=(
                f"Hello {inv['member_name'] or 'Member'},\n\n"
                f"The recorded amount for your {inv['plan_title']} investment has been updated to: {new_amount}.\n\n"
                f"— Suma Capital Venture"
            ),
        )

    flash(f"Investment amount updated to {new_amount}.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout() -> Response:
    session.pop("is_admin", None)
    flash("Signed out of admin dashboard.")
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_dashboard() -> str:
    with db() as con:
        listings = con.execute("SELECT * FROM listings ORDER BY id ASC").fetchall()
        user_cols = _get_table_columns(con, "users", is_postgres=_is_postgres())
        if "role" in user_cols:
            members = con.execute(
                "SELECT * FROM users WHERE role='member' ORDER BY id DESC"
            ).fetchall()
        else:
            members = con.execute("SELECT * FROM users ORDER BY id DESC").fetchall()

        inv_cols = _get_table_columns(con, "investments", is_postgres=_is_postgres())
        inv_order = "ORDER BY inv.id DESC" if "id" in inv_cols else ""
        investments = con.execute(
            f"""
            SELECT inv.*, u.name AS member_name, u.email AS member_email
            FROM investments inv
            LEFT JOIN users u ON u.id = inv.user_id
            {inv_order}
            """
        ).fetchall()

        wd_cols = _get_table_columns(con, "withdrawals", is_postgres=_is_postgres())
        wd_order = "ORDER BY wd.id DESC" if "id" in wd_cols else ""
        withdrawals = con.execute(
            f"""
            SELECT wd.*, u.name AS member_name, u.email AS member_email
            FROM withdrawals wd
            LEFT JOIN users u ON u.id = wd.user_id
            {wd_order}
            """
        ).fetchall()
        subscribers = con.execute(
            "SELECT * FROM subscribers ORDER BY id DESC"
        ).fetchall()

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 1120px;">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 1rem; margin-bottom: 1.5rem;">
        <div>
          <p class="eyebrow">Admin control center</p>
          <h1>Suma Capital Venture Admin</h1>
        </div>
        <form method="post" action="{{ url_for('admin_logout') }}">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <button class="button secondary" type="submit">Admin Log out</button>
        </form>
      </div>

      <!-- Homepage Content -->
      <div class="panel" style="margin-bottom: 1.5rem;">
        <h2>Homepage &amp; Company Content</h2>
        <form method="post" action="{{ url_for('update_content') }}" style="display: grid; gap: 0.85rem; margin-top: 0.75rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Hero Headline
            <input name="headline" value="{{ content.headline }}" required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Hero Subheadline
            <textarea name="subheadline" rows="2" required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">{{ content.subheadline }}</textarea>
          </label>
          <label>Who We Are / About Text
            <textarea name="about" rows="3" required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">{{ content.about }}</textarea>
          </label>
          <label>Company Information (Shown on Services Page)
            <textarea name="company_info" rows="4" required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">{{ content.company_info }}</textarea>
          </label>
          <button class="button" type="submit">Save Content</button>
        </form>
      </div>

      <!-- Add Plan / Listing -->
      <div class="panel" style="margin-bottom: 1.5rem;">
        <h2>Add Investment Plan / Service</h2>
        <form method="post" action="{{ url_for('add_listing') }}" enctype="multipart/form-data" style="display: grid; gap: 0.85rem; margin-top: 0.75rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Title
            <input name="title" placeholder="e.g. Growth Plan" required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Description
            <textarea name="description" rows="2" placeholder="Plan details..." required style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;"></textarea>
          </label>
          <label>Allocation / Price Label
            <input name="price" placeholder="$1,000 - $4,999" style="width: 100%; padding: 0.6rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Plan Image (PNG, JPG, WEBP, GIF)
            <input type="file" name="image" accept=".png,.jpg,.jpeg,.webp,.gif,image/*">
          </label>
          <label style="display: flex; align-items: center; gap: 0.5rem;">
            <input type="checkbox" name="published" checked> Published on site
          </label>
          <button class="button" type="submit">Add Plan</button>
        </form>
      </div>

      <!-- Existing Plans -->
      <div class="panel" style="margin-bottom: 1.5rem;">
        <h2>Published &amp; Draft Plans ({{ listings|length }})</h2>
        {% if listings %}
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 1rem; margin-top: 0.85rem;">
          {% for item in listings %}
          <div style="background: rgba(255, 255, 255, 0.92); border: 1px solid rgba(22, 163, 74, 0.25); border-radius: 12px; padding: 1.1rem; display: flex; flex-direction: column; justify-content: space-between; gap: 0.75rem; box-shadow: 0 6px 16px rgba(13, 43, 29, 0.06);">
            <div>
              <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; margin-bottom: 0.45rem;">
                <span style="font-size: 0.78rem; font-weight: 700; color: #4b5563;">#{{ item.id }}</span>
                <span style="font-size: 0.75rem; font-weight: 700; padding: 0.2rem 0.55rem; border-radius: 999px; background: {{ 'rgba(22, 163, 74, 0.14)' if item.published else 'rgba(107, 114, 128, 0.16)' }}; color: {{ '#166534' if item.published else '#374151' }};">
                  {{ 'Published' if item.published else 'Draft' }}
                </span>
              </div>
              {% if item.image_data or item.image %}
              <img src="{{ url_for('listing_image', item_id=item.id) }}" alt="{{ item.title }}" style="width: 100%; height: 140px; object-fit: cover; border-radius: 8px; margin-bottom: 0.65rem; display: block;">
              {% endif %}
              <h3 style="margin: 0 0 0.35rem 0; font-size: 1.08rem; color: #064e3b;">{{ item.title }}</h3>
              <p style="margin: 0 0 0.5rem 0; font-size: 0.88rem; color: #374151; line-height: 1.45;">{{ item.description }}</p>
              <p style="margin: 0; font-weight: 700; color: #14532d; font-size: 0.95rem;">{{ item.price or 'Service / Informational' }}</p>
            </div>
            <div style="display: flex; gap: 0.45rem; flex-wrap: wrap; padding-top: 0.5rem; border-top: 1px solid rgba(15, 23, 42, 0.08);">
              <a class="button secondary" href="{{ url_for('edit_listing', item_id=item.id) }}" style="padding: 0.4rem 0.75rem; font-size: 0.82rem; text-decoration: none;">Edit</a>
              <form method="post" action="{{ url_for('toggle_listing', item_id=item.id) }}" class="inline">
                <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                <button class="button secondary" type="submit" style="padding: 0.4rem 0.75rem; font-size: 0.82rem;">Toggle</button>
              </form>
              <form method="post" action="{{ url_for('delete_listing', item_id=item.id) }}" class="inline">
                <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                <button class="button secondary" type="submit" style="padding: 0.4rem 0.75rem; font-size: 0.82rem; color: #991b1b;">Delete</button>
              </form>
            </div>
          </div>
          {% endfor %}
        </div>
        {% else %}
        <p class="muted">No plans or services yet.</p>
        {% endif %}
      </div>

      <!-- Investment Requests -->
      <div class="panel" style="margin-bottom: 1.5rem; overflow-x: auto;">
        <h2>Investment Requests ({{ investments|length }})</h2>
        {% if investments %}
        <table style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th style="padding: 0.5rem;">Member</th>
              <th style="padding: 0.5rem;">Plan</th>
              <th style="padding: 0.5rem;">Amount</th>
              <th style="padding: 0.5rem;">Asset</th>
              <th style="padding: 0.5rem;">Status</th>
              <th style="padding: 0.5rem;">Actions</th>
            </tr>
          </thead>
          <tbody>
            {% for inv in investments %}
            <tr>
              <td style="padding: 0.5rem;">{{ inv.member_name or 'Member' }}<br><small class="muted">{{ inv.member_email or '' }}</small></td>
              <td style="padding: 0.5rem;">{{ inv.plan_title }}</td>
              <td style="padding: 0.5rem; font-weight: 600;">{{ inv.amount }}</td>
              <td style="padding: 0.5rem;">{{ inv.crypto }}</td>
              <td style="padding: 0.5rem;">{{ inv.status|title }}</td>
              <td style="padding: 0.5rem; display: flex; gap: 0.4rem; flex-wrap: wrap; align-items: center;">
                <form method="post" action="{{ url_for('update_investment_amount', inv_id=inv.id) }}" class="inline" style="display: flex; gap: 0.3rem; align-items: center;">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <input name="amount" value="{{ inv.amount }}" required style="width: 92px; padding: 0.32rem 0.45rem; border-radius: 6px; border: 1px solid #cbd5e1; font-size: 0.8rem;">
                  <button class="button secondary" type="submit" style="padding: 0.35rem 0.6rem; font-size: 0.8rem;">Save Amt</button>
                </form>
                <form method="post" action="{{ url_for('update_investment_status', inv_id=inv.id) }}" class="inline">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <input type="hidden" name="status" value="approved">
                  <button class="button" type="submit" style="padding: 0.35rem 0.65rem; font-size: 0.8rem;">Approve</button>
                </form>
                <form method="post" action="{{ url_for('update_investment_status', inv_id=inv.id) }}" class="inline">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <input type="hidden" name="status" value="rejected">
                  <button class="button secondary" type="submit" style="padding: 0.35rem 0.65rem; font-size: 0.8rem;">Reject</button>
                </form>
              </td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% else %}
        <p class="muted">No investment requests yet.</p>
        {% endif %}
      </div>

      <!-- Withdrawal Requests -->
      <div class="panel" style="margin-bottom: 1.5rem; overflow-x: auto;">
        <h2>Withdrawal Requests ({{ withdrawals|length }})</h2>
        {% if withdrawals %}
        <table style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th style="padding: 0.5rem;">Member</th>
              <th style="padding: 0.5rem;">Asset</th>
              <th style="padding: 0.5rem;">Amount</th>
              <th style="padding: 0.5rem;">Address</th>
              <th style="padding: 0.5rem;">Status</th>
              <th style="padding: 0.5rem;">Actions</th>
            </tr>
          </thead>
          <tbody>
            {% for wd in withdrawals %}
            <tr>
              <td style="padding: 0.5rem;">{{ wd.member_name or 'Member' }}<br><small class="muted">{{ wd.member_email or '' }}</small></td>
              <td style="padding: 0.5rem;">{{ wd.asset }}</td>
              <td style="padding: 0.5rem; font-weight: 600;">{{ wd.amount }}</td>
              <td style="padding: 0.5rem; word-break: break-all;">{{ wd.destination_address }}</td>
              <td style="padding: 0.5rem;">{{ wd.status|title }}</td>
              <td style="padding: 0.5rem; display: flex; gap: 0.4rem; flex-wrap: wrap;">
                <form method="post" action="{{ url_for('update_withdrawal_status', wd_id=wd.id) }}" class="inline">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <input type="hidden" name="status" value="approved">
                  <button class="button" type="submit" style="padding: 0.35rem 0.65rem; font-size: 0.8rem;">Approve</button>
                </form>
                <form method="post" action="{{ url_for('update_withdrawal_status', wd_id=wd.id) }}" class="inline">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <input type="hidden" name="status" value="rejected">
                  <button class="button secondary" type="submit" style="padding: 0.35rem 0.65rem; font-size: 0.8rem;">Reject</button>
                </form>
              </td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% else %}
        <p class="muted">No withdrawal requests yet.</p>
        {% endif %}
      </div>

      <!-- Members -->
      <div class="panel" style="margin-bottom: 1.5rem; overflow-x: auto;">
        <h2>Registered Members ({{ members|length }})</h2>
        {% if members %}
        <table style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th style="padding: 0.5rem;">Name</th>
              <th style="padding: 0.5rem;">Email</th>
              <th style="padding: 0.5rem;">Profile Details</th>
              <th style="padding: 0.5rem;">Saved Wallets</th>
              <th style="padding: 0.5rem;">Referral</th>
              <th style="padding: 0.5rem;">Status</th>
              <th style="padding: 0.5rem;">Action</th>
            </tr>
          </thead>
          <tbody>
            {% for m in members %}
            <tr>
              <td style="padding: 0.5rem;">{{ m.name }}</td>
              <td style="padding: 0.5rem;">{{ m.email }}</td>
              <td style="padding: 0.5rem; font-size: 0.85rem; line-height: 1.45;">
                <strong>Phone:</strong> {{ m.phone or '—' }}<br>
                <strong>Address:</strong> {{ m.home_address or '—' }}<br>
                <strong>Country:</strong> {{ m.country or '—' }}
              </td>
              <td style="padding: 0.5rem; font-size: 0.8rem; line-height: 1.45; word-break: break-all;">
                {% if m.wallet_btc %}<strong>BTC:</strong> {{ m.wallet_btc }}<br>{% endif %}
                {% if m.wallet_eth %}<strong>ETH:</strong> {{ m.wallet_eth }}<br>{% endif %}
                {% if m.wallet_usdt %}<strong>USDT:</strong> {{ m.wallet_usdt }}{% endif %}
                {% if not m.wallet_btc and not m.wallet_eth and not m.wallet_usdt %}—{% endif %}
              </td>
              <td style="padding: 0.5rem;">{{ m.referral_code or '—' }}</td>
              <td style="padding: 0.5rem;">{{ (m.status or 'active')|title }}</td>
              <td style="padding: 0.5rem;">
                <form method="post" action="{{ url_for('toggle_member_status', member_id=m.id) }}" class="inline">
                  <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
                  <button class="button secondary" type="submit" style="padding: 0.35rem 0.65rem; font-size: 0.8rem;">
                    {{ 'Suspend' if (m.status or 'active') == 'active' else 'Activate' }}
                  </button>
                </form>
              </td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% else %}
        <p class="muted">No registered members yet.</p>
        {% endif %}
      </div>

      <!-- Subscribers -->
      <div class="panel" style="overflow-x: auto;">
        <h2>Newsletter Subscribers ({{ subscribers|length }})</h2>
        {% if subscribers %}
        <table style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th style="padding: 0.5rem;">Name</th>
              <th style="padding: 0.5rem;">Entity / Role</th>
              <th style="padding: 0.5rem;">Email</th>
            </tr>
          </thead>
          <tbody>
            {% for s in subscribers %}
            <tr>
              <td style="padding: 0.5rem;">{{ s.full_name }}</td>
              <td style="padding: 0.5rem;">{{ s.entity }}</td>
              <td style="padding: 0.5rem;">{{ s.email }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% else %}
        <p class="muted">No newsletter subscribers yet.</p>
        {% endif %}
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(
        tpl,
        title="Admin Dashboard — Suma Capital Venture",
        content=get_content(),
        listings=listings,
        members=members,
        investments=investments,
        withdrawals=withdrawals,
        subscribers=subscribers,
    )


@app.route("/admin/content", methods=["POST"])
@admin_required
def update_content() -> Response:
    headline = request.form.get("headline", "").strip()
    subheadline = request.form.get("subheadline", "").strip()
    about = request.form.get("about", "").strip()
    company_info = request.form.get("company_info", "").strip()
    if not headline or not subheadline or not about or not company_info:
        flash("All content fields are required.")
        return redirect(url_for("admin_dashboard"))

    with db() as con:
        cols = _get_table_columns(con, "site_content", is_postgres=_is_postgres())
        if "key" in cols and "value" in cols:
            for key, val in [
                ("headline", headline),
                ("subheadline", subheadline),
                ("about", about),
                ("company_info", company_info),
            ]:
                existing = con.execute("SELECT key FROM site_content WHERE key=?", (key,)).fetchone()
                if existing:
                    con.execute("UPDATE site_content SET value=? WHERE key=?", (val, key))
                else:
                    con.execute("INSERT INTO site_content(key, value) VALUES(?, ?)", (key, val))
    flash("Homepage and company content saved.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing", methods=["POST"])
@admin_required
def add_listing() -> Response:
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    price = request.form.get("price", "").strip()
    published = 1 if request.form.get("published") else 0

    if not title or not description:
        flash("Title and description are required.")
        return redirect(url_for("admin_dashboard"))

    image_name = ""
    image_b64 = ""
    image_mime = ""
    uploaded = request.files.get("image")
    if uploaded and uploaded.filename and allowed_file(uploaded.filename):
        ext = uploaded.filename.rsplit(".", 1)[1].lower()
        image_name = f"{secrets.token_hex(8)}.{ext}"
        mime_map = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "webp": "image/webp",
            "gif": "image/gif",
        }
        image_mime = (
            uploaded.mimetype
            if (uploaded.mimetype or "").startswith("image/")
            else mime_map.get(ext, "image/jpeg")
        )
        try:
            file_bytes = uploaded.read()
            if len(file_bytes) > MAX_IMAGE_BYTES:
                flash("Uploaded image is too large (max 4 MB).")
                return redirect(url_for("admin_dashboard"))
            if file_bytes:
                image_b64 = base64.b64encode(file_bytes).decode("ascii")
            uploaded.seek(0)
            uploaded.save(UPLOAD_DIR / image_name)
        except OSError as exc:
            app.logger.error("Failed to save uploaded image to disk: %s", exc)
        except Exception as exc:
            app.logger.error("Failed to process uploaded image: %s", exc)

    with db() as con:
        listing_cols = _get_table_columns(con, "listings", is_postgres=_is_postgres())
        insert_cols = ["title", "description", "price", "published"]
        insert_vals: List[Any] = [title, description, price, published]

        if "image" in listing_cols:
            insert_cols.append("image")
            insert_vals.append(image_name)
        if "image_data" in listing_cols:
            insert_cols.append("image_data")
            insert_vals.append(image_b64)
        if "image_mime" in listing_cols:
            insert_cols.append("image_mime")
            insert_vals.append(image_mime)
        if "created_at" in listing_cols:
            insert_cols.append("created_at")
            insert_vals.append(datetime.now(timezone.utc).isoformat())

        placeholders = ", ".join(["?"] * len(insert_cols))
        col_list_sql = ", ".join(insert_cols)
        con.execute(
            f"INSERT INTO listings({col_list_sql}) VALUES({placeholders})",
            tuple(insert_vals),
        )
    flash("Plan / service added.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_listing(item_id: int) -> Any:
    """Allow admins to edit an existing investment plan or service card."""
    with db() as con:
        item = con.execute("SELECT * FROM listings WHERE id=?", (item_id,)).fetchone()
    if not item:
        abort(404)

    item_keys = set(item.keys()) if hasattr(item, "keys") else set()
    existing_image = item["image"] if "image" in item_keys and item["image"] else ""
    existing_image_data = (
        item["image_data"] if "image_data" in item_keys and item["image_data"] else ""
    )
    existing_image_mime = (
        item["image_mime"] if "image_mime" in item_keys and item["image_mime"] else ""
    )

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        price = request.form.get("price", "").strip()
        published = 1 if request.form.get("published") else 0

        if not title or not description:
            flash("Plan or service title and description are required.")
            return redirect(url_for("edit_listing", item_id=item_id))

        image_name = existing_image
        image_b64 = existing_image_data
        image_mime = existing_image_mime

        uploaded = request.files.get("image")
        if uploaded and uploaded.filename and allowed_file(uploaded.filename):
            ext = uploaded.filename.rsplit(".", 1)[1].lower()
            image_name = f"{secrets.token_hex(8)}.{ext}"
            mime_map = {
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "webp": "image/webp",
                "gif": "image/gif",
            }
            image_mime = (
                uploaded.mimetype
                if (uploaded.mimetype or "").startswith("image/")
                else mime_map.get(ext, "image/jpeg")
            )
            try:
                file_bytes = uploaded.read()
                if len(file_bytes) > MAX_IMAGE_BYTES:
                    flash("Uploaded image is too large (max 4 MB).")
                    return redirect(url_for("edit_listing", item_id=item_id))
                if file_bytes:
                    image_b64 = base64.b64encode(file_bytes).decode("ascii")
                uploaded.seek(0)
                uploaded.save(UPLOAD_DIR / image_name)
            except OSError as exc:
                app.logger.error("Failed to save updated image to disk: %s", exc)
            except Exception as exc:
                app.logger.error("Failed to process updated image: %s", exc)

        with db() as con:
            listing_cols = _get_table_columns(con, "listings", is_postgres=_is_postgres())
            set_clauses = ["title=?", "description=?", "price=?", "published=?"]
            params: List[Any] = [title, description, price, published]
            if "image" in listing_cols:
                set_clauses.append("image=?")
                params.append(image_name)
            if "image_data" in listing_cols:
                set_clauses.append("image_data=?")
                params.append(image_b64)
            if "image_mime" in listing_cols:
                set_clauses.append("image_mime=?")
                params.append(image_mime)
            params.append(item_id)
            con.execute(
                f"UPDATE listings SET {', '.join(set_clauses)} WHERE id=?",
                tuple(params),
            )
        flash("Plan / service updated.")
        return redirect(url_for("admin_dashboard"))

    from flask import render_template_string

    tpl = """
    {% extends "base.html" %}
    {% block content %}
    <section class="section" style="max-width: 640px;">
      <div class="panel">
        <p class="eyebrow">Edit listing #{{ item.id }}</p>
        <h1>Edit Plan or Service</h1>
        <form method="post" enctype="multipart/form-data" style="display: grid; gap: 0.9rem; margin-top: 1rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <label>Title
            <input name="title" value="{{ item.title }}" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          <label>Description
            <textarea name="description" rows="3" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">{{ item.description }}</textarea>
          </label>
          <label>Allocation / Price Label (Leave blank for informational service cards)
            <input name="price" value="{{ item.price or '' }}" placeholder="$1,000 - $9,999" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>
          {% if item.image_data or item.image %}
          <div>
            <p class="muted" style="margin: 0 0 0.4rem 0; font-size: 0.85rem;">Current Image:</p>
            <img src="{{ url_for('listing_image', item_id=item.id) }}" alt="{{ item.title }}" style="max-width: 240px; max-height: 150px; object-fit: cover; border-radius: 8px; border: 1px solid #cbd5e1;">
          </div>
          {% endif %}
          <label>Replace Image (Optional - PNG, JPG, WEBP, GIF)
            <input type="file" name="image" accept=".png,.jpg,.jpeg,.webp,.gif,image/*">
          </label>
          <label style="display: flex; align-items: center; gap: 0.5rem;">
            <input type="checkbox" name="published" {% if item.published %}checked{% endif %}> Published on site
          </label>
          <div style="display: flex; gap: 0.6rem; flex-wrap: wrap;">
            <button class="button" type="submit">Save Changes</button>
            <a class="button secondary" href="{{ url_for('admin_dashboard') }}" style="text-decoration: none;">Back to Admin</a>
          </div>
        </form>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(tpl, title=f"Edit {item['title']} — Suma Capital Venture", item=item)


@app.route("/admin/listing/<int:item_id>/toggle", methods=["POST"])
@admin_required
def toggle_listing(item_id: int) -> Response:
    with db() as con:
        item = con.execute("SELECT id, published FROM listings WHERE id=?", (item_id,)).fetchone()
        if item:
            new_pub = 0 if item["published"] else 1
            con.execute("UPDATE listings SET published=? WHERE id=?", (new_pub, item_id))
    flash("Plan visibility updated.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/listing/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_listing(item_id: int) -> Response:
    with db() as con:
        con.execute("DELETE FROM listings WHERE id=?", (item_id,))
    flash("Plan removed.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/investment/<int:inv_id>/status", methods=["POST"])
@admin_required
def update_investment_status(inv_id: int) -> Response:
    new_status = (request.form.get("status") or "").strip().lower()
    if new_status not in {"approved", "rejected", "pending"}:
        flash("Invalid status.")
        return redirect(url_for("admin_dashboard"))

    with db() as con:
        inv = con.execute(
            """
            SELECT inv.*, u.name AS member_name, u.email AS member_email
            FROM investments inv
            LEFT JOIN users u ON u.id = inv.user_id
            WHERE inv.id=?
            """,
            (inv_id,),
        ).fetchone()
        if not inv:
            flash("Investment request not found.")
            return redirect(url_for("admin_dashboard"))
        con.execute("UPDATE investments SET status=? WHERE id=?", (new_status, inv_id))

    if inv["member_email"]:
        send_notification_email(
            to_email=inv["member_email"],
            to_name=inv["member_name"] or "",
            subject=f"Investment Request {new_status.title()} — Suma Capital Venture",
            body=(
                f"Hello {inv['member_name'] or 'Member'},\n\n"
                f"Your investment request for {inv['plan_title']} ({inv['amount']} via {inv['crypto']}) "
                f"is now {new_status.upper()}.\n\n"
                f"— Suma Capital Venture"
            ),
        )

    flash(f"Investment request marked as {new_status}.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/withdrawal/<int:wd_id>/status", methods=["POST"])
@admin_required
def update_withdrawal_status(wd_id: int) -> Response:
    new_status = (request.form.get("status") or "").strip().lower()
    if new_status not in {"approved", "rejected", "pending"}:
        flash("Invalid status.")
        return redirect(url_for("admin_dashboard"))

    with db() as con:
        wd = con.execute(
            """
            SELECT wd.*, u.name AS member_name, u.email AS member_email
            FROM withdrawals wd
            LEFT JOIN users u ON u.id = wd.user_id
            WHERE wd.id=?
            """,
            (wd_id,),
        ).fetchone()
        if not wd:
            flash("Withdrawal request not found.")
            return redirect(url_for("admin_dashboard"))
        con.execute("UPDATE withdrawals SET status=? WHERE id=?", (new_status, wd_id))

    if wd["member_email"]:
        send_notification_email(
            to_email=wd["member_email"],
            to_name=wd["member_name"] or "",
            subject=f"Withdrawal Request {new_status.title()} — Suma Capital Venture",
            body=(
                f"Hello {wd['member_name'] or 'Member'},\n\n"
                f"Your withdrawal request of {wd['amount']} ({wd['asset']}) to {wd['destination_address']} "
                f"is now {new_status.upper()}.\n\n"
                f"— Suma Capital Venture"
            ),
        )

    flash(f"Withdrawal request marked as {new_status}.")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/member/<int:member_id>/toggle", methods=["POST"])
@admin_required
def toggle_member_status(member_id: int) -> Response:
    member = None
    next_status = "active"
    with db() as con:
        member = con.execute("SELECT id, name, email, status FROM users WHERE id=?", (member_id,)).fetchone()
        if member:
            current = (member["status"] or "active").lower()
            next_status = "suspended" if current == "active" else "active"
            con.execute("UPDATE users SET status=? WHERE id=?", (next_status, member_id))

    if member and member["email"]:
        send_notification_email(
            to_email=member["email"],
            to_name=member["name"] or "",
            subject=f"Account Status Update: {next_status.title()} — Suma Capital Venture",
            body=(
                f"Hello {member['name'] or 'Member'},\n\n"
                f"Your Suma Capital Venture account status has been updated to: {next_status.upper()}.\n\n"
                f"If you have any questions, please reach out to our support team.\n\n"
                f"— Suma Capital Venture"
            ),
        )

    flash("Member account status updated.")
    return redirect(url_for("admin_dashboard"))


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "5000"))
    debug = _env_flag("FLASK_DEBUG", default=False)
    app.run(host="0.0.0.0", port=port, debug=debug)
