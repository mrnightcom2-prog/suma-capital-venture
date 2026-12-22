import os
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    render_template_string,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = (
    Path("/tmp")
    if (os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    else BASE_DIR
)
DB_PATH = DATA_DIR / "suma_capital.db"

WALLET_ADDRESSES = {
    "Bitcoin (BTC)": os.environ.get("BTC_WALLET", "YOUR_BTC_WALLET_ADDRESS_HERE"),
    "Ethereum (ETH)": os.environ.get("ETH_WALLET", "YOUR_ETH_WALLET_ADDRESS_HERE"),
    "Tether (USDT)": os.environ.get("USDT_WALLET", "YOUR_USDT_TRC20_WALLET_ADDRESS_HERE"),
}

PLANS = [
    {
        "slug": "sc-foundation",
        "title": "SC Foundation",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Entry-level structured capital plan built for steady short-term growth.",
    },
    {
        "slug": "sc-growth",
        "title": "SC Growth",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Balanced growth package designed to scale your portfolio with clear terms.",
    },
    {
        "slug": "sc-premium",
        "title": "SC Premium",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Higher-tier capital package for investors looking for expanded allocations.",
    },
    {
        "slug": "sc-real-estate-select",
        "title": "SC Real Estate – Select",
        "tier": "Real Estate",
        "roi_label": "10% Monthly Profit",
        "description": "Property-backed portfolio option delivering recurring monthly profit targets.",
    },
    {
        "slug": "sc-real-estate-elite",
        "title": "SC Real Estate – Elite",
        "tier": "Real Estate",
        "roi_label": "10% Monthly Profit",
        "description": "Flagship real estate allocation structured for consistent monthly returns.",
    },
]

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-in-production")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_db() as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                referral_code TEXT UNIQUE,
                referred_by INTEGER,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                FOREIGN KEY (referred_by) REFERENCES users (id)
            )
            """
        )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS investments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                plan_title TEXT NOT NULL,
                amount TEXT NOT NULL,
                payment_method TEXT NOT NULL,
                tx_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
            """
        )


init_db()


def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please log in to continue.")
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped


def get_plan_by_slug(slug: str | None):
    if not slug:
        return PLANS[0]
    for plan in PLANS:
        if plan["slug"] == slug:
            return plan
    return PLANS[0]


@app.route("/")
def home():
    return render_template("home.html", plans=PLANS)


@app.route("/plans")
def plans_page():
    cards = []
    for p in PLANS:
        cards.append(
            f"""
            <article class="surface-card" style="padding:22px;display:flex;flex-direction:column;gap:10px;">
              <span style="font-size:0.8rem;font-weight:700;text-transform:uppercase;color:var(--gold-soft);">{p['tier']}</span>
              <h2 style="margin:0;color:#ffffff;font-size:1.25rem;">{p['title']}</h2>
              <div style="font-weight:800;color:var(--emerald-bright);">Est. Profit: {p['roi_label']}</div>
              <p style="margin:0;color:var(--text-muted);flex:1;">{p['description']}</p>
              <a href="{{{{ url_for('checkout', plan_slug='{p['slug']}') }}}}" class="nav-link nav-cta" style="text-align:center;margin-top:8px;">Invest in Plan</a>
            </article>
            """
        )

    template_src = """
    {% extends "base.html" %}
    {% block title %}Plans | Suma Capital Venture{% endblock %}
    {% block content %}
      <section style="margin-bottom:22px;">
        <h1 style="margin:0 0 6px;color:#ffffff;">Investment Plans</h1>
        <p style="margin:0;color:var(--text-muted);">First 3 core plans offer 10% Profit; Real Estate plans offer 10% Monthly Profit.</p>
      </section>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:18px;">
        """ + "".join(cards) + """
      </div>
    {% endblock %}
    """
    return render_template_string(template_src)


@app.route("/dashboard")
@login_required
def member_dashboard():
    user_id = session["user_id"]
    with get_db() as con:
        user = con.execute(
            "SELECT id, name, email, referral_code, status, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        investments = con.execute(
            """
            SELECT id, plan_title, amount, payment_method, tx_hash, status, created_at
            FROM investments
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall()
    return render_template("member.html", user=user, investments=investments)


@app.route("/checkout", methods=["GET", "POST"])
@app.route("/checkout/<plan_slug>", methods=["GET", "POST"])
@login_required
def checkout(plan_slug=None):
    selected_slug = request.args.get("plan") or plan_slug
    plan = get_plan_by_slug(selected_slug)

    if request.method == "POST":
        raw_amount = (request.form.get("amount") or "").strip()
        payment_method = (request.form.get("payment_method") or "Bitcoin (BTC)").strip()
        tx_hash = (request.form.get("tx_hash") or "").strip()

        if not raw_amount or not tx_hash:
            flash("Please enter both an investment amount and a transaction hash/reference.")
            return render_template("checkout.html", plan=plan, wallets=WALLET_ADDRESSES)

        formatted_amount = f"${raw_amount}" if not raw_amount.startswith("$") else raw_amount
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        with get_db() as con:
            con.execute(
                """
                INSERT INTO investments (user_id, plan_title, amount, payment_method, tx_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    session["user_id"],
                    plan["title"],
                    formatted_amount,
                    payment_method,
                    tx_hash,
                    now_str,
                ),
            )

        flash(f"Investment submitted for {plan['title']} ({formatted_amount}). Status: Pending review.")
        return redirect(url_for("member_dashboard"))

    return render_template("checkout.html", plan=plan, wallets=WALLET_ADDRESSES)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        with get_db() as con:
            user = con.execute(
                "SELECT id, name, email, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            flash(f"Welcome back, {user['name']}!")
            next_url = request.args.get("next") or url_for("member_dashboard")
            return redirect(next_url)

        flash("Invalid email or password.")

    login_src = """
    {% extends "base.html" %}
    {% block title %}Login | Suma Capital Venture{% endblock %}
    {% block content %}
    <div class="surface-card" style="max-width:440px;margin:20px auto;padding:26px;">
      <h1 style="margin:0 0 8px;color:#ffffff;font-size:1.5rem;">Member Login</h1>
      <p style="margin:0 0 18px;color:var(--text-muted);font-size:0.92rem;">Sign in to view your investments and submit deposits.</p>
      <form method="post">
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Email Address</label>
          <input type="email" name="email" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:18px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Password</label>
          <input type="password" name="password" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <button type="submit" class="nav-link nav-cta" style="width:100%;padding:12px;border-radius:12px;font-size:1rem;cursor:pointer;">Login</button>
      </form>
      <p style="margin:16px 0 0;color:var(--text-muted);font-size:0.9rem;">New here? <a href="{{ url_for('register') }}">Create an account</a></p>
    </div>
    {% endblock %}
    """
    return render_template_string(login_src)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        ref_input = (request.form.get("referral_code") or "").strip().upper()

        if not name or not email or len(password) < 6:
            flash("Please provide your name, a valid email, and a password (at least 6 characters).")
        else:
            ref_code = secrets.token_hex(3).upper()
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            try:
                with get_db() as con:
                    referrer_id = None
                    if ref_input:
                        ref_row = con.execute(
                            "SELECT id FROM users WHERE referral_code = ?",
                            (ref_input,),
                        ).fetchone()
                        if ref_row:
                            referrer_id = ref_row["id"]

                    cur = con.execute(
                        """
                        INSERT INTO users (name, email, password_hash, referral_code, referred_by, status, created_at)
                        VALUES (?, ?, ?, ?, ?, 'active', ?)
                        """,
                        (name, email, generate_password_hash(password), ref_code, referrer_id, now_str),
                    )
                    session["user_id"] = cur.lastrowid
                    session["user_name"] = name
                flash("Account created! Welcome to Suma Capital Venture.")
                return redirect(url_for("member_dashboard"))
            except sqlite3.IntegrityError:
                flash("An account with that email already exists. Try logging in.")

    reg_src = """
    {% extends "base.html" %}
    {% block title %}Create Account | Suma Capital Venture{% endblock %}
    {% block content %}
    <div class="surface-card" style="max-width:440px;margin:20px auto;padding:26px;">
      <h1 style="margin:0 0 8px;color:#ffffff;font-size:1.5rem;">Create Account</h1>
      <p style="margin:0 0 18px;color:var(--text-muted);font-size:0.92rem;">Open your Suma Capital Venture investor account.</p>
      <form method="post">
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Full Name</label>
          <input type="text" name="name" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Email Address</label>
          <input type="email" name="email" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Password</label>
          <input type="password" name="password" required minlength="6" style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:18px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Referral Code (Optional)</label>
          <input type="text" name="referral_code" placeholder="Enter referral code if any" style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <button type="submit" class="nav-link nav-cta" style="width:100%;padding:12px;border-radius:12px;font-size:1rem;cursor:pointer;">Get Started</button>
      </form>
      <p style="margin:16px 0 0;color:var(--text-muted);font-size:0.9rem;">Already have an account? <a href="{{ url_for('login') }}">Login</a></p>
    </div>
    {% endblock %}
    """
    return render_template_string(reg_src)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
    import os
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    render_template_string,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = (
    Path("/tmp")
    if (os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    else BASE_DIR
)
DB_PATH = DATA_DIR / "suma_capital.db"

WALLET_ADDRESSES = {
    "Bitcoin (BTC)": os.environ.get("BTC_WALLET", "YOUR_BTC_WALLET_ADDRESS_HERE"),
    "Ethereum (ETH)": os.environ.get("ETH_WALLET", "YOUR_ETH_WALLET_ADDRESS_HERE"),
    "Tether (USDT)": os.environ.get("USDT_WALLET", "YOUR_USDT_TRC20_WALLET_ADDRESS_HERE"),
}

PLANS = [
    {
        "slug": "sc-foundation",
        "title": "SC Foundation",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Entry-level structured capital plan built for steady short-term growth.",
    },
    {
        "slug": "sc-growth",
        "title": "SC Growth",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Balanced growth package designed to scale your portfolio with clear terms.",
    },
    {
        "slug": "sc-premium",
        "title": "SC Premium",
        "tier": "Core Plan",
        "roi_label": "10% Profit",
        "description": "Higher-tier capital package for investors looking for expanded allocations.",
    },
    {
        "slug": "sc-real-estate-select",
        "title": "SC Real Estate – Select",
        "tier": "Real Estate",
        "roi_label": "10% Monthly Profit",
        "description": "Property-backed portfolio option delivering recurring monthly profit targets.",
    },
    {
        "slug": "sc-real-estate-elite",
        "title": "SC Real Estate – Elite",
        "tier": "Real Estate",
        "roi_label": "10% Monthly Profit",
        "description": "Flagship real estate allocation structured for consistent monthly returns.",
    },
]

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-in-production")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_db() as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                referral_code TEXT UNIQUE,
                referred_by INTEGER,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                FOREIGN KEY (referred_by) REFERENCES users (id)
            )
            """
        )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS investments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                plan_title TEXT NOT NULL,
                amount TEXT NOT NULL,
                payment_method TEXT NOT NULL,
                tx_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
            """
        )


init_db()


def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please log in to continue.")
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped


def get_plan_by_slug(slug: str | None):
    if not slug:
        return PLANS[0]
    for plan in PLANS:
        if plan["slug"] == slug:
            return plan
    return PLANS[0]


@app.route("/")
def home():
    return render_template("home.html", plans=PLANS)


@app.route("/plans")
def plans_page():
    cards = []
    for p in PLANS:
        cards.append(
            f"""
            <article class="surface-card" style="padding:22px;display:flex;flex-direction:column;gap:10px;">
              <span style="font-size:0.8rem;font-weight:700;text-transform:uppercase;color:var(--gold-soft);">{p['tier']}</span>
              <h2 style="margin:0;color:#ffffff;font-size:1.25rem;">{p['title']}</h2>
              <div style="font-weight:800;color:var(--emerald-bright);">Est. Profit: {p['roi_label']}</div>
              <p style="margin:0;color:var(--text-muted);flex:1;">{p['description']}</p>
              <a href="{{{{ url_for('checkout', plan_slug='{p['slug']}') }}}}" class="nav-link nav-cta" style="text-align:center;margin-top:8px;">Invest in Plan</a>
            </article>
            """
        )

    template_src = """
    {% extends "base.html" %}
    {% block title %}Plans | Suma Capital Venture{% endblock %}
    {% block content %}
      <section style="margin-bottom:22px;">
        <h1 style="margin:0 0 6px;color:#ffffff;">Investment Plans</h1>
        <p style="margin:0;color:var(--text-muted);">First 3 core plans offer 10% Profit; Real Estate plans offer 10% Monthly Profit.</p>
      </section>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:18px;">
        """ + "".join(cards) + """
      </div>
    {% endblock %}
    """
    return render_template_string(template_src)


@app.route("/dashboard")
@login_required
def member_dashboard():
    user_id = session["user_id"]
    with get_db() as con:
        user = con.execute(
            "SELECT id, name, email, referral_code, status, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        investments = con.execute(
            """
            SELECT id, plan_title, amount, payment_method, tx_hash, status, created_at
            FROM investments
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall()
    return render_template("member.html", user=user, investments=investments)


@app.route("/checkout", methods=["GET", "POST"])
@app.route("/checkout/<plan_slug>", methods=["GET", "POST"])
@login_required
def checkout(plan_slug=None):
    selected_slug = request.args.get("plan") or plan_slug
    plan = get_plan_by_slug(selected_slug)

    if request.method == "POST":
        raw_amount = (request.form.get("amount") or "").strip()
        payment_method = (request.form.get("payment_method") or "Bitcoin (BTC)").strip()
        tx_hash = (request.form.get("tx_hash") or "").strip()

        if not raw_amount or not tx_hash:
            flash("Please enter both an investment amount and a transaction hash/reference.")
            return render_template("checkout.html", plan=plan, wallets=WALLET_ADDRESSES)

        formatted_amount = f"${raw_amount}" if not raw_amount.startswith("$") else raw_amount
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        with get_db() as con:
            con.execute(
                """
                INSERT INTO investments (user_id, plan_title, amount, payment_method, tx_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    session["user_id"],
                    plan["title"],
                    formatted_amount,
                    payment_method,
                    tx_hash,
                    now_str,
                ),
            )

        flash(f"Investment submitted for {plan['title']} ({formatted_amount}). Status: Pending review.")
        return redirect(url_for("member_dashboard"))

    return render_template("checkout.html", plan=plan, wallets=WALLET_ADDRESSES)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        with get_db() as con:
            user = con.execute(
                "SELECT id, name, email, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            flash(f"Welcome back, {user['name']}!")
            next_url = request.args.get("next") or url_for("member_dashboard")
            return redirect(next_url)

        flash("Invalid email or password.")

    login_src = """
    {% extends "base.html" %}
    {% block title %}Login | Suma Capital Venture{% endblock %}
    {% block content %}
    <div class="surface-card" style="max-width:440px;margin:20px auto;padding:26px;">
      <h1 style="margin:0 0 8px;color:#ffffff;font-size:1.5rem;">Member Login</h1>
      <p style="margin:0 0 18px;color:var(--text-muted);font-size:0.92rem;">Sign in to view your investments and submit deposits.</p>
      <form method="post">
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Email Address</label>
          <input type="email" name="email" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:18px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Password</label>
          <input type="password" name="password" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <button type="submit" class="nav-link nav-cta" style="width:100%;padding:12px;border-radius:12px;font-size:1rem;cursor:pointer;">Login</button>
      </form>
      <p style="margin:16px 0 0;color:var(--text-muted);font-size:0.9rem;">New here? <a href="{{ url_for('register') }}">Create an account</a></p>
    </div>
    {% endblock %}
    """
    return render_template_string(login_src)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        ref_input = (request.form.get("referral_code") or "").strip().upper()

        if not name or not email or len(password) < 6:
            flash("Please provide your name, a valid email, and a password (at least 6 characters).")
        else:
            ref_code = secrets.token_hex(3).upper()
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            try:
                with get_db() as con:
                    referrer_id = None
                    if ref_input:
                        ref_row = con.execute(
                            "SELECT id FROM users WHERE referral_code = ?",
                            (ref_input,),
                        ).fetchone()
                        if ref_row:
                            referrer_id = ref_row["id"]

                    cur = con.execute(
                        """
                        INSERT INTO users (name, email, password_hash, referral_code, referred_by, status, created_at)
                        VALUES (?, ?, ?, ?, ?, 'active', ?)
                        """,
                        (name, email, generate_password_hash(password), ref_code, referrer_id, now_str),
                    )
                    session["user_id"] = cur.lastrowid
                    session["user_name"] = name
                flash("Account created! Welcome to Suma Capital Venture.")
                return redirect(url_for("member_dashboard"))
            except sqlite3.IntegrityError:
                flash("An account with that email already exists. Try logging in.")

    reg_src = """
    {% extends "base.html" %}
    {% block title %}Create Account | Suma Capital Venture{% endblock %}
    {% block content %}
    <div class="surface-card" style="max-width:440px;margin:20px auto;padding:26px;">
      <h1 style="margin:0 0 8px;color:#ffffff;font-size:1.5rem;">Create Account</h1>
      <p style="margin:0 0 18px;color:var(--text-muted);font-size:0.92rem;">Open your Suma Capital Venture investor account.</p>
      <form method="post">
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Full Name</label>
          <input type="text" name="name" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Email Address</label>
          <input type="email" name="email" required style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:14px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Password</label>
          <input type="password" name="password" required minlength="6" style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <div style="margin-bottom:18px;">
          <label style="display:block;margin-bottom:6px;color:var(--text-muted);font-weight:700;font-size:0.88rem;">Referral Code (Optional)</label>
          <input type="text" name="referral_code" placeholder="Enter referral code if any" style="width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border-soft);background:rgba(4,24,17,0.9);color:#fff;" />
        </div>
        <button type="submit" class="nav-link nav-cta" style="width:100%;padding:12px;border-radius:12px;font-size:1rem;cursor:pointer;">Get Started</button>
      </form>
      <p style="margin:16px 0 0;color:var(--text-muted);font-size:0.9rem;">Already have an account? <a href="{{ url_for('login') }}">Login</a></p>
    </div>
    {% endblock %}
    """
    return render_template_string(reg_src)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
    
