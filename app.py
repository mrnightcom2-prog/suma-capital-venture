```python
import os, sqlite3, secrets, hmac
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# Base paths and upload configuration
BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "suma_capital.db"
UPLOAD_DIR = BASE / "static" / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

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
    """Open a SQLite connection returning rows as dictionary-like objects."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Create required database tables and seed default site content."""
    try:
        with db() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
            )""")
            con.execute("""CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                price TEXT NOT NULL DEFAULT '',
                image TEXT NOT NULL DEFAULT '',
                published INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )""")
            con.execute("""CREATE TABLE IF NOT EXISTS site_content (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                headline TEXT NOT NULL,
                subheadline TEXT NOT NULL,
                about TEXT NOT NULL
            )""")
            con.execute("""INSERT OR IGNORE INTO site_content
                (id, headline, subheadline, about)
                VALUES (1, 'Thoughtful growth. Lasting value.',
                'A clear, professional home for our company and services.',
                'Suma Capital Venture is building a responsible, service-led business.')""")
            cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
            if "status" not in cols:
                con.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
    except sqlite3.Error as exc:
        app.logger.error("Database initialization warning: %s", exc)

init_db()

def csrf_token():
    """Generate or retrieve a per-session CSRF token."""
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]

@app.context_processor
def inject_csrf():
    """Make csrf_token() available in all Jinja2 templates."""
    return {"csrf_token": csrf_token}

@app.before_request
def protect_posts():
    """Validate CSRF token on all POST requests."""
    if request.method == "POST":
        supplied = request.form.get("_csrf", "")
        expected = session.get("_csrf", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400, "Invalid or expired form token. Refresh and try again.")

def admin_required(fn):
    """Restrict route access to authenticated administrators."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped

def member_required(fn):
    """Restrict route access to active logged-in members."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not user or user["status"] != "active":
            session.pop("user_id", None)
            flash("Your account is unavailable. Please contact the site administrator.")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def get_content():
    """Fetch singleton homepage content row."""
    with db() as con:
        return con.execute("SELECT * FROM site_content WHERE id=1").fetchone()

@app.route("/")
def home():
    """Render homepage with published investment/service listings."""
    with db() as con:
        listings = con.execute("SELECT * FROM listings WHERE published=1 ORDER BY id DESC").fetchall()
    return render_template("home.html", content=get_content(), listings=listings)

@app.route("/register", methods=["GET", "POST"])
def register():
    """Handle new member account registration."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 10:
            flash("Enter your name and email. Passwords must be at least 10 characters.")
            return render_template("register.html")
        try:
            with db() as con:
                con.execute(
                    "INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
                    (name, email, generate_password_hash(password), datetime.now(timezone.utc).isoformat()),
                )
            flash("Account created. You can now log in.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("An account with that email already exists.")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing active member."""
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
    """Clear user session and return to homepage."""
    session.clear()
    return redirect(url_for("home"))

@app.route("/member")
@member_required
def member_dashboard():
    """Display member profile overview and account controls."""
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        count = con.execute("SELECT COUNT(*) FROM listings WHERE published=1").fetchone()[0]
    return render_template("member.html", user=user, listing_count=count)

@app.route("/member/profile", methods=["POST"])
@member_required
def update_profile():
    """Update authenticated member's display name."""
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
    """Update authenticated member's password after verifying current password."""
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not check_password_hash(user["password_hash"], current):
            flash("Current password is incorrect.")
        elif len(new) < 10:
            flash("New password must be at least 10 characters.")
        else:
            con.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (generate_password_hash(new), session["user_id"]),
            )
            flash("Password changed.")
    return redirect(url_for("member_dashboard"))

@app.route("/checkout")
@app.route("/checkout/<int:item_id>")
def checkout(item_id=None):
    """Render checkout page for a selected listing or default investment plan."""
    p = ("Investment Plan", "Crypto Investment", "Suma Capital Venture", "$0.00")
    if item_id is not None:
        with db() as con:
            item = con.execute(
                "SELECT title, description, price FROM listings WHERE id=? AND published=1",
                (item_id,),
            ).fetchone()
        if item:
            p = (item["title"], item["description"], "Crypto Investment", item["price"] or "$0.00")
    return render_template("checkout.html", p=p)

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Authenticate administrator using environment variables."""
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
    """Log out administrator."""
    session.clear()
    return redirect(url_for("home"))

@app.route("/admin")
@admin_required
def admin_dashboard():
    """Render admin dashboard with members, listings, and site content."""
    with db() as con:
        users = con.execute("SELECT id,name,email,created_at,status FROM users ORDER BY id DESC").fetchall()
        listings = con.execute("SELECT * FROM listings ORDER BY id DESC").fetchall()
        total = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active = con.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
    return render_template(
        "admin.html",
        users=users,
        listings=listings,
        total=total,
        active=active,
        content=get_content(),
    )

def allowed_file(filename):
    """Return True if filename has an allowed image extension."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route("/admin/listing", methods=["POST"])
@admin_required
def add_listing():
    """Create a new published or draft listing from the admin dashboard."""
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
    """Delete a listing and remove its uploaded image if present."""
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
    """Toggle published status of a listing."""
    with db() as con:
        con.execute(
            "UPDATE listings SET published=CASE published WHEN 1 THEN 0 ELSE 1 END WHERE id=?",
            (item_id,),
        )
    flash("Listing visibility updated.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/content", methods=["POST"])
@admin_required
def update_content():
    """Update homepage hero and about text."""
    headline = request.form.get("headline", "").strip()
    subheadline = request.form.get("subheadline", "").strip()
    about = request.form.get("about", "").strip()
    if headline and subheadline and about:
        with db() as con:
            con.execute(
                "UPDATE site_content SET headline=?,subheadline=?,about=? WHERE id=1",
                (headline, subheadline, about),
            )
        flash("Homepage content updated.")
    else:
        flash("All homepage content fields are required.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/user/<int:user_id>/status", methods=["POST"])
@admin_required
def update_user_status(user_id):
    """Set a member account to active or suspended."""
    status = request.form.get("status")
    if status not in {"active", "suspended"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))
    flash("Member status updated.")
    return redirect(url_for("admin_dashboard"))

@app.errorhandler(400)
def bad_request(error):
    """Render custom error page for HTTP 400 responses."""
    return render_template("error.html", code=400, message=getattr(error, "description", "Bad request")), 400

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")
```
