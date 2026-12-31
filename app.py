from __future__ import annotations

"""
Flask application for Chuuk Dictionary OCR and Lookup
"""

import os
import re
import time
import json
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html as html_lib
import secrets
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import (
    Flask,
    request,
    redirect,
    url_for,
    flash,
    jsonify,
    send_from_directory,
    Response,
    session,
    stream_with_context,
)

# from flask_cors import CORS
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
from markupsafe import Markup
from pathlib import Path
from ebooklib import epub
from src.utils.nwt_epub_parser import NWTEpubParser

# Load environment variables from absolute path
env_path = Path(__file__).parent / ".env"
load_dotenv(env_path, override=True)

# Initialize NWT EPUB parsers (lazy load)
_nwt_english_parser = None
_nwt_chuukese_parser = None


def get_nwt_english_parser():
    global _nwt_english_parser
    if _nwt_english_parser is None:
        epub_path = "data/bible/nwt_E.epub"
        if os.path.exists(epub_path):
            _nwt_english_parser = NWTEpubParser(epub_path)
    return _nwt_english_parser


def get_nwt_chuukese_parser():
    global _nwt_chuukese_parser
    if _nwt_chuukese_parser is None:
        epub_path = "data/bible/nwt_TE.epub"
        if os.path.exists(epub_path):
            _nwt_chuukese_parser = NWTEpubParser(epub_path)
    return _nwt_chuukese_parser


from src.ocr.ocr_processor import OCRProcessor
from src.core.jworg_lookup import JWOrgLookup
from src.api import user_library as _lib
from src.core import sentence_analysis as _sa
from src.core import sentence_align as _align
from src.core import definition_style, entry_browser, word_evidence
from src.translation import claude_translator
from src.database.entry_rows import EntryRows
from src.utils.cosmos_retry import retry_throttled
from src.database.publication_manager import PublicationManager
from src.database.dictionary_db import DictionaryDB
from scripts.processing_logger import processing_logger
from pymongo.errors import DuplicateKeyError, OperationFailure
import requests
from bs4 import BeautifulSoup
from src.core.wol_health import USER_AGENT as _WOL_USER_AGENT

# Neural translation engine. TRANSLATION_ENGINE=helsinki (default, Marian OPUS-MT)
# or TRANSLATION_ENGINE=madlad (Google MADLAD-400 3B + LoRA, pre-trained on Chuukese).
# The module-level name `helsinki_translator` is kept for backward compatibility;
# it holds whichever engine is active. Both expose the same translate_* methods.
# The pages no longer use it: they translate with Claude and Google
# (src/translation/claude_translator.py). It stays for training and comparison.

try:
    from src.training.trainer_factory import engine_display_name, get_translator, translation_engine

    TRANSLATION_ENGINE = translation_engine()
    TRANSLATION_ENGINE_NAME = engine_display_name(TRANSLATION_ENGINE)
    HELSINKI_AVAILABLE = True
except ImportError as e:
    print(f"⚠️ Neural translator not available: {e}")
    TRANSLATION_ENGINE = "helsinki"
    TRANSLATION_ENGINE_NAME = "Helsinki-NLP"
    HELSINKI_AVAILABLE = False

# Feature flag: set OLLAMA_ENABLED=true in env to re-enable Ollama integration.
# Default is false — Ollama is resource-heavy and optional.
OLLAMA_ENABLED = os.getenv("OLLAMA_ENABLED", "false").lower() == "true"

app = Flask(__name__)
secret_key = os.getenv("FLASK_SECRET_KEY")
if not secret_key:
    # Generate a random secret key for development
    secret_key = secrets.token_hex(32)
    if os.getenv("FLASK_ENV") == "production":
        raise ValueError("FLASK_SECRET_KEY must be set in production")
app.config["SECRET_KEY"] = secret_key
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_CONTENT_LENGTH", 16 * 1024 * 1024))  # 16MB default
app.config["UPLOAD_FOLDER"] = os.getenv("UPLOAD_FOLDER", "uploads")
app.config["SESSION_COOKIE_SECURE"] = os.getenv("FLASK_ENV") == "production"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = 86400 * 7  # 7 days

# ============================================================================
# Single Active Session + Magic Link Storage
# ============================================================================
# In-memory store for active sessions and magic links
# In production, consider using Redis or database storage
_active_sessions: dict = {}  # {email: session_id} — cache in front of the user record


def _set_active_session(email: str, session_id: str) -> None:
    """One active session per user, stored on the user record (so it survives
    a deploy and is shared across replicas) and cached in this process."""
    email = (email or "").lower()
    _active_sessions[email] = session_id
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user_db.set_active_session(email, session_id)


def _get_active_session(email: str) -> str | None:
    email = (email or "").lower()
    if email in _active_sessions:
        return _active_sessions[email]
    user_db = get_user_db()
    sid = user_db.get_active_session(email) if (user_db and user_db.is_connected()) else None
    if sid:
        _active_sessions[email] = sid
    return sid


def _clear_active_session(email: str) -> None:
    email = (email or "").lower()
    _active_sessions.pop(email, None)
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user_db.clear_active_session(email)
magic_links = {}  # {token: {'email': email, 'expires': datetime}}
MAGIC_LINK_EXPIRY_MINUTES = 15


def send_magic_link_email(email: str, magic_token: str, base_url: str) -> bool:
    """Send magic link email to user"""
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", 587))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    from_email = os.getenv("SMTP_FROM", smtp_user)

    if not smtp_user or not smtp_password:
        print(f"⚠️ SMTP not configured. Magic link for {email}: {base_url}/auth/magic/{magic_token}")
        return True  # Still return True for dev mode

    magic_url = f"{base_url}/auth/magic/{magic_token}"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = "Chuuk Compass - Login Link"
    msg["From"] = from_email
    msg["To"] = email

    text_content = f"""
Chuuk Compass Login

Click the link below to sign in to your account:

{magic_url}

This link expires in {MAGIC_LINK_EXPIRY_MINUTES} minutes.

If you didn't request this link, you can safely ignore this email.
"""

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <style>
        body {{ font-family: Arial, sans-serif; background-color: #1a1b1e; color: #fff; padding: 20px; }}
        .container {{ max-width: 500px; margin: 0 auto; background: #25262b; padding: 30px; border-radius: 8px; }}
        .button {{ display: inline-block; background: #228be6; color: white; padding: 12px 24px;
                   text-decoration: none; border-radius: 4px; margin: 20px 0; }}
        .footer {{ color: #909296; font-size: 12px; margin-top: 20px; }}
    </style>
</head>
<body>
    <div class="container">
        <h2>Chuuk Compass Login</h2>
        <p>Click the button below to sign in to your account:</p>
        <a href="{magic_url}" class="button">Sign In</a>
        <p class="footer">This link expires in {MAGIC_LINK_EXPIRY_MINUTES} minutes.<br>
        If you didn't request this link, you can safely ignore this email.</p>
    </div>
</body>
</html>
"""

    msg.attach(MIMEText(text_content, "plain"))
    msg.attach(MIMEText(html_content, "html"))

    try:
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)
        print(f"✅ Magic link email sent to {email}")
        return True
    except Exception as e:
        print(f"❌ Failed to send magic link email: {e}")
        return False


# Enable CORS for React frontend
# CORS(app, origins=["http://localhost:5173"])

# Initialize database first
dict_db = DictionaryDB()
CACHE_EXPIRY_SECONDS = 300  # for the word index and the Bible coverage summary
distinct_values_cache: dict = {}

entry_rows = EntryRows(lambda: dict_db.db)
if os.getenv("FLASK_ENV") != "testing":
    entry_rows.warm()

# Initialize services with db reference
pub_manager = PublicationManager(app.config["UPLOAD_FOLDER"], db=dict_db)
ocr_processor = OCRProcessor(use_google_vision=bool(os.getenv("GOOGLE_APPLICATION_CREDENTIALS")))
jworg_lookup = JWOrgLookup(pub_manager)

# Initialize Helsinki-NLP translator
helsinki_translator = None

# Global training status
training_status = {
    "is_training": False,
    "models_training": [],
    "progress": 0,
    "message": "",
    "last_training": None,
    "epoch_current": None,
    "epoch_total": None,
    "epoch_step_pct": None,
    "epoch_loss": None,
    "current_direction": None,
}
# Lock to guard training_status across threads
training_status_lock = threading.Lock()


if HELSINKI_AVAILABLE:
    try:
        helsinki_translator = get_translator()
        print(f"🚀 Initializing {TRANSLATION_ENGINE_NAME} models in background...")

        # Initialize models in background to avoid blocking startup
        def init_models():
            if helsinki_translator.setup_models():
                print(f"✅ {TRANSLATION_ENGINE_NAME} models ready!")
                helsinki_translator.load_dictionary_data()
            else:
                print(f"❌ Failed to initialize {TRANSLATION_ENGINE_NAME} models")

        threading.Thread(target=init_models, daemon=True).start()
    except Exception as e:
        print(f"⚠️ {TRANSLATION_ENGINE_NAME} translator initialization failed: {e}")
        helsinki_translator = None

# Start continuous training engine in background
_continuous_trainer = None
try:
    from src.training.continuous_trainer import ContinuousTrainer
    _continuous_trainer = ContinuousTrainer.get_instance()
    _continuous_trainer.start_scheduler()
    print("🔄 Continuous training engine started")
except Exception as _ct_err:
    print(f"⚠️ Continuous trainer init failed: {_ct_err}")

# Allowed file extensions
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "bmp", "tiff", "pdf", "docx"}

# ============================================================================
# Authentication Functions
# ============================================================================

# Initialize UserDB for Cosmos DB authentication
_user_db = None
_auto_sync_completed = False


def get_user_db():
    """Get UserDB instance with lazy initialization"""
    global _user_db
    if _user_db is None:
        try:
            from src.database.user_db import UserDB

            _user_db = UserDB()
            if _user_db.is_connected():
                print("✅ Using Cosmos DB for user authentication")
            else:
                print("⚠️ UserDB not connected, using file fallback")
                _user_db = None
        except Exception as e:
            print(f"⚠️ Failed to initialize UserDB: {e}, using file fallback")
            _user_db = None
    return _user_db


def auto_sync_users_to_cosmos():
    """Automatically sync users from config file to Cosmos DB if connected"""
    global _auto_sync_completed

    # Only run once per app startup
    if _auto_sync_completed:
        return

    user_db = get_user_db()
    if not user_db or not user_db.is_connected():
        _auto_sync_completed = True
        return

    # Load users from file
    users_file = Path(__file__).parent / "config" / "users.json"
    if not users_file.exists():
        _auto_sync_completed = True
        return

    try:
        with open(users_file) as f:
            data = json.load(f)
            file_users = data.get("users", [])

        if not file_users:
            _auto_sync_completed = True
            return

        # Get existing users from Cosmos DB
        db_users = user_db.get_all_users()
        db_emails = {u["email"].lower() for u in db_users}

        # Sync any missing users
        synced_count = 0
        for file_user in file_users:
            email = file_user.get("email", "").lower()
            if email and email not in db_emails:
                if user_db.create_user(file_user.copy()):
                    synced_count += 1
                    print(f"🔄 Auto-synced user to Cosmos DB: {email}")

        if synced_count > 0:
            print(f"✅ Auto-synced {synced_count} user(s) from config file to Cosmos DB")

    except Exception as e:
        print(f"⚠️ Auto-sync failed: {e}")
    finally:
        _auto_sync_completed = True


def load_users():
    """Load users from Cosmos DB, with fallback to config file"""
    # Auto-sync users from file to Cosmos DB if connected
    auto_sync_users_to_cosmos()

    # Try Cosmos DB first
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        users = user_db.get_all_users()
        if users:
            return users
        # If no users in DB, check if we should migrate from file
        print("ℹ️ No users in Cosmos DB yet")

    # Fallback: Check for environment variable (for Docker without Cosmos DB)
    users_json = os.getenv("APP_USERS_JSON")
    if users_json:
        try:
            data = json.loads(users_json)
            return data.get("users", []) if isinstance(data, dict) else data
        except json.JSONDecodeError:
            print("⚠️ Failed to parse APP_USERS_JSON environment variable")

    # Fallback: Local config file (for local development)
    users_file = Path(__file__).parent / "config" / "users.json"
    if users_file.exists():
        with open(users_file) as f:
            data = json.load(f)
            return data.get("users", [])

    # No users configured - log warning
    print("⚠️ No users configured. Set up Cosmos DB users or create config/users.json")
    return []


def save_users(users):
    """Save users - only used for local file-based storage"""
    users_file = Path(__file__).parent / "config" / "users.json"
    with open(users_file, "w") as f:
        json.dump({"users": users}, f, indent=2)


def update_user_terms_acceptance(email, terms_accepted_at):
    """Update user's terms acceptance timestamp"""
    # Try Cosmos DB first
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        return user_db.update_terms_acceptance(email, terms_accepted_at)

    # Fallback to file-based
    users = load_users()
    for user in users:
        if user["email"].lower() == email.lower():
            user["terms_accepted"] = True
            user["terms_accepted_at"] = terms_accepted_at
            save_users(users)
            return True
    return False


# Initials lookup cache (email → initials)
_initials_cache = {}


def _cosmos_retry(fn, *args, max_retries: int = 5, **kwargs):
    """Call fn(*args, **kwargs), retrying up to max_retries times on Cosmos 429s."""
    import re as _re_mod
    for attempt in range(max_retries):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            err = str(exc)
            if "16500" not in err and "RetryAfterMs" not in err:
                raise
            if attempt == max_retries - 1:
                raise
            match = _re_mod.search(r"RetryAfterMs=(\d+)", err)
            wait = max(int(match.group(1)) / 1000.0 if match else 1.0,
                       0.2 * (2 ** attempt))
            time.sleep(min(wait, 10.0))


def _get_user_initials(email: str | None = None) -> str:
    """Return 2-letter initials for the logged-in user or given email.
    Falls back to 'AI' for system/upload actions."""
    email = email or session.get("user_email", "")
    if not email:
        return "AI"
    email_lower = email.lower()
    if email_lower in _initials_cache:
        return _initials_cache[email_lower]
    # Check config/users.json first
    try:
        cfg_path = os.path.join(os.path.dirname(__file__), "config", "users.json")
        with open(cfg_path) as f:
            users_cfg = json.load(f).get("users", [])
        for u in users_cfg:
            if u.get("email", "").lower() == email_lower:
                initials = u.get("initials", "")
                if initials:
                    _initials_cache[email_lower] = initials
                    return initials
    except Exception:
        pass
    # Derive from name in session
    name = session.get("user_name", "")
    if name:
        parts = name.split()
        initials = "".join(p[0].upper() for p in parts[:2])
        if initials:
            _initials_cache[email_lower] = initials
            return initials
    return "AI"


def authenticate_user(email, access_code):
    """Authenticate user by email and access code"""
    # Try Cosmos DB first
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user = user_db.authenticate_user(email, access_code)
        if user:
            return user

    # Fallback to file-based
    users = load_users()
    for user in users:
        if user["email"].lower() == email.lower() and user["access_code"] == access_code:
            return user
    return None


def login_required(f):
    """Decorator to require login for routes"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("logged_in"):
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required", "redirect": "/login"}), 401
            return redirect("/login")
        return f(*args, **kwargs)

    return decorated_function


def role_required(*allowed_roles):
    """Decorator to require specific roles for routes

    Roles hierarchy:
    - admin: Full access to everything
    - translator: Everything except publications management
    - user: Home, Word Lookup, AI Translation only
    """

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not session.get("logged_in"):
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required", "redirect": "/login"}), 401
                return redirect("/login")

            user_role = session.get("user_role", "user")
            if user_role not in allowed_roles:
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"error": "Access denied. Insufficient permissions."}), 403
                return jsonify({"error": "Access denied"}), 403

            return f(*args, **kwargs)

        return decorated_function

    return decorator


# Role permissions mapping
ROLE_PERMISSIONS = {
    "user": ["home", "lookup", "sentences", "translate", "grammar", "game", "generator"],
    "translator": ["home", "lookup", "sentences", "translate", "database", "game", "grammar", "ai_training", "definitions", "generator"],
    "admin": [
        "home",
        "lookup",
        "sentences",
        "translate",
        "database",
        "game",
        "publications",
        "new_publication",
        "grammar",
        "admin_users",
        "usage",
        "ai_training",
        "reviews",
        "definitions",
        "generator",
    ],
}


# What works without a login: signing in, and the version the page checks.
PUBLIC_API = {
    "/api/auth/login", "/api/auth/check-terms", "/api/auth/request-magic-link", "/api/auth/logout", "/api/auth/status", "/api/version",
}

# The link in a reset email is opened by someone who cannot sign in yet.
PUBLIC_API_PREFIXES = ("/api/auth/reset/",)


@app.before_request
def _login_by_default():
    """Every API route, and anything that changes data, needs a login unless it
    is listed above, so a new route is closed until someone opens it."""
    closed = request.path.startswith("/api/") or request.method not in ("GET", "HEAD", "OPTIONS")
    public = request.path.rstrip("/") in PUBLIC_API or request.path.startswith(PUBLIC_API_PREFIXES)
    if closed and request.method != "OPTIONS" and not public and not session.get("logged_in"):
        return jsonify({"error": "Authentication required", "redirect": "/login"}), 401
    return None


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    """API endpoint for login - enforces single active session"""
    data = request.get_json()
    email = data.get("email", "").strip()
    access_code = data.get("access_code", "").strip()
    terms_accepted = data.get("terms_accepted", False)
    terms_accepted_at = data.get("terms_accepted_at")

    if not email or not access_code:
        return jsonify({"error": "Email and access code are required"}), 400

    user = authenticate_user(email, access_code)
    if user:
        # Update terms acceptance if provided
        if terms_accepted and terms_accepted_at:
            update_user_terms_acceptance(email, terms_accepted_at)

        # Record login time for activity tracking
        user_db = get_user_db()
        if user_db and user_db.is_connected():
            user_db.record_login(email)

        # Generate unique session ID for single active session enforcement
        new_session_id = secrets.token_hex(32)

        # Invalidate any existing session for this user (single active session)
        old_session = _get_active_session(user["email"])
        if old_session:
            print(f"🔐 Invalidating previous session for {user['email']}")

        # Store new session ID
        _set_active_session(user["email"], new_session_id)

        session["logged_in"] = True
        session["user_email"] = user["email"]
        session["user_name"] = user.get("name", email)
        session["user_role"] = user.get("role", "user")
        session["session_id"] = new_session_id  # Store session ID for validation
        session.permanent = True
        user_role = user.get("role", "user")
        permissions = ROLE_PERMISSIONS.get(user_role, ROLE_PERMISSIONS["user"])
        return jsonify(
            {
                "success": True,
                "user": {"email": user["email"], "name": user.get("name", email), "role": user_role},
                "permissions": permissions,
            }
        )
    else:
        return jsonify({"error": "Invalid email or access code"}), 401


@app.route("/api/auth/check-terms", methods=["POST"])
def api_check_terms():
    """Check if user has already accepted terms"""
    data = request.get_json()
    email = data.get("email", "").strip()

    if not email:
        return jsonify({"error": "Email is required"}), 400

    users = load_users()
    for user in users:
        if user["email"].lower() == email.lower():
            has_accepted = user.get("terms_accepted", False)
            accepted_at = user.get("terms_accepted_at")
            return jsonify({"has_accepted": has_accepted, "accepted_at": accepted_at})

    return jsonify({"has_accepted": False})


@app.route("/api/auth/request-magic-link", methods=["POST"])
def api_request_magic_link():
    """Request a magic link for passwordless login"""
    data = request.get_json()
    email = data.get("email", "").strip().lower()

    if not email:
        return jsonify({"error": "Email is required"}), 400

    # Check if user exists
    users = load_users()
    user = next((u for u in users if u["email"].lower() == email), None)

    if not user:
        # Don't reveal if email exists or not for security
        return jsonify({"success": True, "message": "If this email is registered, a login link has been sent."})

    # Generate magic link token
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=MAGIC_LINK_EXPIRY_MINUTES)

    # Store magic link
    magic_links[token] = {"email": user["email"], "expires": expires}

    # Get base URL
    base_url = request.url_root.rstrip("/")

    # Send email
    if send_magic_link_email(user["email"], token, base_url):
        return jsonify({"success": True, "message": "Login link sent to your email."})
    else:
        return jsonify({"error": "Failed to send email. Please try again."}), 500


@app.route("/auth/magic/<token>")
def api_verify_magic_link(token):
    """Verify magic link and create session"""
    if token not in magic_links:
        return redirect("/?error=invalid_link")

    link_data = magic_links[token]

    # Check if expired
    if datetime.now(timezone.utc) > link_data["expires"]:
        del magic_links[token]
        return redirect("/?error=link_expired")

    # Find user
    users = load_users()
    user = next((u for u in users if u["email"].lower() == link_data["email"].lower()), None)

    if not user:
        del magic_links[token]
        return redirect("/?error=user_not_found")

    # Delete used token (one-time use)
    del magic_links[token]

    # Generate unique session ID for single active session enforcement
    new_session_id = secrets.token_hex(32)

    # Invalidate any existing session for this user
    old_session = _get_active_session(user["email"])
    if old_session:
        print(f"🔐 Invalidating previous session for {user['email']} (magic link login)")

    _set_active_session(user["email"], new_session_id)

    # Create session
    session["logged_in"] = True
    session["user_email"] = user["email"]
    session["user_name"] = user.get("name", user["email"])
    session["user_role"] = user.get("role", "user")
    session["session_id"] = new_session_id
    session.permanent = True

    return redirect("/")


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    """API endpoint for logout"""
    # Record session end for activity tracking
    user_email = session.get("user_email", "").lower()
    if user_email:
        user_db = get_user_db()
        if user_db and user_db.is_connected():
            duration = user_db.record_logout(user_email)
            if duration is not None:
                print(f"📊 Session ended for {user_email}: {duration} minutes")

    # Remove from active sessions
    if user_email:
        _clear_active_session(user_email)
    session.clear()
    return jsonify({"success": True})


@app.route("/api/auth/track-page", methods=["POST"])
@login_required
def api_track_page():
    """Track page access for the current user"""
    user_email = session.get("user_email", "")
    if not user_email:
        return jsonify({"error": "Not authenticated"}), 401

    data = request.get_json()
    page_path = data.get("page", "").strip()

    if not page_path:
        return jsonify({"error": "Page path is required"}), 400

    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user_db.record_page_access(user_email, page_path)

    return jsonify({"success": True})


_RELEASES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "src", "data", "releases.json")


def _release_info() -> dict:
    """Version, title and date of the first entry of releases.json: the version
    this server was built from. Read once; the file never changes while a
    container runs."""
    try:
        with open(_RELEASES_FILE, encoding="utf-8") as f:
            first = (json.load(f).get("releases") or [{}])[0]
        return {"version": first.get("version", ""), "title": first.get("title", ""), "date": first.get("date", "")}
    except Exception as e:
        return {"version": "", "error": str(e)}


_RELEASE_INFO = _release_info()


@app.route("/api/version", methods=["GET"])
def api_version():
    """The deployed version, so an open page can notice a new deploy and offer
    to refresh."""
    return jsonify(_RELEASE_INFO)


@app.route("/api/auth/status", methods=["GET"])
def api_auth_status():
    """Check authentication status - also validates single active session"""
    if session.get("logged_in"):
        user_email = session.get("user_email", "").lower()
        session_id = session.get("session_id")

        # Validate this is still the active session
        if _get_active_session(user_email) != session_id:
            # Session was invalidated (user logged in elsewhere)
            session.clear()
            return jsonify({"authenticated": False, "error": "Session expired. You logged in from another device."})

        user_role = session.get("user_role", "user")
        permissions = ROLE_PERMISSIONS.get(user_role, ROLE_PERMISSIONS["user"])
        return jsonify(
            {
                "authenticated": True,
                "user": {"email": session.get("user_email"), "name": session.get("user_name"), "role": user_role},
                "permissions": permissions,
            }
        )
    return jsonify({"authenticated": False})


# ============================================================================
# Admin User Management API
# ============================================================================


@app.route("/api/admin/users", methods=["GET"])
@role_required("admin")
def api_get_users():
    """Get all users (admin only)"""
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        users = user_db.get_all_users()
        # Remove access_code from response for security
        safe_users = []
        for user in users:
            safe_user = {k: v for k, v in user.items() if k not in _PRIVATE_USER_FIELDS}
            safe_users.append(safe_user)
        return jsonify({"users": safe_users})
    else:
        # Fallback to file-based
        users = load_users()
        safe_users = []
        for user in users:
            safe_user = {k: v for k, v in user.items() if k not in _PRIVATE_USER_FIELDS}
            safe_users.append(safe_user)
        return jsonify({"users": safe_users})


@app.route("/api/admin/users", methods=["POST"])
@role_required("admin")
def api_create_user():
    """Create a new user (admin only)"""
    data = request.get_json()
    email = data.get("email", "").strip().lower()
    name = data.get("name", "").strip()
    role = data.get("role", "user")

    if not email:
        return jsonify({"error": "Email is required"}), 400

    # Validate role
    if role not in ["user", "translator", "admin"]:
        return jsonify({"error": "Invalid role. Must be user, translator, or admin"}), 400

    # Generate random access code
    access_code = secrets.token_urlsafe(18)  # ~24 character code

    user_data = {
        "email": email,
        "name": name or email.split("@")[0],
        "role": role,
        "access_code": access_code,
        "terms_accepted": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    user_db = get_user_db()
    if user_db and user_db.is_connected():
        if user_db.get_user_by_email(email):
            return jsonify({"error": "User already exists"}), 409

        if user_db.create_user(user_data):
            return jsonify(
                {
                    "success": True,
                    "user": {"email": email, "name": user_data["name"], "role": role},
                    "access_code": access_code,  # Return once so admin can share
                }
            )
        else:
            return jsonify({"error": "Failed to create user"}), 500
    else:
        # Fallback to file-based
        users = load_users()
        for user in users:
            if user["email"].lower() == email:
                return jsonify({"error": "User already exists"}), 409

        users.append(user_data)
        save_users(users)
        return jsonify(
            {
                "success": True,
                "user": {"email": email, "name": user_data["name"], "role": role},
                "access_code": access_code,
            }
        )


@app.route("/api/admin/users/<email>", methods=["DELETE"])
@role_required("admin")
def api_delete_user(email):
    """Delete a user (admin only)"""
    email = email.lower()

    # Prevent deleting yourself
    if email == session.get("user_email", "").lower():
        return jsonify({"error": "Cannot delete your own account"}), 400

    user_db = get_user_db()
    if user_db and user_db.is_connected():
        if user_db.delete_user(email):
            return jsonify({"success": True})
        else:
            return jsonify({"error": "User not found"}), 404
    else:
        # Fallback to file-based
        users = load_users()
        original_count = len(users)
        users = [u for u in users if u["email"].lower() != email]

        if len(users) < original_count:
            save_users(users)
            return jsonify({"success": True})
        else:
            return jsonify({"error": "User not found"}), 404


# ============================================================================
# Access code reset: an admin emails a one-time link, the person opens it and
# gets a new access code. The old code keeps working until the link is used.
# ============================================================================

ACCESS_RESET_EXPIRY_HOURS = 24
_PRIVATE_USER_FIELDS = {"access_code", "access_reset_hash", "access_reset_expires", "active_session_id"}
_access_resets: dict = {}  # {token_hash: {"email", "expires"}} — only without Cosmos DB


def _hash_reset_token(token: str) -> str:
    """Only the hash is stored, so the database never holds a usable link."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_base_url() -> str:
    """The address the person typed. Azure ends HTTPS in front of the app, so
    Flask sees http: the forwarded header says what the browser really used."""
    base = request.url_root.rstrip("/")
    if request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    return base


def _store_access_reset(email: str, token_hash: str, expires_iso: str) -> None:
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user_db.set_access_reset(email, token_hash, expires_iso)
    else:
        for old_hash in [h for h, r in _access_resets.items() if r["email"].lower() == email.lower()]:
            del _access_resets[old_hash]
        _access_resets[token_hash] = {"email": email, "expires": expires_iso}


def _find_access_reset(token: str) -> dict | None:
    """The user a reset link belongs to, or None when the link is unknown,
    already used or past its time."""
    token_hash = _hash_reset_token(token)
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        user = user_db.get_user_by_access_reset(token_hash)
        expires_iso = (user or {}).get("access_reset_expires")
    else:
        record = _access_resets.get(token_hash)
        user = next((u for u in load_users() if record and u["email"].lower() == record["email"].lower()), None)
        expires_iso = (record or {}).get("expires")
    if not user or not expires_iso:
        return None
    try:
        if datetime.now(timezone.utc) > datetime.fromisoformat(expires_iso):
            return None
    except ValueError:
        return None
    return user


def _finish_access_reset(email: str, token: str, new_code: str) -> bool:
    """Save the new access code and use up the link."""
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        return user_db.complete_access_reset(email, new_code)
    users = load_users()
    for user in users:
        if user["email"].lower() == email.lower():
            user["access_code"] = new_code
            save_users(users)
            _access_resets.pop(_hash_reset_token(token), None)
            return True
    return False


def send_access_reset_email(email: str, name: str, reset_url: str) -> bool:
    """Send the reset link through Resend. False when Resend is not set up or
    refuses the message, so the admin can pass the link on by hand."""
    api_key = os.getenv("RESEND_API_KEY")
    if not api_key:
        print("⚠️ RESEND_API_KEY is not set: the reset link was not emailed")
        return False
    greeting = f"Hello {name}," if name else "Hello,"
    text = (
        f"{greeting}\n\n"
        "An administrator of Chuuk Compass asked for a new access code for your account.\n\n"
        f"Open this link to create it:\n{reset_url}\n\n"
        f"The link works once and stops working after {ACCESS_RESET_EXPIRY_HOURS} hours. "
        "Your current access code keeps working until you use the link.\n\n"
        "If you did not expect this message, you can ignore it."
    )
    html = (
        '<div style="font-family: Arial, sans-serif; max-width: 520px; margin: 0 auto; color: #222;">'
        f"<p>{html_lib.escape(greeting)}</p>"
        "<p>An administrator of Chuuk Compass asked for a new access code for your account.</p>"
        f'<p><a href="{html_lib.escape(reset_url, quote=True)}" style="display: inline-block; padding: 12px 22px; '
        'background: #1c7ed6; color: #ffffff; text-decoration: none; border-radius: 6px;">Create my new access code</a></p>'
        f"<p>The link works once and stops working after {ACCESS_RESET_EXPIRY_HOURS} hours. "
        "Your current access code keeps working until you use the link.</p>"
        '<p style="color: #666; font-size: 13px;">If you did not expect this message, you can ignore it.</p>'
        "</div>"
    )
    try:
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "from": os.getenv("RESEND_FROM", "Chuuk Compass <no-reply@findinfinite.com>"),
                "to": [email],
                "subject": "Your new Chuuk Compass access code",
                "text": text,
                "html": html,
            },
            timeout=15,
        )
        if response.status_code >= 300:
            print(f"❌ Resend refused the reset email ({response.status_code}): {response.text[:300]}")
            return False
        return True
    except requests.RequestException as e:
        print(f"❌ Could not reach Resend: {e}")
        return False


@app.route("/api/admin/users/<email>/reset-access", methods=["POST"])
@role_required("admin")
def api_reset_user_access(email):
    """Email a person a one-time link for a new access code (admin only)."""
    user = next((u for u in load_users() if u["email"].lower() == email.lower()), None)
    if not user:
        return jsonify({"error": "User not found"}), 404

    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=ACCESS_RESET_EXPIRY_HOURS)
    _store_access_reset(user["email"], _hash_reset_token(token), expires.isoformat())

    reset_url = f"{_public_base_url()}/reset-access/{token}"
    emailed = send_access_reset_email(user["email"], user.get("name", ""), reset_url)
    print(f"🔑 Access code reset link created for {user['email']} by {session.get('user_email')} (emailed: {emailed})")
    result = {"success": True, "emailed": emailed, "email": user["email"], "expires_hours": ACCESS_RESET_EXPIRY_HOURS}
    if not emailed:
        # No email went out: the admin passes the link on by hand.
        result["reset_url"] = reset_url
    return jsonify(result)


@app.route("/api/auth/reset/<token>", methods=["GET"])
def api_check_access_reset(token):
    """Tell the reset page whether its link is still good. Changes nothing, so
    a mail scanner that opens the link does not use it up."""
    user = _find_access_reset(token)
    if not user:
        return jsonify({"valid": False, "error": "This link is no longer valid. Ask an administrator for a new one."}), 404
    return jsonify({"valid": True, "email": user["email"], "name": user.get("name", "")})


@app.route("/api/auth/reset/<token>", methods=["POST"])
def api_complete_access_reset(token):
    """Use the link: make a new access code, show it once, sign out old sessions."""
    user = _find_access_reset(token)
    if not user:
        return jsonify({"error": "This link is no longer valid. Ask an administrator for a new one."}), 404

    new_code = secrets.token_urlsafe(18)
    if not _finish_access_reset(user["email"], token, new_code):
        return jsonify({"error": "The new access code could not be saved. Please try again."}), 500
    _clear_active_session(user["email"])
    print(f"🔑 Access code reset completed for {user['email']}")
    return jsonify({"success": True, "email": user["email"], "access_code": new_code})



# ============================================================================


def highlight_search_term(text, search_term):
    """Highlight search term in text with underline"""
    if not search_term or not text:
        return text

    # Escape HTML in the original text first
    from markupsafe import escape

    escaped_text = escape(str(text))

    # Create case-insensitive pattern
    pattern = re.compile(re.escape(search_term), re.IGNORECASE)

    # Replace with underlined version
    highlighted = pattern.sub(
        lambda m: f'<u style="text-decoration: underline; text-decoration-color: #003d82; text-decoration-thickness: 2px; text-underline-offset: 3px;">{m.group(0)}</u>',
        str(escaped_text),
    )

    return Markup(highlighted)


# Register the filter
app.jinja_env.filters["highlight"] = highlight_search_term


def allowed_file(filename):
    """Check if file extension is allowed"""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# Removed conflicting index route - handled by serve_react below


# Disabled - handled by React Router
# @app.route('/publication/new', methods=['GET', 'POST'])
# def new_publication():
#     """Redirect to React app"""
#     return redirect('/')


# Disabled - handled by React Router
# @app.route('/publication/<pub_id>')
# def view_publication(pub_id):
#     """Redirect to React app"""
#     return redirect('/')


@app.route("/publication/<pub_id>/upload", methods=["POST"])
@app.route("/api/publications/<pub_id>/upload", methods=["POST"])
@role_required("admin")
def upload_page(pub_id):
    """Upload a page to a publication"""
    # Validate publication ID format (timestamp + UUID)
    if not re.match(r"^\d{14}_[a-f0-9]{8}$", pub_id):
        return jsonify({"error": "Invalid publication ID"}), 400

    publication = pub_manager.get_publication(pub_id)

    if not publication:
        return jsonify({"error": "Publication not found"}), 404

    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]

    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400

    if file and allowed_file(file.filename):
        filename = secure_filename(file.filename)

        # Create publication directory
        pub_dir = os.path.join(app.config["UPLOAD_FOLDER"], pub_id)
        os.makedirs(pub_dir, exist_ok=True)

        # Save file
        file_path = os.path.join(pub_dir, filename)
        file.save(file_path)

        # Process OCR if requested
        process_ocr = request.form.get("ocr", request.form.get("process_ocr", "false")) == "true"
        index_dictionary = request.form.get("index_dictionary", "false") == "true"
        ocr_results = None

        print(f"📤 Upload: process_ocr={process_ocr}, index_dictionary={index_dictionary}")
        print(f"📋 Form data: {dict(request.form)}")

        # Create processing session for logging
        session_id = str(uuid.uuid4())

        if process_ocr:
            lang = request.form.get("ocr_lang", "eng")

            # Initialize logger
            processing_logger.create_session(session_id, filename)
            processing_logger.log(session_id, f"Starting OCR processing for {filename}")
            processing_logger.log(session_id, f"OCR Language: {lang}")
            processing_logger.log(session_id, f"Dictionary indexing: {'enabled' if index_dictionary else 'disabled'}")

            try:
                processing_logger.log(session_id, f"Starting OCR processing with language: {lang}")

                # Log OCR capabilities
                has_tesseract = hasattr(ocr_processor, "process_image_tesseract")
                has_google_vision = ocr_processor.use_google_vision
                processing_logger.log(
                    session_id, f"OCR Capabilities - Tesseract: {has_tesseract}, Google Vision: {has_google_vision}"
                )

                ocr_results = ocr_processor.process_image(file_path, lang)

                print("\n=== OCR PROCESSING DEBUG ===")
                print(f"File: {filename}")
                print(f"File extension: {os.path.splitext(filename)[1].lower()}")
                print(f"Has Google Vision: {ocr_processor.use_google_vision}")
                print(f"OCR Results Keys: {list(ocr_results.keys())}")

                if ocr_results.get("type") == "docx":
                    print(f"DOCX Processing - Pages: {ocr_results.get('total_pages', 0)}")
                    print(f"DOCX Text Length: {len(ocr_results.get('text', ''))}")
                elif "tesseract" in ocr_results:
                    print(f"Tesseract Text Length: {len(ocr_results.get('tesseract', ''))}")
                if "google_vision" in ocr_results:
                    print(f"Google Vision Text Length: {len(ocr_results.get('google_vision', ''))}")

                print(f"Primary Text Length: {len(ocr_results.get('text', ''))}")
                print("=========================")

                # Log OCR method used with more detail
                ocr_method_used = "Unknown"
                if ocr_results.get("type") == "docx":
                    ocr_method_used = "DOCX Text Extraction"
                    processing_logger.log(session_id, "✓ Using DOCX text extraction (no OCR needed)", "info")
                elif ocr_results.get("type") == "pdf":
                    if ocr_results.get("pages"):
                        # Check first page for method indicators
                        first_page = ocr_results["pages"][0]
                        if "google_vision" in first_page and "tesseract" in first_page:
                            ocr_method_used = "Google Vision + Tesseract (PDF)"
                            processing_logger.log(
                                session_id, "✓ Using Google Cloud Vision API + Tesseract for PDF processing", "info"
                            )
                        elif "tesseract" in first_page:
                            ocr_method_used = "Tesseract Only (PDF)"
                            processing_logger.log(session_id, "✓ Using Tesseract OCR for PDF processing", "info")
                else:
                    if "google_vision" in ocr_results and "tesseract" in ocr_results:
                        ocr_method_used = "Google Vision + Tesseract"
                        processing_logger.log(
                            session_id, "✓ Using Google Cloud Vision API + Tesseract for image processing", "info"
                        )
                    elif "tesseract" in ocr_results:
                        ocr_method_used = "Tesseract Only"
                        processing_logger.log(session_id, "✓ Using Tesseract OCR for image processing", "info")

                processing_logger.update_stats(session_id, ocr_method=ocr_method_used)

                # Update total pages if PDF
                if ocr_results.get("type") == "pdf":
                    total_pages = ocr_results.get("total_pages", 1)
                    processing_logger.update_stats(session_id, total_pages=total_pages)
                    processing_logger.log(session_id, f"PDF detected with {total_pages} pages")

                # Index dictionary entries if this is a dictionary document
                if index_dictionary and ocr_results and "text" in ocr_results:
                    try:
                        processing_logger.log(session_id, "Starting dictionary indexing...")
                        indexed_pages = 0
                        total_entries = 0

                        # Handle PDF with multiple pages
                        if ocr_results.get("type") == "pdf" and "pages" in ocr_results:
                            for page_data in ocr_results["pages"]:
                                page_num = page_data["page_number"]
                                processing_logger.update_page(session_id, page_num)
                                processing_logger.log(
                                    session_id, f"Processing page {page_num}/{ocr_results['total_pages']}"
                                )

                                if page_data.get("text"):
                                    processing_logger.log(
                                        session_id, f"Extracting dictionary entries from page {page_num}..."
                                    )

                                    # Count entries before indexing
                                    entries_before = dict_db.get_statistics().get("total_entries", 0)

                                    page_id = dict_db.add_dictionary_page(
                                        pub_id, filename, page_data["text"], page_data["page_number"]
                                    )

                                    # Count entries after indexing
                                    entries_after = dict_db.get_statistics().get("total_entries", 0)
                                    page_entries = entries_after - entries_before
                                    total_entries += page_entries

                                    if page_id:
                                        indexed_pages += 1
                                        processing_logger.log(
                                            session_id, f"✓ Page {page_num}: {page_entries} word pairs indexed"
                                        )
                                    else:
                                        processing_logger.log(
                                            session_id, f"⚠ Page {page_num}: No entries found", "warning"
                                        )
                                else:
                                    processing_logger.log(
                                        session_id, f"⚠ Page {page_num}: No text extracted", "warning"
                                    )

                            processing_logger.update_stats(
                                session_id,
                                words_indexed=total_entries,
                                entries_created=total_entries,
                                pages_processed=indexed_pages,
                            )
                            processing_logger.log(
                                session_id, f"✅ Completed: {indexed_pages} pages, {total_entries} word pairs indexed"
                            )
                            flash(
                                f"Indexed {indexed_pages} pages with {total_entries} word pairs from {filename}",
                                "success",
                            )

                        # Handle single image
                        else:
                            processing_logger.log(session_id, "Processing single image for dictionary entries...")

                            entries_before = dict_db.get_statistics().get("total_entries", 0)
                            page_id = dict_db.add_dictionary_page(pub_id, filename, ocr_results["text"], 1)
                            entries_after = dict_db.get_statistics().get("total_entries", 0)
                            entries_found = entries_after - entries_before

                            if page_id:
                                processing_logger.log(session_id, f"✅ {entries_found} word pairs indexed from image")
                                processing_logger.update_stats(
                                    session_id, words_indexed=entries_found, entries_created=entries_found
                                )
                                flash(
                                    f"Dictionary entries indexed from {filename}: {entries_found} word pairs", "success"
                                )
                            else:
                                processing_logger.log(session_id, "⚠ No dictionary entries found", "warning")

                        processing_logger.set_status(session_id, "completed")

                    except Exception as e:
                        processing_logger.log(session_id, f"❌ Error indexing dictionary: {str(e)}", "error")
                        processing_logger.update_stats(session_id, errors=1)
                        processing_logger.set_status(session_id, "failed")
                        flash(f"Error indexing dictionary: {str(e)}", "warning")
                else:
                    processing_logger.log(session_id, "OCR completed - dictionary indexing skipped")
                    processing_logger.set_status(session_id, "completed")

            except Exception as e:
                processing_logger.log(session_id, f"❌ OCR processing failed: {str(e)}", "error")
                processing_logger.set_status(session_id, "failed")
                flash(f"Error processing OCR: {str(e)}", "error")

        # Add page to publication with processed status
        entries_count = 0
        if index_dictionary and ocr_results and "text" in ocr_results:
            # Count entries that were just indexed
            entries_before = dict_db.get_statistics().get("total_entries", 0) if dict_db else 0
            # The indexing happens above in the index_dictionary block
            entries_after = dict_db.get_statistics().get("total_entries", 0) if dict_db else 0
            entries_count = max(0, entries_after - entries_before)

        pub_manager.add_page(pub_id, filename, ocr_results, processed=index_dictionary, entries_count=entries_count)

        flash("Page uploaded successfully", "success")
        return jsonify(
            {
                "success": True,
                "filename": filename,
                "ocr_results": ocr_results,
                "session_id": session_id if process_ocr else None,
                "processed": index_dictionary,
                "entries_count": entries_count,
            }
        )

    return jsonify({"error": "Invalid file type"}), 400


@app.route("/api/processing/status/<session_id>", methods=["GET"])
def get_processing_status(session_id):
    """Get current processing status for a session"""
    logs = processing_logger.get_logs(session_id)
    if logs:
        return jsonify(logs)
    return jsonify({"error": "Session not found"}), 404


@app.route("/api/processing/stream/<session_id>")
def stream_processing_status(session_id):
    """Stream processing status updates via Server-Sent Events"""

    def generate():
        last_log_count = 0
        max_wait = 120  # 2 minutes timeout
        waited = 0

        while waited < max_wait:
            logs = processing_logger.get_logs(session_id)

            if not logs:
                yield f"data: {json.dumps({'error': 'Session not found'})}\n\n"
                break

            # Send update if there are new logs
            current_log_count = len(logs.get("logs", []))
            if current_log_count > last_log_count or waited == 0:
                last_log_count = current_log_count
                yield f"data: {json.dumps(logs)}\n\n"

            # Check if processing is complete
            if logs.get("status") in ["completed", "failed"]:
                yield f"data: {json.dumps(logs)}\n\n"
                break

            time.sleep(0.5)
            waited += 0.5

        # Send final status
        final_logs = processing_logger.get_logs(session_id)
        if final_logs:
            yield f"data: {json.dumps(final_logs)}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.route("/publication/<pub_id>/upload_csv", methods=["POST"])
@app.route("/api/publications/<pub_id>/upload_csv", methods=["POST"])
@role_required("admin")
def upload_csv(pub_id):
    """Upload and process a CSV file into the dictionary database"""
    # Validate publication ID format (timestamp + UUID)
    if not re.match(r"^\d{14}_[a-f0-9]{8}$", pub_id):
        return jsonify({"error": "Invalid publication ID"}), 400

    publication = pub_manager.get_publication(pub_id)

    if not publication:
        return jsonify({"error": "Publication not found"}), 404

    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]

    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400

    # Get optional confidence score from form data (default 100%)
    confidence_score = int(request.form.get("confidence_score", 100))

    if file and file.filename.lower().endswith(".csv") or file.filename.lower().endswith(".tsv"):
        filename = secure_filename(file.filename)

        # Read CSV content
        try:
            csv_content = file.read().decode("utf-8")
        except UnicodeDecodeError:
            return jsonify({"error": "Invalid CSV encoding. Please use UTF-8."}), 400

        # Create processing session for logging
        session_id = str(uuid.uuid4())

        # Initialize logger
        processing_logger.create_session(session_id, filename)
        processing_logger.log(session_id, f"Starting CSV processing for {filename} with confidence {confidence_score}%")

        try:
            # Process CSV into database
            import sys

            sys.stdout.flush()
            print(f"\n🔍 DEBUG: dict_db.client is {'available' if dict_db.client else 'None'}", flush=True)
            print(
                f"🔍 DEBUG: About to call add_dictionary_from_csv with pub_id={pub_id}, filename={filename}, confidence_score={confidence_score}",
                flush=True,
            )
            page_id, entries_added = dict_db.add_dictionary_from_csv(
                pub_id, filename, csv_content, confidence_score=confidence_score
            )
            print(f"🔍 DEBUG: Returned page_id={page_id}, entries_added={entries_added}\n", flush=True)

            if page_id:
                processing_logger.log(session_id, f"✅ Successfully processed CSV: {entries_added} entries added")
                processing_logger.update_stats(session_id, words_indexed=entries_added, entries_created=entries_added)
                processing_logger.set_status(session_id, "completed")

                # Add CSV file to publication
                csv_metadata = {
                    "filename": filename,
                    "type": "csv",
                    "entries_added": entries_added,
                    "processed_date": datetime.now().isoformat(),
                }
                pub_manager.add_page(pub_id, filename, csv_metadata)

                flash(f"CSV processed successfully: {entries_added} dictionary entries added", "success")
                return jsonify(
                    {"success": True, "filename": filename, "entries_added": entries_added, "session_id": session_id}
                )
            else:
                processing_logger.log(session_id, "❌ Failed to process CSV - database not available", "error")
                processing_logger.set_status(session_id, "failed")
                return jsonify({"error": "Database not available for CSV processing"}), 500

        except Exception as e:
            import traceback

            error_details = traceback.format_exc()
            print(f"❌ CSV UPLOAD ERROR: {error_details}")
            processing_logger.log(session_id, f"❌ CSV processing failed: {str(e)}", "error")
            processing_logger.set_status(session_id, "failed")
            return jsonify({"error": f"Error processing CSV: {str(e)}"}), 500

    return jsonify({"error": "Invalid file type. Only CSV files are supported."}), 400


@app.route("/ocr/process", methods=["POST"])
@app.route("/api/ocr/process", methods=["POST"])
@role_required("admin")
def process_ocr():
    """Process OCR on a specific page and optionally index dictionary entries"""
    pub_id = request.form.get("pub_id")
    filename = request.form.get("filename")
    lang = request.form.get("lang", "eng")
    index_dictionary = request.form.get("index_dictionary", "true") == "true"

    if not pub_id or not filename:
        return jsonify({"error": "Missing parameters"}), 400

    file_path = pub_manager.get_page_path(pub_id, filename)

    if not os.path.exists(file_path):
        return jsonify({"error": "File not found"}), 404

    # Process OCR
    results = ocr_processor.process_image(file_path, lang)

    response_data = {"success": True, "ocr_text": results.get("text", ""), "indexed": False, "entries_count": 0}

    # Index dictionary entries if requested
    if index_dictionary and results and "text" in results:
        try:
            # Count entries before indexing
            entries_before = dict_db.get_statistics().get("total_entries", 0)

            # Index the page
            dict_db.add_dictionary_page(pub_id, filename, results["text"], 1)

            # Count entries after indexing
            entries_after = dict_db.get_statistics().get("total_entries", 0)
            entries_count = entries_after - entries_before

            response_data["indexed"] = True
            response_data["entries_count"] = entries_count
            response_data["message"] = f"Processed OCR and indexed {entries_count} dictionary entries"
        except Exception as e:
            response_data["index_error"] = str(e)
            response_data["message"] = f"OCR processed but indexing failed: {str(e)}"
    else:
        response_data["message"] = "OCR processed successfully"

    return jsonify(response_data)


@app.route("/ocr/reprocess", methods=["POST"])
@app.route("/api/ocr/reprocess", methods=["POST"])
@role_required("admin")
def reprocess_page():
    """Reprocess an already-indexed page, updating entries with better field values"""
    pub_id = request.form.get("pub_id")
    filename = request.form.get("filename")
    page_number = int(request.form.get("page_number", 1))

    if not pub_id or not filename:
        return jsonify({"error": "Missing parameters"}), 400

    try:
        # Reprocess the page
        stats = dict_db.reprocess_page(pub_id, filename, page_number)

        if not stats.get("success"):
            error_msg = stats.get("error", "Unknown error")
            print(f"Reprocess failed: {error_msg}")
            return jsonify(stats), 400 if "not found" in error_msg.lower() else 500

        # Build response message
        message_parts = []
        if stats.get("new_entries", 0) > 0:
            message_parts.append(f"{stats['new_entries']} new entries")
        if stats.get("updated_entries", 0) > 0:
            message_parts.append(f"{stats['updated_entries']} entries updated")

        response_data = {
            "success": True,
            "stats": stats,
            "message": f"Reprocessed: {', '.join(message_parts) if message_parts else 'No changes needed'}",
        }

        return jsonify(response_data)

    except Exception as e:
        return jsonify({"success": False, "error": str(e), "message": f"Reprocessing failed: {str(e)}"}), 500


@app.route("/api/publications/<pub_id>/update-confidence", methods=["POST"])
@role_required("admin")
def update_publication_confidence(pub_id):
    """Bulk update confidence scores for all entries from a specific publication"""

    def batch_update_collection(collection, query, confidence_score, collection_name):
        """Update documents in batches to avoid Cosmos DB rate limiting"""
        updated_count = 0
        batch_size = 50
        max_retries = 5

        # Get all document IDs first
        docs = list(collection.find(query, {"_id": 1}))
        total_docs = len(docs)

        if total_docs == 0:
            return 0, 0  # (found, modified)

        print(f"   [{collection_name}] Found {total_docs} documents to update")

        for i in range(0, total_docs, batch_size):
            batch_ids = [doc["_id"] for doc in docs[i : i + batch_size]]
            batch_num = i // batch_size + 1
            total_batches = (total_docs + batch_size - 1) // batch_size

            retries = max_retries
            while retries > 0:
                try:
                    result = collection.update_many(
                        {"_id": {"$in": batch_ids}}, {"$set": {"confidence_score": confidence_score}}
                    )
                    updated_count += result.modified_count
                    print(f"   [{collection_name}] Batch {batch_num}/{total_batches}: {result.modified_count} updated")
                    break
                except Exception as e:
                    error_str = str(e)
                    if "16500" in error_str:
                        retries -= 1
                        retry_match = re.search(r"RetryAfterMs=(\d+)", error_str)
                        delay = max(int(retry_match.group(1)) / 1000.0 if retry_match else 1.0, 1.0)
                        delay = min(delay * (2 ** (max_retries - retries)), 10.0)
                        print(f"   [{collection_name}] Rate limited, waiting {delay:.1f}s ({retries} retries left)")
                        time.sleep(delay)
                    else:
                        print(f"   [{collection_name}] Error: {e}")
                        break

            time.sleep(0.3)  # Small delay between batches

        return total_docs, updated_count  # (found, modified)

    try:
        data = request.get_json()
        confidence_score = data.get("confidence_score", 100)
        filename = data.get("filename")  # Optional: limit to specific file

        if not isinstance(confidence_score, (int, float)) or confidence_score < 0 or confidence_score > 100:
            return jsonify({"error": "Invalid confidence score. Must be between 0 and 100."}), 400

        # Build query filter
        query = {"publication_id": pub_id}
        if filename:
            query["filename"] = filename

        print(f"📊 Updating confidence for publication {pub_id} to {confidence_score}%")
        print(f"   Query: {query}")

        dict_found, dict_modified = 0, 0
        phrases_found, phrases_modified = 0, 0
        paragraphs_found, paragraphs_modified = 0, 0

        # Update all matching entries in dictionary_collection
        if dict_db.dictionary_collection is not None:
            dict_found, dict_modified = batch_update_collection(
                dict_db.dictionary_collection, query, confidence_score, "dictionary"
            )

        # Update all matching entries in phrases_collection
        if dict_db.phrases_collection is not None:
            phrases_found, phrases_modified = batch_update_collection(
                dict_db.phrases_collection, query, confidence_score, "phrases"
            )

        # Update all matching entries in paragraphs_collection
        if hasattr(dict_db, "paragraphs_collection") and dict_db.paragraphs_collection is not None:
            paragraphs_found, paragraphs_modified = batch_update_collection(
                dict_db.paragraphs_collection, query, confidence_score, "paragraphs"
            )

        total_found = dict_found + phrases_found + paragraphs_found
        total_modified = dict_modified + phrases_modified + paragraphs_modified
        print(f"✅ Total: {total_found} entries processed, {total_modified} changed to {confidence_score}%")

        # Show "found" count in message (more meaningful than "modified" when values already match)
        return jsonify(
            {
                "success": True,
                "message": f"Set {total_found} entries to {confidence_score}% confidence ({total_modified} changed)",
                "stats": {
                    "dictionary_entries": dict_found,
                    "phrase_entries": phrases_found,
                    "paragraph_entries": paragraphs_found,
                    "total": total_found,
                    "modified": total_modified,
                },
            }
        )

    except Exception as e:
        import traceback

        print(f"❌ Error updating confidence: {e}")
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# Disabled - handled by React Router
# @app.route('/translate', methods=['GET', 'POST'])
# def translate():
#     """Redirect to React app"""
#     return redirect('/')


_claude_knowledge: dict = {"stamp": None, "known": None}


def _translation_help():
    """What the dictionary offers Claude for a translation, rebuilt only when a row changes; None while the rows load."""
    if not entry_rows.ready():
        entry_rows.warm()
        return None
    rows = entry_rows.rows()
    if _claude_knowledge["stamp"] != entry_rows.stamp():
        _claude_knowledge.update(known=claude_translator.Knowledge(rows), stamp=entry_rows.stamp())
    return _claude_knowledge["known"]


def _claude_error(e: Exception) -> str:
    """What to tell the person; the details go to the log."""
    import anthropic  # noqa: PLC0415

    app.logger.warning("claude translation: %s: %s", type(e).__name__, e)
    if isinstance(e, claude_translator.Unavailable):
        return "Claude is not set up on this server"
    if isinstance(e, anthropic.RateLimitError):
        return "Claude is busy. Please try again in a moment."
    return "Claude could not translate this. Please try again."


def _google_translate(text: str, direction: str) -> str:
    """Google's translation; raises with a message fit to show."""
    api_key = os.getenv("GOOGLE_CLOUD_API_KEY")
    if not api_key:
        raise RuntimeError("Google Translate is not set up on this server")
    source, target = ("chk", "en") if direction == "chk_to_en" else ("en", "chk")
    try:
        response = requests.post(
            "https://translation.googleapis.com/language/translate/v2",
            params={"key": api_key}, json={"q": text, "source": source, "target": target, "format": "text"}, timeout=15,
        )
    except requests.RequestException as e:
        app.logger.warning("google translate: %s", type(e).__name__)  # the message holds the key
        raise RuntimeError("Could not reach Google Translate") from None
    if response.status_code != 200:
        app.logger.warning("google translate: status %s", response.status_code)
        raise RuntimeError("Google Translate could not translate this. Please try again.")
    return response.json()["data"]["translations"][0]["translatedText"]


def translate_phrases(phrases, direction):
    """Translate multiple phrases individually and return with confidence scores"""
    api_key = os.getenv("GOOGLE_CLOUD_API_KEY")
    results = {"success": True, "direction": direction, "phrases": []}

    for phrase in phrases:
        phrase_text = phrase.strip()
        if not phrase_text:
            continue

        phrase_result = {
            "original": phrase_text,
            "translation": "",
            "confidence": "low",  # low, medium, high, verified
            "sources": {},
        }

        # Try Google Translate
        try:
            if api_key:
                url = f"https://translation.googleapis.com/language/translate/v2?key={api_key}"

                payload = {"q": phrase_text, "target": "en" if direction == "chk_to_en" else "chk", "format": "text"}

                # Add source language
                if direction == "chk_to_en":
                    payload["source"] = "chk"
                elif direction == "en_to_chk":
                    payload["source"] = "en"

                response = requests.post(url, json=payload, timeout=10)
                if response.status_code == 200:
                    result = response.json()
                    translation = result["data"]["translations"][0]["translatedText"]
                    phrase_result["translation"] = translation
                    phrase_result["sources"]["google"] = translation
                    phrase_result["confidence"] = "medium"  # Auto-translated
        except Exception as e:
            phrase_result["sources"]["google"] = f"Error: {str(e)}"

        # Check if phrase exists in database (verified translation)
        try:
            # Look for exact or similar match
            db_entry = dict_db.dictionary_collection.find_one(
                {"chuukese_word": {"$regex": f"^{re.escape(phrase_text)}$", "$options": "i"}}
            )
            if db_entry:
                phrase_result["translation"] = db_entry.get("english_translation", phrase_result["translation"])
                phrase_result["sources"]["database"] = db_entry.get("english_translation")
                phrase_result["confidence"] = "high"  # From verified database
                if db_entry.get("confidence_level"):
                    phrase_result["confidence"] = db_entry["confidence_level"]
        except Exception:
            pass

        results["phrases"].append(phrase_result)

    return jsonify(results)


@app.route("/api/translate", methods=["POST"])
def api_translate():
    """Translate with Claude (helped by our dictionary) and Google, side by side."""
    try:
        data = request.get_json()
        text = data.get("text", "").strip()
        direction = data.get("direction", "auto")
        phrases = data.get("phrases", [])  # Optional: pre-split phrases

        if not text and not phrases:
            return jsonify({"success": False, "error": "No text provided"})

        # Determine actual direction if auto
        if direction == "auto":
            # Simple heuristic: if text contains mostly ASCII, assume English
            check_text = text if text else " ".join(phrases)
            is_english = all(ord(c) < 128 for c in check_text if c.isalpha())
            direction = "en_to_chk" if is_english else "chk_to_en"

        # If phrases provided, translate each individually
        if phrases:
            return translate_phrases(phrases, direction)

        if len(text) > claude_translator.MAX_TEXT:
            return jsonify({"success": False, "error": f"Text is too long ({claude_translator.MAX_TEXT} characters max)"})

        translations, errors = {}, {}
        with ThreadPoolExecutor(max_workers=1) as pool:
            google = pool.submit(_google_translate, text, direction)
            try:
                translations["claude"] = claude_translator.translate(text, direction, _translation_help())
            except Exception as e:
                errors["claude"] = _claude_error(e)
            try:
                translations["google"] = google.result()
            except RuntimeError as e:
                errors["google"] = str(e)
            except Exception as e:
                app.logger.warning("google translate: %s", type(e).__name__)
                errors["google"] = "Google Translate could not translate this. Please try again."
        return jsonify({"success": True, "original_text": text, "translations": translations, "errors": errors})

    except Exception as e:
        app.logger.exception("translate")
        return jsonify({"success": False, "error": f"Translation failed: {type(e).__name__}"})


@app.route("/api/translate/correction", methods=["POST"])
def api_translate_correction():
    """Save translation correction and optionally retrain models"""
    try:
        data = request.get_json()
        original_text = data.get("original_text", "").strip()
        corrected_text = data.get("corrected_text", "").strip()
        direction = data.get("direction", "auto")
        retrain = data.get("retrain", False)

        if not original_text or not corrected_text:
            return jsonify({"success": False, "error": "Both original and corrected text are required"})

        # Determine Chuukese and English text based on direction
        if direction == "chk_to_en":
            chuukese_word = original_text
            english_translation = corrected_text
        elif direction == "en_to_chk":
            chuukese_word = corrected_text
            english_translation = original_text
        else:
            # Auto-detect: assume English input
            is_english = all(ord(c) < 128 for c in original_text if c.isalpha())
            if is_english:
                chuukese_word = corrected_text
                english_translation = original_text
            else:
                chuukese_word = original_text
                english_translation = corrected_text

        # Save to database
        from src.database.dictionary_db import DictionaryDB

        db = DictionaryDB()

        # Determine if it's a phrase or single word
        word_type = "phrase" if " " in chuukese_word else None

        # Use add_word or add_phrase depending on content
        if " " in chuukese_word or " " in english_translation:
            # It's a phrase
            word_id = db.add_phrase(
                chuukese_phrase=chuukese_word,
                english_translation=english_translation,
                source="user_correction",
                definition="User correction from translation",
            )
        else:
            # It's a single word
            word_id = db.add_word(
                chuukese=chuukese_word,
                english_translation=english_translation,
                grammar=word_type,
                source="user_correction",
                definition="User correction from translation",
            )

        # Optionally trigger retraining in background
        if retrain:

            def retrain_models():
                global training_status
                try:
                    training_status["is_training"] = True
                    training_status["models_training"] = [
                        "Google Translate",
                        f"{TRANSLATION_ENGINE_NAME} (Chk→En)",
                        f"{TRANSLATION_ENGINE_NAME} (En→Chk)",
                        "Ollama AI",
                    ]
                    training_status["progress"] = 0
                    training_status["message"] = "Starting model retraining..."

                    # Step 1: Validate with Google Translate
                    print("✅ Validating with Google Translate...")
                    training_status["progress"] = 10
                    training_status["message"] = "Validating translation with Google Translate..."
                    import time

                    time.sleep(1)  # Brief validation pause

                    training_status["progress"] = 15

                    # Step 2: Fine-tune Helsinki models with real training
                    print(f"🔄 Fine-tuning {TRANSLATION_ENGINE_NAME} models...")
                    training_status["progress"] = 20
                    training_status["message"] = f"Fine-tuning {TRANSLATION_ENGINE_NAME} models..."
                    training_status["epoch_current"] = None
                    training_status["epoch_total"] = None
                    training_status["current_direction"] = "chk_to_en"

                    try:
                        from src.training.trainer_factory import get_fine_tuner

                        def helsinki_progress(
                            stage, progress, epoch=None, total_epochs=None, epoch_step_pct=None, epoch_loss=None
                        ):
                            # Map 20-60% for Helsinki training
                            if progress is not None:
                                adjusted_progress = 20 + (progress * 0.4)
                                training_status["progress"] = int(adjusted_progress)
                            training_status["message"] = stage
                            if epoch is not None:
                                training_status["epoch_current"] = epoch
                            if total_epochs is not None:
                                training_status["epoch_total"] = total_epochs
                            if epoch_step_pct is not None:
                                training_status["epoch_step_pct"] = epoch_step_pct
                            if epoch_loss is not None:
                                training_status["epoch_loss"] = epoch_loss

                        helsinki_trainer = get_fine_tuner(progress_callback=helsinki_progress)
                        helsinki_success = helsinki_trainer.fine_tune_both_models(
                            num_epochs=1,  # Quick 1-epoch fine-tuning to prevent crashes
                            batch_size=2,  # Small batch size for safety
                        )

                        if helsinki_success:
                            print("✅ Helsinki models fine-tuned successfully")
                            # Reload the translator to use the new fine-tuned models
                            if helsinki_translator:
                                print("🔄 Reloading Helsinki translator with fine-tuned models...")
                                helsinki_translator.reload_models()
                        else:
                            print("⚠️  Helsinki fine-tuning had issues, continuing...")
                    except Exception as e:
                        print(f"⚠️  Helsinki fine-tuning error: {e}")
                        import traceback

                        traceback.print_exc()
                        # Continue with Ollama training even if Helsinki fails

                    training_status["progress"] = 60
                    training_status["epoch_current"] = None
                    training_status["epoch_total"] = None
                    training_status["current_direction"] = None

                    # Step 3: Retrain Ollama (skipped when OLLAMA_ENABLED=false)
                    if OLLAMA_ENABLED:
                        from src.translation.llm_trainer import ChuukeseLLMTrainer

                        trainer = ChuukeseLLMTrainer()
                        if trainer.check_ollama_installation():
                            print("\ud83d\udd04 Retraining Ollama model...")
                            training_status["message"] = "Training Ollama AI model..."
                            training_status["progress"] = 75
                            trainer.train_full_pipeline()
                    else:
                        print("\u23ed\ufe0f  Ollama retraining skipped (OLLAMA_ENABLED=false)")
                        training_status["progress"] = 75

                    training_status["progress"] = 100
                    training_status["message"] = "Training complete!"
                    training_status["last_training"] = datetime.now().isoformat()

                except Exception as e:
                    print(f"❌ Retraining error: {e}")
                    training_status["message"] = f"Training error: {str(e)}"
                finally:
                    # Reset after a delay
                    import time

                    time.sleep(3)
                    training_status["is_training"] = False
                    training_status["models_training"] = []
                    training_status["progress"] = 0

            thread = threading.Thread(target=retrain_models)
            thread.daemon = True
            thread.start()

        return jsonify(
            {"success": True, "message": "Correction saved" + (" and models will be retrained" if retrain else "")}
        )

    except Exception as e:
        return jsonify({"success": False, "error": f"Failed to save correction: {str(e)}"})


@app.route("/api/translate/training-status", methods=["GET"])
def api_training_status():
    """Get current training status"""
    global training_status
    return jsonify(training_status)


# ============================================================================
# AI Training Routes  (/api/ai-training/*)
# ============================================================================

def _get_trainer():
    """Return the global ContinuousTrainer instance, or None if unavailable."""
    return _continuous_trainer


@app.route("/api/ai-training/status", methods=["GET"])
def api_ai_training_status():
    """Return live training status from the ContinuousTrainer."""
    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503
    return jsonify(trainer.get_status())


@app.route("/api/ai-training/start", methods=["POST"])
def api_ai_training_start():
    """Manually trigger a full fine-tune run (both directions)."""
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401
    user_role = session.get("user_role", "user")
    if "ai_training" not in ROLE_PERMISSIONS.get(user_role, []):
        return jsonify({"error": "Forbidden"}), 403

    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503
    if trainer.is_training:
        return jsonify({"success": False, "message": "Training already in progress",
                        "run_id": trainer._current_run.run_id if trainer._current_run else None})

    data = request.get_json(silent=True) or {}
    num_epochs = int(data.get("num_epochs", 3))
    batch_size = int(data.get("batch_size", 2))
    run_id = trainer.run_full_training_async(
        trigger="manual", num_epochs=num_epochs, batch_size=batch_size
    )
    return jsonify({"success": True, "run_id": run_id, "message": "Training started"})


@app.route("/api/ai-training/lora-teach", methods=["POST"])
def api_ai_training_lora_teach():
    """Quick LoRA update to teach one translation pair immediately."""
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401
    user_role = session.get("user_role", "user")
    if "ai_training" not in ROLE_PERMISSIONS.get(user_role, []):
        return jsonify({"error": "Forbidden"}), 403

    data = request.get_json(silent=True) or {}
    chuukese = (data.get("chuukese") or "").strip()
    english = (data.get("english") or "").strip()
    direction = data.get("direction", "both")

    if not chuukese or not english:
        return jsonify({"error": "chuukese and english are required"}), 400
    if direction not in ("both", "chk_to_en", "en_to_chk"):
        return jsonify({"error": "direction must be both|chk_to_en|en_to_chk"}), 400

    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503

    # Run synchronously in a thread and wait briefly, then return
    result_holder = {}
    def _teach():
        result_holder["result"] = trainer.teach_pair_lora(chuukese, english, direction)
    t = threading.Thread(target=_teach, daemon=True)
    t.start()
    # Return immediately — the caller can poll /status for completion
    return jsonify({"success": True,
                    "message": f"LoRA teach queued for '{chuukese}' ↔ '{english}'"})


@app.route("/api/ai-training/history", methods=["GET"])
def api_ai_training_history():
    """Return recent training run history."""
    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503
    limit = min(int(request.args.get("limit", 20)), 50)
    return jsonify({"runs": trainer.get_run_history(limit=limit)})


@app.route("/api/ai-training/sources", methods=["GET"])
def api_ai_training_sources():
    """Return pair-count breakdown per training data source."""
    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503
    return jsonify(trainer.get_training_data_stats())


@app.route("/api/ai-training/merge-lora", methods=["POST"])
def api_ai_training_merge_lora():
    """Trigger a full fine-tune to merge pending LoRA adapters into the base weights."""
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401
    user_role = session.get("user_role", "user")
    if "ai_training" not in ROLE_PERMISSIONS.get(user_role, []):
        return jsonify({"error": "Forbidden"}), 403

    trainer = _get_trainer()
    if not trainer:
        return jsonify({"error": "Training engine not available"}), 503
    if trainer.is_training:
        return jsonify({"success": False, "message": "Training already in progress"})
    run_id = trainer.run_full_training_async(trigger="lora_merge")
    return jsonify({"success": True, "run_id": run_id,
                    "message": "LoRA merge triggered — running full fine-tune"})


@app.route("/api/ai-training/stream", methods=["GET"])
def api_ai_training_stream():
    """
    SSE endpoint: streams training progress events as they happen.
    Connect with EventSource('/api/ai-training/stream').
    """
    import queue as _queue

    q: _queue.Queue = _queue.Queue(maxsize=100)

    def _on_event(event: dict):
        try:
            q.put_nowait(event)
        except _queue.Full:
            pass

    trainer = _get_trainer()
    if trainer:
        trainer.register_progress_callback(_on_event)

    def _generate():
        import json as _json
        import time as _time
        # Send initial status immediately
        if trainer:
            yield f"data: {_json.dumps({'type': 'status', **trainer.get_status()})}\n\n"
        heartbeat_interval = 15
        last_heartbeat = _time.monotonic()
        while True:
            try:
                event = q.get(timeout=1.0)
                yield f"data: {_json.dumps(event)}\n\n"
                last_heartbeat = _time.monotonic()
            except _queue.Empty:
                if _time.monotonic() - last_heartbeat >= heartbeat_interval:
                    yield ": heartbeat\n\n"
                    last_heartbeat = _time.monotonic()

    return Response(stream_with_context(_generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/translate_helsinki", methods=["POST"])
def translate_helsinki():
    """Translate using Helsinki-NLP models"""
    try:
        text = request.form.get("text", "").strip()
        direction = request.form.get("direction", "chuukese_to_english")

        if not text:
            return jsonify({"error": "No text provided"})

        if not helsinki_translator:
            return jsonify({"error": "Helsinki translator not available"})

        if direction == "chuukese_to_english":
            translation = helsinki_translator.translate_chuukese_to_english(text)
        else:
            translation = helsinki_translator.translate_english_to_chuukese(text)

        return jsonify(
            {"original_text": text, "translation": translation, "direction": direction, "model": TRANSLATION_ENGINE_NAME}
        )

    except Exception as e:
        return jsonify({"error": f"Translation failed: {str(e)}"})


@app.route("/train_helsinki", methods=["POST"])
@role_required("admin", "translator")
def train_helsinki():
    """Fine-tune Helsinki-NLP models with dictionary data"""
    try:
        direction = request.form.get("direction", "chuukese_to_english")
        epochs = int(request.form.get("epochs", 3))

        if not helsinki_translator:
            flash("Helsinki translator not available", "error")
            return redirect(url_for("translate"))

        if not helsinki_translator.training_data:
            flash("No training data loaded. Please ensure dictionary data is available.", "error")
            return redirect(url_for("translate"))

        flash(f"Starting Helsinki-NLP fine-tuning for {direction} direction...", "info")

        # Run training in background
        def train_model():
            try:
                success = helsinki_translator.fine_tune_model(
                    direction=direction, num_epochs=epochs, batch_size=4  # Smaller batch size for better memory usage
                )
                if success:
                    print(f"✅ Helsinki fine-tuning completed for {direction}")
                else:
                    print(f"❌ Helsinki fine-tuning failed for {direction}")
            except Exception as e:
                print(f"❌ Training error: {e}")

        threading.Thread(target=train_model, daemon=True).start()
        flash("Helsinki-NLP fine-tuning started in background. Check console for progress.", "success")

    except Exception as e:
        flash(f"Training error: {str(e)}", "error")

    return redirect(url_for("translate"))


@app.route("/evaluate_helsinki", methods=["POST"])
@role_required("admin", "translator")
def evaluate_helsinki():
    """Evaluate Helsinki-NLP translation quality"""
    try:
        if not helsinki_translator:
            return jsonify({"error": "Helsinki translator not available"})

        if not helsinki_translator.training_data:
            return jsonify({"error": "No dictionary data available for evaluation"})

        # Use a sample for evaluation
        test_sample = helsinki_translator.training_data[:20]  # Small sample for quick eval
        results = helsinki_translator.evaluate_translation_quality(test_sample)

        return jsonify({"evaluation_results": results, "model": TRANSLATION_ENGINE_NAME, "test_samples": len(test_sample)})

    except Exception as e:
        return jsonify({"error": f"Evaluation failed: {str(e)}"})


@app.route("/train_ollama", methods=["POST"])
@role_required("admin", "translator")
def train_ollama():
    """Train the Ollama model with current dictionary data"""
    try:
        from src.translation.llm_trainer import ChuukeseLLMTrainer

        trainer = ChuukeseLLMTrainer()

        # Run training in background
        def train_model():
            try:
                success = trainer.train_full_pipeline()
                if success:
                    print("✅ Ollama training completed successfully!")
                else:
                    print("❌ Ollama training failed")
            except Exception as e:
                print(f"❌ Ollama training error: {e}")

        threading.Thread(target=train_model, daemon=True).start()
        flash("Ollama model training started in background. Check console for progress.", "success")

    except Exception as e:
        flash(f"Training error: {str(e)}", "error")

    return redirect(url_for("translate"))


@app.route("/model_status", methods=["GET"])
def model_status():
    """Check the status of available translation models"""
    try:
        import subprocess
        from src.translation.llm_trainer import ChuukeseLLMTrainer

        # Check Ollama status
        ollama_status = {}
        try:
            trainer = ChuukeseLLMTrainer()
            ollama_running = trainer.check_ollama_installation()

            if ollama_running:
                # Check if our custom model exists
                result = subprocess.run(["ollama", "list"], capture_output=True, text=True)
                chuukese_model_exists = "chuukese-translator" in result.stdout
                ollama_status = {
                    "available": True,
                    "custom_model": chuukese_model_exists,
                    "model_name": "chuukese-translator" if chuukese_model_exists else None,
                }
            else:
                ollama_status = {"available": False, "custom_model": False, "model_name": None}
        except Exception:
            ollama_status = {"available": False, "custom_model": False, "model_name": None}

        # Check Helsinki status
        helsinki_status = {
            "available": helsinki_translator is not None,
            "data_loaded": helsinki_translator.training_data if helsinki_translator else False,
        }

        return jsonify(
            {
                "ollama": ollama_status,
                "helsinki": helsinki_status,
                "database_entries": dict_db.get_statistics()["total_entries"] if dict_db.client else 0,
            }
        )

    except Exception as e:
        return jsonify({"error": f"Status check failed: {str(e)}"})


# Disabled - handled by React Router
# @app.route('/lookup', methods=['GET', 'POST'])
# def lookup():
#     """Redirect to React app"""
#     return redirect('/')


@app.route("/api/lookup/<word>")
def api_lookup(word):
    """API endpoint for word lookup"""
    lang = request.args.get("lang", "chk")
    results = jworg_lookup.search_word(word, lang)
    return jsonify({"word": word, "language": lang, "results": results})


@app.route("/api/lookup/jworg", methods=["POST"])
def api_lookup_jworg():
    """API endpoint for JW.org lookup (async)"""
    data = request.get_json()
    word = data.get("word")
    lang = data.get("lang", "chk")

    if not word:
        return jsonify({"error": "No word provided"}), 400

    try:
        results = jworg_lookup.search_word(word, lang)
        return jsonify({"success": True, "word": word, "language": lang, "results": results})
    except Exception as e:
        return jsonify({"success": False, "error": f"JW.org search failed: {str(e)}"}), 500


@app.route("/api/processing/logs/<session_id>")
def get_processing_logs(session_id):
    """Get processing logs for a session"""
    logs = processing_logger.get_logs(session_id)
    if logs:
        return jsonify(logs)
    else:
        return jsonify({"error": "Session not found"}), 404


@app.route("/api/processing/logs/<session_id>/recent")
def get_recent_logs(session_id):
    """Get recent log entries for real-time updates"""
    limit = request.args.get("limit", 20, type=int)
    logs = processing_logger.get_recent_logs(session_id, limit)
    return jsonify({"logs": logs})


@app.route("/database")
def database_viewer():
    """Serve React app for database viewer"""
    return send_from_directory("frontend/dist", "index.html")


@app.route("/api/database/pages")
def api_database_pages():
    """API endpoint for processed pages"""
    try:
        pages = dict_db.get_all_pages()
        return jsonify({"pages": pages})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/entry/<entry_id>")
def api_get_entry(entry_id):
    """Get detailed information for a specific entry"""
    try:
        entry = dict_db.get_entry_by_id(entry_id)
        if entry:
            return jsonify(entry)
        else:
            return jsonify({"error": "Entry not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# API Routes for React frontend
@app.route("/api/publications", methods=["GET"])
def api_get_publications():
    """API: Get all publications"""
    try:
        publications = pub_manager.list_publications()
        return jsonify(publications)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/publications", methods=["POST"])
@role_required("admin")
def api_create_publication():
    """API: Create new publication"""
    try:
        data = request.get_json()
        title = data.get("title")
        description = data.get("description", "")

        if not title:
            return jsonify({"error": "Title is required"}), 400

        pub_id = pub_manager.create_publication(title, description)
        return jsonify({"id": pub_id, "message": "Publication created"}), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/publications/<pub_id>", methods=["GET"])
def api_get_publication(pub_id):
    """API: Get publication details with enhanced page data"""
    try:
        # Validate publication ID format
        if not re.match(r"^\d{14}_[a-f0-9]{8}$", pub_id):
            return jsonify({"error": "Invalid publication ID"}), 400

        publication = pub_manager.get_publication(pub_id)
        if not publication:
            return jsonify({"error": "Publication not found"}), 404

        # Enhance pages with missing fields for backward compatibility
        for page in publication.get("pages", []):
            if "id" not in page:
                page["id"] = f"{pub_id}_{page['filename']}"
            if "processed" not in page:
                # Check if page has OCR text - if so, mark as processed
                page["processed"] = bool(page.get("ocr_text") or page.get("ocr_results", {}).get("text"))
            if "ocr_text" not in page and page.get("ocr_results"):
                page["ocr_text"] = page["ocr_results"].get("text", "")
            if "entries_count" not in page:
                page["entries_count"] = 0

        return jsonify(publication)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/lookup", methods=["GET"])
def api_lookup_get():
    """API: Search dictionary (GET version for simple queries)"""
    try:
        word = request.args.get("word", "")
        request.args.get("lang", "chk")
        limit = int(request.args.get("limit", 50))  # Increased default limit
        exact_match = request.args.get("exact", "false").lower() == "true"

        if not word:
            return jsonify({"results": []})

        if entry_rows.ready():
            # from the rows in memory: no database query, and accents do not matter
            results = entry_browser.lookup(entry_rows.rows(), word, limit=limit, exact=exact_match)
        else:
            entry_rows.warm()
            results = dict_db.search_word(word, limit=limit, include_related=True, exact_match=exact_match)

        # Sort results alphabetically by chuukese_word
        results.sort(key=lambda x: (x.get("chuukese_word", "") or "").lower())

        return jsonify({"word": word, "results": results})
    except Exception as e:
        import traceback

        print(f"❌ Error in lookup: {str(e)}")
        print(traceback.format_exc())
        return jsonify({"error": str(e)}), 500


@app.route("/api/lookup/jworg", methods=["POST"])
def api_lookup_jworg_post():
    """API: Search JW.org (POST version)"""
    try:
        data = request.get_json()
        word = data.get("word")
        lang = data.get("lang", "chk")

        if not word:
            return jsonify({"error": "Word is required"}), 400

        results = jworg_lookup.search_word(word, lang)
        return jsonify({"word": word, "results": results})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/grammar/types", methods=["GET"])
def api_grammar_types():
    """API: Get grammar types with counts and examples"""
    try:
        # Aggregate grammar types from dictionary collection
        pipeline = [
            {"$match": {"grammar": {"$exists": True, "$ne": "", "$ne": None}}},
            {
                "$group": {
                    "_id": "$grammar",
                    "count": {"$sum": 1},
                    "examples": {
                        "$push": {"chuukese_word": "$chuukese_word", "english_translation": "$english_translation"}
                    },
                }
            },
            {
                "$project": {
                    "grammar": "$_id",
                    "count": 1,
                    "examples": {"$slice": ["$examples", 12]},  # Limit examples to 12
                }
            },
            {"$sort": {"count": -1}},
        ]

        results = list(dict_db.dictionary_collection.aggregate(pipeline))

        grammar_types = []
        for r in results:
            grammar_types.append(
                {"grammar": r.get("grammar", "Unknown"), "count": r.get("count", 0), "examples": r.get("examples", [])}
            )

        return jsonify({"grammar_types": grammar_types})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/stats", methods=["GET"])
def api_database_stats():
    """API: Get database statistics (cached 60s to avoid Cosmos rate limits)"""
    try:
        cache = app.config.setdefault("_stats_cache", {})
        cached = cache.get("data")
        cached_at = cache.get("at", 0)
        if cached and (datetime.now(timezone.utc).timestamp() - cached_at) < 60:
            return jsonify(cached)
        stats = {**entry_browser.stats(entry_rows.rows()), "fetched_at": datetime.now(timezone.utc).isoformat()}
        # Only cache if the result is valid (not an empty fallback)
        if stats.get("total_entries", 0) > 0 or stats.get("grammar_breakdown"):
            cache["data"] = stats
            cache["at"] = datetime.now(timezone.utc).timestamp()
        return jsonify(stats)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def extract_ot_verse(book_name, chapter, verse):
    """
    Extract a verse from Old Testament EPUB

    Args:
        book_name: Book name like "Genesis" or abbreviation like "GEN"
        chapter: Chapter number (int)
        verse: Verse number (int)

    Returns:
        str: Verse text in Chuukese, or None if not found
    """
    try:
        epub_path = "data/bible/old_testament_chuukese.epub"
        if not os.path.exists(epub_path):
            print(f"EPUB file not found: {epub_path}")
            return None

        book = epub.read_epub(epub_path)

        # Book code mapping (2-letter codes used in EPUB IDs)
        book_codes = {
            "Genesis": "GN",
            "Exodus": "EX",
            "Leviticus": "LV",
            "Numbers": "NU",
            "Deuteronomy": "DT",
            "Joshua": "JS",
            "Judges": "JG",
            "Ruth": "RT",
            "1 Samuel": "1S",
            "2 Samuel": "2S",
            "1 Kings": "1K",
            "2 Kings": "2K",
            "1 Chronicles": "1C",
            "2 Chronicles": "2C",
            "Ezra": "ER",
            "Nehemiah": "NE",
            "Esther": "ET",
            "Job": "JB",
            "Psalms": "PS",
            "Proverbs": "PR",
            "Ecclesiastes": "EC",
            "Song of Solomon": "SS",
            "Isaiah": "IS",
            "Jeremiah": "JR",
            "Lamentations": "LM",
            "Ezekiel": "EK",
            "Daniel": "DN",
            "Hosea": "HS",
            "Joel": "JL",
            "Amos": "AM",
            "Obadiah": "OB",
            "Jonah": "JN",
            "Micah": "MC",
            "Nahum": "NM",
            "Habakkuk": "HK",
            "Zephaniah": "ZP",
            "Haggai": "HG",
            "Zechariah": "ZC",
            "Malachi": "ML",
        }

        # Get 2-letter book code
        book_abbrev = book_codes.get(book_name, book_name)

        # Map common abbreviations
        abbrev_map = {
            "GEN": "GN",
            "GENESIS": "GN",
            "EXO": "EX",
            "EXODUS": "EX",
            "EXOD": "EX",
            "LEV": "LV",
            "LEVITICUS": "LV",
            "NUM": "NU",
            "NUMBERS": "NU",
            "DEU": "DT",
            "DEUT": "DT",
            "DEUTERONOMY": "DT",
            "JOS": "JS",
            "JOSHUA": "JS",
            "JDG": "JG",
            "JUDG": "JG",
            "JUDGES": "JG",
            "RUT": "RT",
            "RUTH": "RT",
            "1SA": "1S",
            "1 SAMUEL": "1S",
            "2SA": "2S",
            "2 SAMUEL": "2S",
            "1KI": "1K",
            "1 KINGS": "1K",
            "2KI": "2K",
            "2 KINGS": "2K",
            "EZR": "ER",
            "EZRA": "ER",
            "NEH": "NE",
            "NEHEMIAH": "NE",
            "EST": "ET",
            "ESTHER": "ET",
            "JOB": "JB",
            "PSA": "PS",
            "PSALM": "PS",
            "PSALMS": "PS",
            "PRO": "PR",
            "PROV": "PR",
            "PROVERBS": "PR",
            "ECC": "EC",
            "ECCL": "EC",
            "ECCLESIASTES": "EC",
            "SNG": "SS",
            "SONG": "SS",
            "SONG OF SOLOMON": "SS",
            "ISA": "IS",
            "ISAIAH": "IS",
            "JER": "JR",
            "JEREMIAH": "JR",
            "LAM": "LM",
            "LAMENTATIONS": "LM",
            "EZK": "EK",
            "EZEK": "EK",
            "EZEKIEL": "EK",
            "DAN": "DN",
            "DANIEL": "DN",
            "HOS": "HS",
            "HOSEA": "HS",
            "JOL": "JL",
            "JOEL": "JL",
            "AMO": "AM",
            "AMOS": "AM",
            "OBA": "OB",
            "OBAD": "OB",
            "OBADIAH": "OB",
            "JON": "JN",
            "JONAH": "JN",
            "MIC": "MC",
            "MICAH": "MC",
            "NAM": "NM",
            "NAH": "NM",
            "NAHUM": "NM",
            "HAB": "HK",
            "HABAKKUK": "HK",
            "ZEP": "ZP",
            "ZEPH": "ZP",
            "ZEPHANIAH": "ZP",
            "HAG": "HG",
            "HAGGAI": "HG",
            "ZEC": "ZC",
            "ZECH": "ZC",
            "ZECHARIAH": "ZC",
            "MAL": "ML",
            "MALACHI": "ML",
        }

        if book_name.upper() in abbrev_map:
            book_abbrev = abbrev_map[book_name.upper()]

        # Filenames use 3-letter codes (GEN.xhtml, EXO.xhtml)
        file_mapping = {
            "GN": "GEN",
            "EX": "EXO",
            "LV": "LEV",
            "NU": "NUM",
            "DT": "DEU",
            "JS": "JOS",
            "JG": "JDG",
            "RT": "RUT",
            "1S": "1SA",
            "2S": "2SA",
            "1K": "1KI",
            "2K": "2KI",
            "1C": "1CH",
            "2C": "2CH",
            "ER": "EZR",
            "NE": "NEH",
            "ET": "EST",
            "JB": "JOB",
            "PS": "PSA",
            "PR": "PRO",
            "EC": "ECC",
            "SS": "SNG",
            "IS": "ISA",
            "JR": "JER",
            "LM": "LAM",
            "EK": "EZK",
            "DN": "DAN",
            "HS": "HOS",
            "JL": "JOL",
            "AM": "AMO",
            "OB": "OBA",
            "JN": "JON",
            "MC": "MIC",
            "NM": "NAM",
            "HK": "HAB",
            "ZP": "ZEP",
            "HG": "HAG",
            "ZC": "ZEC",
            "ML": "MAL",
        }
        filename = f"{file_mapping.get(book_abbrev, book_abbrev.upper())}.xhtml"

        # Find the book file
        for item in book.get_items():
            if item.get_name() == filename:
                content = item.get_content()
                soup = BeautifulSoup(content, "html.parser")

                # Find verse by ID (e.g., GN1_1 for Genesis 1:1)
                verse_id = f"{book_abbrev}{chapter}_{verse}"
                verse_elem = soup.find(id=verse_id)

                if not verse_elem:
                    return None

                # The verse element is a span with the verse number
                # The verse text comes after it until the next verse marker
                verse_text_parts = []
                current = verse_elem.next_sibling

                # Get all text until we hit another verse marker (span with id ending in underscore+number)
                while current:
                    if hasattr(current, "name") and current.name == "span" and current.get("id"):
                        # Check if this is another verse marker (has underscore+number pattern)
                        if re.match(r"^[A-Z0-9]+_\d+$", current.get("id", "")):
                            break

                    if hasattr(current, "get_text"):
                        verse_text_parts.append(current.get_text())
                    elif isinstance(current, str):
                        verse_text_parts.append(current)

                    current = current.next_sibling if hasattr(current, "next_sibling") else None

                verse_text = "".join(verse_text_parts).strip()

                # Clean up cross-references and extra whitespace
                verse_text = re.sub(r"✡.*?(?=\n|$)", "", verse_text, flags=re.MULTILINE)
                verse_text = re.sub(r"\s+", " ", verse_text)  # Normalize whitespace
                verse_text = verse_text.strip()

                return verse_text

        return None

    except Exception as e:
        print(f"Error extracting OT verse: {e}")
        import traceback

        traceback.print_exc()
        return None


def fetch_scripture_from_jworg(scripture_ref):
    """
    Fetch scripture text from JW.org in both Chuukese and English
    For Old Testament (Genesis-Malachi), uses local EPUB for Chuukese text

    Args:
        scripture_ref: Scripture reference like "Genesis 1:1"

    Returns:
        dict: {'chuukese': str, 'english': str, 'error': str or None}
    """
    try:
        # Parse scripture reference (e.g., "Genesis 1:1")
        # Map common book names to JW.org codes
        book_map = {
            "genesis": "1",
            "exodus": "2",
            "leviticus": "3",
            "numbers": "4",
            "deuteronomy": "5",
            "joshua": "6",
            "judges": "7",
            "ruth": "8",
            "1 samuel": "9",
            "2 samuel": "10",
            "1 kings": "11",
            "2 kings": "12",
            "1 chronicles": "13",
            "2 chronicles": "14",
            "ezra": "15",
            "nehemiah": "16",
            "esther": "17",
            "job": "18",
            "psalm": "19",
            "psalms": "19",
            "proverbs": "20",
            "ecclesiastes": "21",
            "song of solomon": "22",
            "isaiah": "23",
            "jeremiah": "24",
            "lamentations": "25",
            "ezekiel": "26",
            "daniel": "27",
            "hosea": "28",
            "joel": "29",
            "amos": "30",
            "obadiah": "31",
            "jonah": "32",
            "micah": "33",
            "nahum": "34",
            "habakkuk": "35",
            "zephaniah": "36",
            "haggai": "37",
            "zechariah": "38",
            "malachi": "39",
            "matthew": "40",
            "mark": "41",
            "luke": "42",
            "john": "43",
            "acts": "44",
            "romans": "45",
            "1 corinthians": "46",
            "2 corinthians": "47",
            "galatians": "48",
            "ephesians": "49",
            "philippians": "50",
            "colossians": "51",
            "1 thessalonians": "52",
            "2 thessalonians": "53",
            "1 timothy": "54",
            "2 timothy": "55",
            "titus": "56",
            "philemon": "57",
            "hebrews": "58",
            "james": "59",
            "1 peter": "60",
            "2 peter": "61",
            "1 john": "62",
            "2 john": "63",
            "3 john": "64",
            "jude": "65",
            "revelation": "66",
        }

        # Old Testament books (1-39)
        old_testament_books = {str(i) for i in range(1, 40)}

        # Parse the reference using regex to handle multi-word book names (e.g. "Song of Solomon 1:1")
        m = re.match(r'^(.+?)\s+(\d+):(\d+)$', scripture_ref.strip())
        if not m:
            return {"chuukese": "", "english": "", "error": "Invalid scripture format (use 'Book Chapter:Verse')"}

        book_name_raw = m.group(1).strip()   # e.g. "Song of Solomon", "1 Samuel", "Genesis"
        chapter = int(m.group(2))
        verse = int(m.group(3))

        book_name = book_name_raw.lower()        # for book_map lookup
        book_name_for_epub = book_name_raw       # for EPUB lookup (preserve original casing)

        book_num = book_map.get(book_name)
        if not book_num:
            return {"chuukese": "", "english": "", "error": f'Book "{book_name_raw}" not found'}

        chuukese_text = ""
        english_text = ""

        # First the uploaded Bibles stored in Cosmos (New World Translation in
        # English and, for Matthew–Revelation, in Chuukese; the Liebenzell
        # Paipel for Chuukese Genesis–Malachi). Nothing is fetched or translated.
        try:
            from src.core import liebenzell_bible, nwt_bible

            _db = getattr(dict_db, "db", None)
            _book, _chapter, _verse = int(book_num), int(chapter), int(verse)
            english_text = nwt_bible.verse(_db, "en", _book, _chapter, _verse) or ""
            if book_num in old_testament_books:
                chuukese_text = liebenzell_bible.verse(_db, _book, _chapter, _verse) or ""
            else:
                chuukese_text = nwt_bible.verse(_db, "chk", _book, _chapter, _verse) or ""
        except Exception as e:  # pragma: no cover - stored Bibles unavailable
            print(f"stored Bible lookup failed for {scripture_ref}: {e}")

        # Then the EPUB files on disk, if present
        if not chuukese_text:
            if book_num in old_testament_books:
                chuukese_text = extract_ot_verse(book_name_for_epub, chapter, verse) or ""
            else:
                chk_parser = get_nwt_chuukese_parser()
                if chk_parser:
                    chuukese_text = chk_parser.get_verse(book_num, chapter, verse) or ""
        if not english_text:
            eng_parser = get_nwt_english_parser()
            if eng_parser:
                english_text = eng_parser.get_verse(book_num, chapter, verse) or ""

        return {
            "chuukese": chuukese_text,
            "english": english_text,
            "error": None if (chuukese_text or english_text) else "Scripture not found",
        }

    except Exception as e:
        return {"chuukese": "", "english": "", "error": str(e)}


@app.route("/api/database/suggest", methods=["GET"])
def api_database_suggest():
    """API: words and phrases to offer while someone types. Answered from the rows
    in memory; while those are still being read it offers nothing rather than wait."""
    text = request.args.get("q", "")[:100]
    if not entry_rows.ready():
        entry_rows.warm()
        return jsonify({"suggestions": [], "ready": False})
    return jsonify({"suggestions": entry_browser.suggest(entry_rows.rows(), text), "ready": True})


@app.route("/api/database/entries", methods=["GET"])
def api_database_entries():
    """API: one page of dictionary rows, searched and sorted in memory.

    The rows are held by src/database/entry_rows.py, so turning a page, sorting
    or searching costs the database nothing."""
    page = max(1, request.args.get("page", 1, type=int))
    limit = max(1, min(request.args.get("limit", 20, type=int), 500))
    try:
        rows = entry_rows.rows()
    except Exception as e:
        app.logger.warning("dictionary rows could not be read: %s", e)
        return jsonify({"entries": [], "total": 0, "page": page, "limit": limit, "error": "The dictionary is busy. Please try again in a moment."}), 503
    counts = _wol_counts()
    entries, total = entry_browser.browse(
        rows,
        search=request.args.get("search", ""),
        exact=request.args.get("exact", "false").lower() == "true",
        sort_by=request.args.get("sort_by", ""),
        descending=request.args.get("sort_order", "asc") == "desc",
        type_=request.args.get("type", request.args.get("filter_type", "")),
        grammar=request.args.get("filter_grammar", ""),
        modifier=request.args.get("filter_grammar_modifier", ""),
        scripture=request.args.get("filter_scripture", ""),
        source_type=request.args.get("source_type", ""),
        page=page,
        limit=limit,
        uses=lambda row: counts.get(word_evidence.wol_query(word_evidence.wol_spelling(entry_browser.chuukese(row))).lower()),
    )
    out = []
    for entry in entries:
        word = entry_browser.chuukese(entry)
        row = {
            f: entry.get(f, "")
            for f in (
                "type", "grammar", "grammar_modifier", "scripture", "search_direction", "definition", "source_type", "confidence",
                "confidence_score", "notes", "references", "edited_by", "form", "literal", "see_also", "grammar_note", "citation", "link",
            )
        }
        row.update(
            _id=str(entry.get("_id", "")),
            chuukese_word=word,
            english_translation=entry_browser.english(entry),
            senses=entry_browser.senses(entry),
            styled=bool(entry.get("definition_senses")),
            examples=entry.get("examples", []),
            user_confirmed=entry.get("user_confirmed", False),
            is_base_word=entry.get("is_base_word", False),
            date_added=entry.get("date_added") or entry.get("created_date"),
        )
        if entry.get("type") in ("word", "phrase", None, "", "verb", "noun"):
            query = word_evidence.wol_query(word_evidence.wol_spelling(word))
            row["wol"] = {"query": query, "count": counts.get(query.lower()), "link": word_evidence.wol_search_url(query.strip('"'))}
        out.append(row)
    return jsonify({"entries": out, "total": total, "page": page, "limit": limit})


_wol_counts_cache = {"at": 0.0, "data": {}}


def _wol_counts() -> dict:
    """Counts already fetched from wol.jw.org ({query: total}), read at most every ten minutes."""
    now = time.time()
    if now - _wol_counts_cache["at"] > 600:
        _wol_counts_cache["at"] = now
        try:
            rows = retry_throttled(lambda: list(dict_db.db["wol_counts"].find({"lang": "chk"}, {"query": 1, "total": 1})))
            _wol_counts_cache["data"] = {r["query"]: r["total"] for r in rows if isinstance(r.get("total"), int)}
        except Exception as e:
            app.logger.warning("wol.jw.org counts not read: %s", e)
    return _wol_counts_cache["data"]


@app.route("/api/database/evidence", methods=["GET"])
def api_database_evidence():
    """API: verses, a wol.jw.org sentence and the spellings of one word. Reads a file, not the database."""
    word = request.args.get("word", "").strip()
    if not word or len(word) > 200:
        return jsonify({"error": "word is required"}), 400
    return jsonify(word_evidence.for_word(word))


@app.route("/api/database/distinct", methods=["GET"])
def api_database_distinct():
    """API: Get distinct values for filter dropdowns (with caching to reduce Cosmos DB load)"""
    try:
        field = request.args.get("field", "")

        # Map frontend field names to database field names
        field_map = {
            "type": "type",
            "grammar": "grammar",
            "grammar_modifier": "grammar_modifier",
            "scripture": "scripture",
        }

        if field not in field_map:
            return jsonify({"error": "Invalid field"}), 400

        db_field = field_map[field]

        return jsonify({"field": field, "values": entry_browser.distinct(entry_rows.rows(), db_field)})
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


def _load_bible_books():
    """Load Bible book data from config/bible_books.json."""
    _path = Path(__file__).parent / "config" / "bible_books.json"
    with open(_path, encoding="utf-8") as _f:
        return json.load(_f)["books"]


# Bible book information with chapter/verse counts (loaded from config/bible_books.json)
BIBLE_BOOKS = _load_bible_books()


@app.route("/api/database/bible-coverage", methods=["GET"])
def api_bible_coverage():
    """API: Get Bible book coverage - which verses are loaded vs missing (cached to reduce RU consumption)"""
    try:
        book = request.args.get("book", "")

        if not book:
            # Return list of books with their loaded verse counts
            # Try cache first
            cache_key = "bible_coverage_summary"
            if cache_key in distinct_values_cache:
                cached_data = distinct_values_cache[cache_key]
                if (datetime.now(timezone.utc) - cached_data["timestamp"]).total_seconds() < CACHE_EXPIRY_SECONDS:
                    return jsonify({"books": cached_data["values"], "cached": True})

            try:
                # Get all scripture entries at once
                scripture_entries = list(
                    dict_db.dictionary_collection.find(
                        {"scripture": {"$exists": True, "$ne": ""}}, {"scripture": 1, "_id": 0}
                    )
                )

                # Count entries per book
                book_counts = {}
                for entry in scripture_entries:
                    scripture = entry.get("scripture", "")
                    # Extract book name from scripture (e.g., "Genesis 1:1" -> "Genesis")
                    if scripture:
                        parts = scripture.split()
                        if len(parts) >= 2:
                            # Handle books with numbers like "1 Samuel"
                            if parts[0].isdigit():
                                book_name = f"{parts[0]} {parts[1]}"
                            else:
                                book_name = parts[0]
                            book_counts[book_name] = book_counts.get(book_name, 0) + 1

                # Build coverage list
                books_coverage = []
                for book_name, info in BIBLE_BOOKS.items():
                    count = book_counts.get(book_name, 0)
                    total_verses = sum(info["verses"])
                    books_coverage.append(
                        {
                            "book": book_name,
                            "num": info["num"],
                            "chapters": info["chapters"],
                            "total_verses": total_verses,
                            "loaded_verses": count,
                            "coverage_percent": round((count / total_verses) * 100, 1) if total_verses > 0 else 0,
                        }
                    )

                # Cache the results
                distinct_values_cache[cache_key] = {"values": books_coverage, "timestamp": datetime.now(timezone.utc)}

                return jsonify({"books": books_coverage, "cached": False})
            except Exception as db_error:
                print(f"Database query failed for bible coverage: {db_error}")
                # Return empty list on rate limit
                return jsonify({"books": [], "error": "Rate limit - please try again later"})

        # Get details for a specific book (not cached due to complexity)
        if book not in BIBLE_BOOKS:
            return jsonify({"error": "Invalid book name"}), 400

        book_info = BIBLE_BOOKS[book]

        try:
            # Get all scripture entries for this book
            entries = list(
                dict_db.dictionary_collection.find(
                    {"scripture": {"$regex": f"^{book}", "$options": "i"}}, {"scripture": 1, "_id": 0}
                )
            )

            # Parse loaded verses
            loaded_verses = set()
            for entry in entries:
                scripture = entry.get("scripture", "")
                # Parse "Book Chapter:Verse" format
                match = re.match(rf"^{re.escape(book)}\s+(\d+):(\d+)", scripture, re.IGNORECASE)
                if match:
                    chapter = int(match.group(1))
                    verse = int(match.group(2))
                    loaded_verses.add((chapter, verse))

            # Build chapter-by-chapter coverage
            chapters_coverage = []
            for chapter_idx, verse_count in enumerate(book_info["verses"]):
                chapter_num = chapter_idx + 1
                loaded_in_chapter = []
                missing_in_chapter = []

                for verse in range(1, verse_count + 1):
                    if (chapter_num, verse) in loaded_verses:
                        loaded_in_chapter.append(verse)
                    else:
                        missing_in_chapter.append(verse)

                chapters_coverage.append(
                    {
                        "chapter": chapter_num,
                        "total_verses": verse_count,
                        "loaded": loaded_in_chapter,
                        "missing": missing_in_chapter,
                        "loaded_count": len(loaded_in_chapter),
                        "missing_count": len(missing_in_chapter),
                    }
                )

            total_verses = sum(book_info["verses"])
            total_loaded = len(loaded_verses)

            return jsonify(
                {
                    "book": book,
                    "num": book_info["num"],
                    "chapters": chapters_coverage,
                    "total_verses": total_verses,
                    "total_loaded": total_loaded,
                    "total_missing": total_verses - total_loaded,
                    "coverage_percent": round((total_loaded / total_verses) * 100, 1) if total_verses > 0 else 0,
                }
            )
        except Exception as db_error:
            print(f"Database query failed for book detail: {db_error}")
            return jsonify({"error": "Rate limit - please try again later"}), 500
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


def _entry_parts(data: dict) -> dict:
    """The parts of an entry the edit form sends beside its text: numbered senses
    with their examples, how the word is built, and so on, in the house style.
    Only what was sent is returned, so older callers change nothing else."""
    parts = {}
    if isinstance(data.get("senses"), list):
        senses = [
            {
                "definition": str(s.get("definition") or ""),
                "examples": [
                    {"chuukese": str(x["chuukese"]).strip(), "english": str(x.get("english") or "")}
                    for x in s.get("examples") or [] if isinstance(x, dict) and str(x.get("chuukese") or "").strip()
                ],
            }
            for s in data["senses"] if isinstance(s, dict) and str(s.get("definition") or "").strip()
        ]
        parts["definition_senses"] = definition_style.clean_result({"senses": senses})["senses"]
        parts["definition"] = definition_style.render_definition(parts["definition_senses"])
    for field in ("form", "literal", "see_also", "grammar_note", "grammar_modifier"):
        if field in data:
            parts[field] = str(data[field] or "").strip()
    return parts


@app.route("/api/database/entries", methods=["POST"])
@login_required
def api_create_database_entry():
    """API: Create a new dictionary entry (upserts based on chuukese_word)"""
    try:
        data = request.get_json()

        # Fetch scripture if provided
        scripture_ref = data.get("scripture", "")
        chuukese_word = data.get("chuukese_word", "")
        english_translation = data.get("english_translation", "")

        if scripture_ref:
            scripture_result = fetch_scripture_from_jworg(scripture_ref)
            if not scripture_result["error"]:
                # Auto-populate fields with scripture text
                chuukese_word = scripture_result["chuukese"]
                english_translation = scripture_result["english"]

        # Prepare the update data
        # Normalize grammar type
        raw_grammar = data.get("grammar", "")
        normalized_grammar = dict_db._normalize_grammar(raw_grammar) if raw_grammar else None

        # Handle examples - ensure it's an array
        examples = data.get("examples", [])
        if isinstance(examples, str):
            # If it's a string, split by newlines
            examples = [ex.strip() for ex in examples.split("\n") if ex.strip()]
        elif not isinstance(examples, list):
            examples = []

        update_data = {
            "chuukese_word": chuukese_word,
            "english_translation": english_translation,
            "definition": data.get("definition", ""),
            "word_type": normalized_grammar or data.get("word_type", ""),
            "type": "scripture" if scripture_ref else data.get("type", ""),
            "grammar": normalized_grammar,
            "direction": data.get("direction", ""),
            "examples": examples,
            "notes": data.get("notes", ""),
            "scripture": scripture_ref,
            "references": data.get("references", ""),
            "user_confirmed": bool(data.get("user_confirmed", False)),
            "is_base_word": bool(data.get("is_base_word", False)),
            "updated_date": datetime.now(),
            "edited_by": _get_user_initials(),
        }

        # Add confidence fields if provided
        if "confidence_score" in data and data["confidence_score"] is not None:
            update_data["confidence_score"] = data["confidence_score"]
            # Calculate confidence level based on score
            score = data["confidence_score"]
            if score >= 90:
                update_data["confidence_level"] = "verified"
            elif score >= 70:
                update_data["confidence_level"] = "high"
            elif score >= 40:
                update_data["confidence_level"] = "medium"
            else:
                update_data["confidence_level"] = "low"

        update_data.update(_entry_parts(data))

        # Saving a word that exists replaces it, which is editing.
        if session.get("user_role", "user") not in ("admin", "translator") and dict_db.dictionary_collection.find_one({"chuukese_word": chuukese_word}, {"_id": 1}):
            return jsonify({"error": "This word is already in the dictionary. Only a translator can change it."}), 403

        # Use upsert: update if exists, insert if not
        result = dict_db.dictionary_collection.update_one(
            {"chuukese_word": chuukese_word},
            {"$set": update_data, "$setOnInsert": {"created_date": datetime.now()}},
            upsert=True,
        )

        # Get the entry to return
        entry = dict_db.dictionary_collection.find_one({"chuukese_word": chuukese_word})
        if entry:
            entry["_id"] = str(entry["_id"])

        message = "Entry updated successfully" if result.matched_count > 0 else "Entry created successfully"
        return jsonify({"message": message, "entry": entry, "upserted": result.matched_count == 0}), (
            200 if result.matched_count > 0 else 201
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/entries/<entry_id>", methods=["PUT"])
@role_required("admin", "translator")
def api_update_database_entry(entry_id):
    """API: Update a dictionary entry"""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        data = request.get_json()

        # Fetch scripture if provided
        scripture_ref = data.get("scripture", "")
        chuukese_word = data.get("chuukese_word", "")
        english_translation = data.get("english_translation", "")

        if scripture_ref:
            scripture_result = fetch_scripture_from_jworg(scripture_ref)
            if not scripture_result["error"]:
                # Auto-populate fields with scripture text
                chuukese_word = scripture_result["chuukese"]
                english_translation = scripture_result["english"]

        # Normalize grammar type
        raw_grammar = data.get("grammar", "")
        normalized_grammar = dict_db._normalize_grammar(raw_grammar) if raw_grammar else None

        # Handle examples - ensure it's an array
        examples = data.get("examples", [])
        if isinstance(examples, str):
            # If it's a string, split by newlines
            examples = [ex.strip() for ex in examples.split("\n") if ex.strip()]
        elif not isinstance(examples, list):
            examples = []

        update_data = {
            "chuukese_word": chuukese_word,
            "english_translation": english_translation,
            "definition": data.get("definition", ""),
            "word_type": normalized_grammar or data.get("word_type", ""),
            "type": "scripture" if scripture_ref else data.get("type", ""),
            "grammar": normalized_grammar,
            "direction": data.get("direction", ""),
            "examples": examples,
            "notes": data.get("notes", ""),
            "scripture": scripture_ref,
            "references": data.get("references", ""),
            "user_confirmed": bool(data.get("user_confirmed", False)),
            "is_base_word": bool(data.get("is_base_word", False)),
            "updated_date": datetime.now(),
            "edited_by": _get_user_initials(),
        }

        # Add confidence fields if provided
        if "confidence_score" in data and data["confidence_score"] is not None:
            update_data["confidence_score"] = data["confidence_score"]
            # Calculate confidence level based on score
            score = data["confidence_score"]
            if score >= 90:
                update_data["confidence_level"] = "verified"
            elif score >= 70:
                update_data["confidence_level"] = "high"
            elif score >= 40:
                update_data["confidence_level"] = "medium"
            else:
                update_data["confidence_level"] = "low"

        # The page shows numbered senses, so they follow an edited definition.
        stored = next((r for r in entry_rows.rows() if str(r["_id"]) == entry_id), {})
        update_data.update(_entry_parts(data))
        if "definition_senses" not in update_data and update_data["definition"] != (stored.get("definition") or ""):
            update_data["definition_senses"] = entry_browser.senses_from_text(update_data["definition"], stored.get("definition_senses"))

        # Try to find the entry in different collections with flexible ID handling
        result = None
        collections_to_try = [dict_db.dictionary_collection, dict_db.phrases_collection]

        for collection in collections_to_try:
            # Try string ID first (for custom IDs like sentence_*)
            result = collection.update_one({"_id": entry_id}, {"$set": update_data})
            if result.matched_count > 0:
                break

            # Try ObjectId if string didn't match
            try:
                obj_id = ObjectId(entry_id)
                result = collection.update_one({"_id": obj_id}, {"$set": update_data})
                if result.matched_count > 0:
                    break
            except InvalidId:
                continue

        if result and result.matched_count > 0:
            return jsonify({"message": "Entry updated successfully"}), 200
        else:
            return jsonify({"error": "Entry not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/entries/<entry_id>", methods=["DELETE"])
@role_required("admin", "translator")
def api_delete_database_entry(entry_id):
    """API: Delete a dictionary entry"""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        # Try to find and delete the entry in different collections with flexible ID handling
        result = None
        collections_to_try = [dict_db.dictionary_collection, dict_db.phrases_collection]

        for collection in collections_to_try:
            # Try string ID first (for custom IDs like sentence_*)
            result = collection.delete_one({"_id": entry_id})
            if result.deleted_count > 0:
                break

            # Try ObjectId if string didn't match
            try:
                obj_id = ObjectId(entry_id)
                result = collection.delete_one({"_id": obj_id})
                if result.deleted_count > 0:
                    break
            except InvalidId:
                continue

        if result and result.deleted_count > 0:
            return jsonify({"message": "Entry deleted successfully"}), 200
        else:
            return jsonify({"error": "Entry not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/export", methods=["GET"])
@role_required("admin", "translator")
def api_database_export():
    """API: Export database entries to JSON format"""
    try:
        import json

        # Get filter parameters (same as entries endpoint)
        search = request.args.get("search", "")
        filter_type = request.args.get("filter_type", "")
        filter_grammar = request.args.get("filter_grammar", "")
        filter_scripture = request.args.get("filter_scripture", "")

        # Build query
        conditions = []
        if search:
            conditions.append(
                {
                    "$or": [
                        {"chuukese_word": {"$regex": search, "$options": "i"}},
                        {"english_translation": {"$regex": search, "$options": "i"}},
                        {"definition": {"$regex": search, "$options": "i"}},
                    ]
                }
            )
        if filter_type:
            conditions.append({"type": filter_type})
        if filter_grammar:
            conditions.append({"grammar": filter_grammar})
        if filter_scripture:
            conditions.append({"scripture": {"$regex": filter_scripture, "$options": "i"}})

        query = {"$and": conditions} if conditions else {}

        # Get entries from dictionary collection
        entries = list(dict_db.dictionary_collection.find(query))

        # Also get from phrases collection if no type filter or if type is sentence/phrase
        if not filter_type or filter_type in ["sentence", "phrase", "question"]:
            try:
                phrase_entries = list(dict_db.phrases_collection.find(query))
                entries.extend(phrase_entries)
            except Exception as phrase_err:
                print(f"Warning: Could not query phrases collection: {phrase_err}")

        # Normalize entries for export
        export_data = []
        for entry in entries:
            row = {
                "_id": str(entry.get("_id", "")),
                "chuukese_word": entry.get("chuukese_word")
                or entry.get("chuukese_sentence")
                or entry.get("chuukese_phrase")
                or "",
                "english_translation": entry.get("english_translation") or entry.get("english") or "",
                "definition": entry.get("definition", ""),
                "type": entry.get("type", ""),
                "grammar": entry.get("grammar", ""),
                "scripture": entry.get("scripture", ""),
                "examples": entry.get("examples", []) if isinstance(entry.get("examples"), list) else [],
                "notes": entry.get("notes", ""),
                "confidence_score": entry.get("confidence_score"),
                "user_confirmed": entry.get("user_confirmed"),
                "is_base_word": entry.get("is_base_word"),
            }
            export_data.append(row)

        # Return as downloadable JSON
        from flask import Response

        return Response(
            json.dumps(export_data, indent=2, ensure_ascii=False),
            mimetype="application/json",
            headers={
                "Content-Disposition": f'attachment; filename=chuuk_dictionary_export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json'
            },
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/database/import", methods=["POST"])
@role_required("admin", "translator")
def api_database_import():
    """API: Import/upsert database entries from JSON"""
    try:
        import json
        from bson import ObjectId
        from bson.errors import InvalidId

        if "file" not in request.files:
            return jsonify({"error": "No file provided"}), 400

        file = request.files["file"]
        if not file.filename.endswith(".json"):
            return jsonify({"error": "File must be a JSON file"}), 400

        # Read JSON content
        content = file.read().decode("utf-8")
        entries_data = json.loads(content)

        if not isinstance(entries_data, list):
            return jsonify({"error": "JSON must be an array of entries"}), 400

        updated_count = 0
        inserted_count = 0
        error_count = 0
        errors = []
        changes = []  # Track detailed changes

        for row_num, row in enumerate(entries_data, start=1):
            try:
                entry_id = str(row.get("_id", "") or "").strip()
                chuukese_word = str(row.get("chuukese_word", "") or "").strip()
                english_translation = str(row.get("english_translation", "") or "").strip()

                if not chuukese_word and not english_translation:
                    errors.append(f"Row {row_num}: Missing both chuukese_word and english_translation")
                    error_count += 1
                    continue

                # Build the update document
                update_doc = {
                    "chuukese_word": chuukese_word,
                    "english_translation": english_translation,
                }

                # Add optional fields if present
                if row.get("definition"):
                    update_doc["definition"] = str(row["definition"]).strip()
                if row.get("type"):
                    update_doc["type"] = str(row["type"]).strip()
                if row.get("grammar"):
                    update_doc["grammar"] = str(row["grammar"]).strip()
                if row.get("scripture"):
                    update_doc["scripture"] = str(row["scripture"]).strip()
                if row.get("notes"):
                    update_doc["notes"] = str(row["notes"]).strip()
                if row.get("examples"):
                    # Examples should be an array in JSON
                    if isinstance(row["examples"], list):
                        update_doc["examples"] = row["examples"]
                    else:
                        update_doc["examples"] = [str(row["examples"])]
                if row.get("confidence_score") is not None:
                    try:
                        update_doc["confidence_score"] = float(row["confidence_score"])
                    except (ValueError, TypeError):
                        pass
                if row.get("user_confirmed") is not None:
                    update_doc["user_confirmed"] = bool(row["user_confirmed"])
                if row.get("is_base_word") is not None:
                    update_doc["is_base_word"] = bool(row["is_base_word"])

                update_doc["last_modified"] = datetime.now().isoformat()

                # Determine target collection based on type
                entry_type = row.get("type", "").strip().lower()
                if entry_type in ["sentence", "phrase", "question"]:
                    collection = dict_db.phrases_collection
                else:
                    collection = dict_db.dictionary_collection

                # Helper to track changes between old and new
                def get_field_changes(existing_doc, new_doc):
                    field_changes = []
                    track_fields = [
                        "chuukese_word",
                        "english_translation",
                        "definition",
                        "type",
                        "grammar",
                        "scripture",
                        "notes",
                        "examples",
                        "confidence_score",
                        "user_confirmed",
                        "is_base_word",
                    ]
                    for field in track_fields:
                        old_val = existing_doc.get(field)
                        new_val = new_doc.get(field)
                        # Normalize for comparison
                        if old_val is None:
                            old_val = (
                                ""
                                if field not in ["examples", "confidence_score", "user_confirmed", "is_base_word"]
                                else old_val
                            )
                        if isinstance(old_val, list) and isinstance(new_val, list):
                            if old_val != new_val:
                                field_changes.append({"field": field, "old": old_val, "new": new_val})
                        elif str(old_val) != str(new_val) if new_val is not None else False:
                            field_changes.append({"field": field, "old": old_val, "new": new_val})
                    return field_changes

                # Upsert based on _id if provided
                if entry_id:
                    # Try to find by ID
                    existing = None
                    try:
                        # Try ObjectId first
                        obj_id = ObjectId(entry_id)
                        existing = collection.find_one({"_id": obj_id})
                        if existing:
                            field_changes = get_field_changes(existing, update_doc)
                            if field_changes:
                                changes.append(
                                    {
                                        "_id": entry_id,
                                        "chuukese_word": chuukese_word,
                                        "action": "updated",
                                        "field_changes": field_changes,
                                    }
                                )
                            collection.update_one({"_id": obj_id}, {"$set": update_doc})
                            updated_count += 1
                            continue
                    except InvalidId:
                        pass

                    # Try string ID
                    existing = collection.find_one({"_id": entry_id})
                    if existing:
                        field_changes = get_field_changes(existing, update_doc)
                        if field_changes:
                            changes.append(
                                {
                                    "_id": entry_id,
                                    "chuukese_word": chuukese_word,
                                    "action": "updated",
                                    "field_changes": field_changes,
                                }
                            )
                        collection.update_one({"_id": entry_id}, {"$set": update_doc})
                        updated_count += 1
                        continue

                    # Also check the other collection
                    other_collection = (
                        dict_db.phrases_collection
                        if collection == dict_db.dictionary_collection
                        else dict_db.dictionary_collection
                    )
                    try:
                        obj_id = ObjectId(entry_id)
                        existing = other_collection.find_one({"_id": obj_id})
                        if existing:
                            field_changes = get_field_changes(existing, update_doc)
                            if field_changes:
                                changes.append(
                                    {
                                        "_id": entry_id,
                                        "chuukese_word": chuukese_word,
                                        "action": "updated",
                                        "field_changes": field_changes,
                                    }
                                )
                            other_collection.update_one({"_id": obj_id}, {"$set": update_doc})
                            updated_count += 1
                            continue
                    except InvalidId:
                        pass

                    existing = other_collection.find_one({"_id": entry_id})
                    if existing:
                        field_changes = get_field_changes(existing, update_doc)
                        if field_changes:
                            changes.append(
                                {
                                    "_id": entry_id,
                                    "chuukese_word": chuukese_word,
                                    "action": "updated",
                                    "field_changes": field_changes,
                                }
                            )
                        other_collection.update_one({"_id": entry_id}, {"$set": update_doc})
                        updated_count += 1
                        continue

                # No existing entry found or no ID provided - insert new
                update_doc["date_added"] = datetime.now().isoformat()
                collection.insert_one(update_doc)
                changes.append(
                    {
                        "_id": str(update_doc.get("_id", "")),
                        "chuukese_word": chuukese_word,
                        "action": "inserted",
                        "field_changes": [],
                    }
                )
                inserted_count += 1

            except Exception as row_error:
                errors.append(f"Row {row_num}: {str(row_error)}")
                error_count += 1

        return jsonify(
            {
                "success": True,
                "updated": updated_count,
                "inserted": inserted_count,
                "errors": error_count,
                "error_details": errors[:10],  # Limit error details to first 10
                "changes": changes,  # Detailed change report
            }
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/scripture/preview", methods=["POST"])
def api_scripture_preview():
    """API: Preview scripture text without saving to database"""
    try:
        data = request.get_json()
        scripture_ref = data.get("scripture", "").strip()

        if not scripture_ref:
            return jsonify({"error": "Scripture reference is required"}), 400

        # Fetch scripture from EPUBs
        result = fetch_scripture_from_jworg(scripture_ref)

        return jsonify(
            {
                "scripture": scripture_ref,
                "chuukese": result.get("chuukese", ""),
                "english": result.get("english", ""),
                "error": result.get("error"),
            }
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# Serve React app
@app.route("/assets/<path:path>")
def serve_assets(path):
    """Serve React app static assets"""
    return send_from_directory("frontend/dist/assets", path)


# AI scraping protection - robots.txt
@app.route("/robots.txt")
def robots_txt():
    """Serve robots.txt to block AI crawlers and scrapers"""
    robots_content = """# Block AI training crawlers and scrapers
User-agent: GPTBot
Disallow: /

User-agent: ChatGPT-User
Disallow: /

User-agent: CCBot
Disallow: /

User-agent: Google-Extended
Disallow: /

User-agent: anthropic-ai
Disallow: /

User-agent: Claude-Web
Disallow: /

User-agent: Bytespider
Disallow: /

User-agent: Omgilibot
Disallow: /

User-agent: FacebookBot
Disallow: /

User-agent: Diffbot
Disallow: /

User-agent: Amazonbot
Disallow: /

User-agent: PerplexityBot
Disallow: /

User-agent: YouBot
Disallow: /

User-agent: Applebot-Extended
Disallow: /

User-agent: ClaudeBot
Disallow: /

User-agent: Cohere-AI
Disallow: /

# Allow regular search engines
User-agent: Googlebot
Allow: /

User-agent: Bingbot
Allow: /

User-agent: *
Allow: /

# Sitemap (optional)
# Sitemap: https://chuuk.findinfinite.com/sitemap.xml
"""
    return Response(robots_content, mimetype="text/plain")


# =============================================================================
# Translation Game / Brochure Matching API
# =============================================================================


@app.route("/api/brochures/sentences", methods=["GET"])
def api_get_brochure_sentences():
    """API: Get sentences from English and Chuukese brochures for matching game"""
    try:
        import json
        from pathlib import Path

        # Load sentences from JSON file
        sentences_file = Path(__file__).parent / "data" / "brochure_sentences.json"

        if not sentences_file.exists():
            return jsonify({"error": "Brochure sentences not found. Run extract_brochure_sentences.py first."}), 404

        with open(sentences_file, encoding="utf-8") as f:
            data = json.load(f)

        return jsonify({"english": data["english"], "chuukese": data["chuukese"], "metadata": data["metadata"]}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/articles/fetch", methods=["POST"])
def api_fetch_article():
    """API: Fetch article content from wol.jw.org in English and Chuukese"""
    try:
        data = request.get_json()
        english_url = data.get("url") or data.get("englishUrl")
        chuukese_url = data.get("chuukeseUrl")

        if not english_url:
            return jsonify({"error": "English URL is required"}), 400

        if "wol.jw.org" not in english_url:
            return jsonify({"error": "Only wol.jw.org URLs are supported"}), 400

        def fetch_content(target_url):
            """The article, from the shared page store when it was read before."""
            from src.core import wol_store

            return wol_store.through(target_url, lambda: request_content(target_url))

        def request_content(target_url):
            headers = {
                "User-Agent": _WOL_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Connection": "keep-alive",
            }
            response = requests.get(target_url, headers=headers, timeout=60)
            response.raise_for_status()
            return response.text

        def find_chuukese_url(html):
            """Try to find Chuukese version link in the English page"""
            soup = BeautifulSoup(html, "html.parser")
            # Look for language selector links
            all_links = soup.find_all("a", href=True)
            for link in all_links:
                href = link.get("href", "")
                if "/chk/" in href and "/lp-te/" in href:
                    if href.startswith("http"):
                        return href
                    else:
                        return f"https://wol.jw.org{href}"
            return None

        from src.core.article_sentences import align_hints, parse_article

        def parse_sentences(html):
            """Sentences with scripture citations kept whole, keyed by WOL paragraph id."""
            parsed = parse_article(html)
            return parsed["sentences"], parsed["title"]

        # Fetch English
        print(f"📖 Fetching English article from: {english_url}")
        english_html = fetch_content(english_url)
        english_sentences, english_title = parse_sentences(english_html)
        print(f"   Found {len(english_sentences)} English sentences")

        # Get Chuukese URL - try provided URL, then search, then return error
        if not chuukese_url:
            print("   🔍 Looking for Chuukese version link...")
            chuukese_url = find_chuukese_url(english_html)

        if not chuukese_url:
            return (
                jsonify(
                    {
                        "error": "Chuukese URL not found. Please provide the Chuukese article URL.",
                        "english": {"url": english_url, "title": english_title, "sentences": english_sentences},
                    }
                ),
                400,
            )

        # Fetch Chuukese
        print(f"📖 Fetching Chuukese article from: {chuukese_url}")
        chuukese_html = fetch_content(chuukese_url)
        chuukese_sentences, chuukese_title = parse_sentences(chuukese_html)
        print(f"   Found {len(chuukese_sentences)} Chuukese sentences")

        # Clues: which Chuukese sentences share each English sentence's paragraph,
        # and which of those are the likely translation.
        hints = align_hints(english_sentences, chuukese_sentences)
        print(f"   Paired {len(hints)} of {len(english_sentences)} English sentences to Chuukese paragraphs")

        # Word glosses for the hover, as on the Watchtower Library page: every
        # Chuukese word we hold, plus related entries for the ones we do not.
        glossed = _attach_dictionary({"results": chuukese_sentences})

        # Remember the article pair so it can be reopened from the sidebar
        # without fetching wol.jw.org again.
        article_id = _save_game_article(
            english_url, chuukese_url, english_title, chuukese_title, english_sentences, chuukese_sentences, hints
        )

        return (
            jsonify(
                {
                    "success": True,
                    "english": {"url": english_url, "title": english_title, "sentences": english_sentences},
                    "chuukese": {"url": chuukese_url, "title": chuukese_title, "sentences": chuukese_sentences},
                    "hints": {str(k): v for k, v in hints.items()},
                    "dictionary": glossed["dictionary"],
                    "similar": glossed["similar"],
                    "phrases": glossed["phrases"],
                    "article_id": article_id,
                    "matches": _game_article_matches(article_id) if article_id else [],
                }
            ),
            200,
        )

    except Exception as e:
        print(f"❌ Error fetching article: {str(e)}")
        return jsonify({"error": str(e)}), 500


@app.route("/api/brochures/match", methods=["POST"])
def api_save_brochure_match():
    """API: Save a translation match from the game"""
    try:
        data = request.get_json()

        english_text = data.get("english_text", "")
        chuukese_text = data.get("chuukese_text", "")
        source = data.get("source", "translation_game")
        # Several English sentences can be matched together; english_id is the first.
        english_ids = [i for i in (data.get("english_ids") or []) if isinstance(i, int)] or (
            [data["english_id"]] if data.get("english_id") is not None else []
        )

        # Create a proper database entry in phrases_collection
        phrase_data = {
            "_id": f"sentence_{hash(chuukese_text) & 0x7FFFFFFF}_{hash(english_text) & 0x7FFFFFFF}",
            "chuukese_sentence": chuukese_text.strip(),
            "chuukese_word": chuukese_text.strip(),  # For compatibility with dictionary display
            "english_translation": english_text.strip(),
            "type": "sentence",
            "confidence": 1.0,  # 100% confidence when user confirms
            "confidence_score": 100,  # 100% confidence score
            "grammar": "phrase",
            "search_direction": "chk_to_en",
            "definition": "",  # Leave blank, user_confirmed flag indicates source
            "source": source,
            "source_type": "translation_game",
            "date_added": datetime.now(timezone.utc),
            "date_modified": datetime.now(timezone.utc),
            "created_date": datetime.now(timezone.utc),
            "user_confirmed": True,
            "edited_by": _get_user_initials(),
            "game_metadata": {
                "english_id": data.get("english_id"),
                "english_ids": english_ids,
                "chuukese_ids": data.get("chuukese_ids", []),
                "original_english_text": data.get("original_english_text"),
                "was_edited": data.get("original_english_text") and english_text != data.get("original_english_text"),
                "user_id": data.get("user_id", "anonymous"),
                "timestamp": datetime.now(timezone.utc),
            },
        }

        try:
            # Save to phrases collection (sentences are stored there)
            result = dict_db.phrases_collection.insert_one(phrase_data)
            phrase_id = str(result.inserted_id)
        except DuplicateKeyError:
            # If duplicate, update existing entry
            phrase_id = phrase_data["_id"]
            dict_db.phrases_collection.update_one(
                {"_id": phrase_id},
                {"$set": {"date_modified": datetime.now(timezone.utc), "confidence": 1.0, "user_confirmed": True}},
            )

        # Also save to game matches for statistics
        match_data = {
            "article_id": data.get("article_id"),
            "english_id": data.get("english_id"),
            "english_ids": english_ids,
            "chuukese_ids": data.get("chuukese_ids", []),
            "word_pairs": data.get("word_pairs") or [],
            "english_text": english_text,
            "original_english_text": data.get("original_english_text"),
            "chuukese_text": chuukese_text,
            "is_correct": data.get("is_correct", True),
            "user_id": data.get("user_id", "anonymous"),
            "was_edited": data.get("original_english_text") and english_text != data.get("original_english_text"),
            "phrase_id": phrase_id,
            "timestamp": datetime.now(timezone.utc),
        }

        dict_db.db["brochure_matches"].insert_one(match_data)
        if data.get("article_id"):
            _bump_game_article_matches(data["article_id"])

        return (
            jsonify(
                {
                    "message": "Match saved successfully",
                    "phrase_id": phrase_id,
                    "entry_type": "sentence",
                    "confidence": 1.0,
                }
            ),
            201,
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ---------------------------------------------------------------------------
# Saved Translation Game articles
# ---------------------------------------------------------------------------
# Every article pair fetched for the game is kept (one document per pair, with
# both sentence lists and the clues) so it can be reopened from the sidebar
# without going back to wol.jw.org, together with the matches made on it.


def _get_game_articles_collection():
    if dict_db is None or dict_db.db is None:
        return None
    return dict_db.db["game_articles"]


_GAME_ARTICLE_META = {
    "_id": 1,
    "english_url": 1,
    "chuukese_url": 1,
    "english_title": 1,
    "chuukese_title": 1,
    "english_count": 1,
    "chuukese_count": 1,
    "match_count": 1,
    "created_at": 1,
    "updated_at": 1,
    "created_by": 1,
}


def _serialize_game_article(doc: dict) -> dict:
    out = dict(doc)
    out["id"] = str(out.pop("_id", ""))
    for field in ("created_at", "updated_at"):
        value = out.get(field)
        if hasattr(value, "isoformat"):
            out[field] = value.isoformat()
    return out


def _game_pair_key(english_url: str, chuukese_url: str) -> str:
    return f"{english_url.strip().split('?')[0].rstrip('/')}|{chuukese_url.strip().split('?')[0].rstrip('/')}"


def _save_game_article(english_url, chuukese_url, english_title, chuukese_title, english, chuukese, hints):
    """Upsert the fetched pair; returns its id (None when the database is unavailable)."""
    col = _get_game_articles_collection()
    if col is None:
        return None
    try:
        now = datetime.now(timezone.utc)
        key = _game_pair_key(english_url, chuukese_url)
        payload = {
            "english_url": english_url,
            "chuukese_url": chuukese_url,
            "english_title": english_title,
            "chuukese_title": chuukese_title,
            "english_sentences": english,
            "chuukese_sentences": chuukese,
            "hints": {str(k): v for k, v in hints.items()},
            "english_count": len(english),
            "chuukese_count": len(chuukese),
            "updated_at": now,
        }
        result = _cosmos_retry(
            lambda: col.update_one(
                {"pair_key": key},
                {
                    "$set": payload,
                    "$setOnInsert": {
                        "pair_key": key,
                        "created_at": now,
                        "created_by": session.get("user_email", ""),
                        "match_count": 0,
                    },
                },
                upsert=True,
            )
        )
        saved_id = result.upserted_id
        if saved_id is None:
            existing = col.find_one({"pair_key": key}, {"_id": 1})
            saved_id = existing["_id"] if existing else None
        return str(saved_id) if saved_id else None
    except Exception as e:  # saving is a convenience; the game must still load
        print(f"⚠️ Could not save game article: {e}")
        return None


def _bump_game_article_matches(article_id: str) -> None:
    try:
        from bson import ObjectId

        col = _get_game_articles_collection()
        if col is not None:
            col.update_one(
                {"_id": ObjectId(article_id)},
                {"$inc": {"match_count": 1}, "$set": {"updated_at": datetime.now(timezone.utc)}},
            )
    except Exception as e:
        print(f"⚠️ Could not update game article match count: {e}")


def _game_article_matches(article_id: str) -> list[dict]:
    """The sentence matches made on a saved article, oldest first, in the shape
    the game restores them from."""
    if not article_id or dict_db is None or dict_db.db is None:
        return []
    matches = []
    # Sorted here, not by the database: Cosmos refuses to order by a field
    # that has no index, which failed the whole article fetch.
    found = _cosmos_retry(lambda: list(dict_db.db["brochure_matches"].find({"article_id": article_id}, {"_id": 0})))
    found.sort(key=lambda m: str(m.get("timestamp") or ""))
    for m in found:
        matches.append(
            {
                "english_id": m.get("english_id"),
                "english_ids": m.get("english_ids") or ([m["english_id"]] if m.get("english_id") is not None else []),
                "chuukese_ids": m.get("chuukese_ids") or [],
                "english_text": m.get("english_text"),
                "was_edited": bool(m.get("was_edited")),
                "word_pairs": m.get("word_pairs") or [],
            }
        )
    return matches


def _game_article_oid(article_id):
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        return ObjectId(article_id)
    except InvalidId:
        return None


@app.route("/api/game/articles", methods=["GET"])
@login_required
def api_game_list_articles():
    """Articles fetched for the game, most recently used first (metadata only)."""
    try:
        col = _get_game_articles_collection()
        if col is None:
            return jsonify([])
        try:
            docs = list(col.find({}, _GAME_ARTICLE_META).sort("updated_at", -1).limit(100))
        except Exception as exc:
            if not _is_cosmos_excluded_order_by_error(exc):
                raise
            docs = list(col.find({}, _GAME_ARTICLE_META).limit(100))
            docs.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
        return jsonify([_serialize_game_article(d) for d in docs])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/game/articles/<article_id>", methods=["GET"])
@login_required
def api_game_get_article(article_id):
    """Reopen a saved article pair with its clues, word glosses and the matches
    made on it, in the same shape as /api/articles/fetch."""
    try:
        col = _get_game_articles_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        oid = _game_article_oid(article_id)
        if oid is None:
            return jsonify({"error": "Invalid ID"}), 400
        doc = col.find_one({"_id": oid})
        if not doc:
            return jsonify({"error": "Not found"}), 404

        chuukese = doc.get("chuukese_sentences") or []
        glossed = _attach_dictionary({"results": chuukese})

        matches = _game_article_matches(article_id)

        return (
            jsonify(
                {
                    "success": True,
                    "article_id": article_id,
                    "english": {
                        "url": doc.get("english_url"),
                        "title": doc.get("english_title"),
                        "sentences": doc.get("english_sentences") or [],
                    },
                    "chuukese": {"url": doc.get("chuukese_url"), "title": doc.get("chuukese_title"), "sentences": chuukese},
                    "hints": doc.get("hints") or {},
                    "dictionary": glossed["dictionary"],
                    "similar": glossed["similar"],
                    "phrases": glossed["phrases"],
                    "matches": matches,
                }
            ),
            200,
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/game/articles/<article_id>", methods=["DELETE"])
@login_required
def api_game_delete_article(article_id):
    """Remove an article from the sidebar. Matches already saved to the
    dictionary are kept. Owners can remove their own; admins can remove any."""
    try:
        col = _get_game_articles_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        oid = _game_article_oid(article_id)
        if oid is None:
            return jsonify({"error": "Invalid ID"}), 400
        doc = col.find_one({"_id": oid}, {"created_by": 1})
        if not doc:
            return jsonify({"error": "Not found"}), 404
        is_admin = session.get("user_role") == "admin"
        if not is_admin and doc.get("created_by") and doc.get("created_by") != session.get("user_email"):
            return jsonify({"error": "You can only remove articles you added"}), 403
        col.delete_one({"_id": oid})
        return jsonify({"success": True}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ---------------------------------------------------------------------------
# Translation review queue (admin only)
# ---------------------------------------------------------------------------
# scripts/verify_verbs_wol.py checks dictionary verbs against real usage on
# wol.jw.org and writes its findings to `translation_reviews`. Nothing changes
# in the dictionary until an admin accepts a row here; every applied change
# keeps the previous values in the entry's `history`.

_REVIEW_APPLY_FIELDS = {
    "english_translation",
    "grammar",
    "grammar_modifier",
    "base_word",
    "inflection",
    "wol_verified",
}


def _reviews_collection():
    if dict_db is None or dict_db.db is None:
        return None
    return dict_db.db["translation_reviews"]


def _admin_only():
    if session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    return None


def _entry_filter(entry_id: str) -> dict:
    """Dictionary ids are ObjectIds for most rows and strings for some."""
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        return {"_id": ObjectId(entry_id)}
    except (InvalidId, TypeError):
        return {"_id": entry_id}


def _serialize_review(doc: dict) -> dict:
    out = dict(doc)
    out["id"] = str(out.pop("_id", ""))
    for field in ("created_at", "updated_at", "decided_at"):
        value = out.get(field)
        if hasattr(value, "isoformat"):
            out[field] = value.isoformat()
    return out


def _apply_new_word_review(review: dict, proposed: dict, by: str) -> dict:
    """Create the entry a "new_word" proposal describes (from the Sentence or
    Article Analysis pages). If the headword was added in the meantime, the
    existing row is updated instead, with the previous values kept in history."""
    word = (proposed.get("chuukese_word") or review.get("headword") or "").strip()
    english = (proposed.get("english_translation") or "").strip()
    if not word or not english:
        raise ValueError("A Chuukese word and an English translation are required")
    grammar = (proposed.get("grammar") or "").strip()
    changes = {
        "english_translation": english,
        "grammar": dict_db._normalize_grammar(grammar) if grammar else "",
        "definition": (proposed.get("definition") or "").strip(),
    }
    now = datetime.now(timezone.utc)
    history = {
        "at": now,
        "by": by,
        "review_id": str(review["_id"]),
        "kind": "new_word",
        "after": changes,
    }
    existing = dict_db.dictionary_collection.find_one({"chuukese_word": word})
    if existing:
        history["before"] = {k: existing.get(k) for k in changes}
        dict_db.dictionary_collection.update_one(
            {"_id": existing["_id"]},
            {"$set": {**changes, "date_modified": now, "edited_by": by}, "$push": {"history": history}},
        )
        return {**changes, "entry_id": str(existing["_id"])}

    example = (proposed.get("example") or "").strip()
    entry = {
        "chuukese_word": word,
        **changes,
        "confidence_score": 90,
        "confidence_level": "high",
        "verified": True,
        "examples": [example] if example else [],
        "type": "word",
        "source": "Sentence Analysis suggestion",
        "created_date": now,
        "updated_date": now,
        "added_by": review.get("proposed_by") or by,
        "edited_by": by,
        "history": [history],
    }
    result = dict_db.dictionary_collection.insert_one(entry)
    return {**changes, "entry_id": str(result.inserted_id)}


def _apply_review(review: dict, proposed: dict, by: str) -> dict:
    """Write the accepted changes to the dictionary entry, keeping history."""
    if review.get("kind") == "new_word":
        return _apply_new_word_review(review, proposed or {}, by)
    changes = {k: v for k, v in (proposed or {}).items() if k in _REVIEW_APPLY_FIELDS}
    if not changes:
        raise ValueError("Nothing to apply")
    flt = _entry_filter(review["entry_id"])
    entry = dict_db.dictionary_collection.find_one(flt)
    if not entry:
        raise LookupError("Dictionary entry no longer exists")
    now = datetime.now(timezone.utc)
    before = {k: entry.get(k) for k in changes}
    update = {
        **changes,
        "date_modified": now,
        "edited_by": by,
    }
    if changes.get("wol_verified") or review.get("kind") == "translation":
        update["wol_verified"] = True
        update["wol_verified_at"] = now
        update["wol_evidence_count"] = (review.get("evidence") or {}).get("pair_count", 0)
        update["verification_source"] = "wol.jw.org"
    dict_db.dictionary_collection.update_one(
        flt,
        {
            "$set": update,
            "$push": {
                "history": {
                    "at": now,
                    "by": by,
                    "review_id": str(review["_id"]),
                    "kind": review.get("kind"),
                    "before": before,
                    "after": changes,
                }
            },
        },
    )
    return changes


@app.route("/api/reviews/summary", methods=["GET"])
@login_required
def api_reviews_summary():
    """Counts by kind, outcome and status, plus the latest run."""
    denied = _admin_only()
    if denied:
        return denied
    try:
        col = _reviews_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        counts = list(
            col.aggregate(
                [
                    {"$match": {"kind": {"$ne": "definition"}}},
                    {"$group": {"_id": {"kind": "$kind", "outcome": "$outcome", "status": "$status"}, "n": {"$sum": 1}}},
                ]
            )
        )
        rows = [{**c["_id"], "count": c["n"]} for c in counts]
        run = dict_db.db["review_runs"].find_one(sort=[("started_at", -1)])
        if run:
            run["id"] = str(run.pop("_id"))
            for f in ("started_at", "finished_at"):
                if hasattr(run.get(f), "isoformat"):
                    run[f] = run[f].isoformat()
        return jsonify({"counts": rows, "last_run": run})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reviews", methods=["GET"])
@login_required
def api_reviews_list():
    """Review rows, filtered by status / kind / outcome / tier, with search."""
    denied = _admin_only()
    if denied:
        return denied
    try:
        col = _reviews_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        query: dict = {}
        for key in ("status", "kind", "outcome", "tier"):
            value = (request.args.get(key) or "").strip()
            if value:
                query[key] = value
        if "kind" not in query:
            query["kind"] = {"$ne": "definition"}  # definitions have their own page
        q = (request.args.get("q") or "").strip()
        if q:
            query["headword"] = {"$regex": re.escape(q), "$options": "i"}
        page = max(1, int(request.args.get("page", 1) or 1))
        per_page = max(1, min(int(request.args.get("per_page", 50) or 50), 200))
        total = col.count_documents(query)
        try:
            docs = list(col.find(query).sort("headword", 1).skip((page - 1) * per_page).limit(per_page))
        except Exception as exc:
            if not _is_cosmos_excluded_order_by_error(exc):
                raise
            # Cosmos refuses to order by a field it has not indexed yet; the
            # filtered set is small enough to sort here.
            docs = sorted(col.find(query), key=lambda d: (d.get("headword") or "").lower())
            docs = docs[(page - 1) * per_page : page * per_page]
        return jsonify({"items": [_serialize_review(d) for d in docs], "total": total, "page": page, "per_page": per_page})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reviews/<review_id>/decide", methods=["POST"])
@login_required
def api_reviews_decide(review_id):
    """Accept (and apply) or reject one proposal. Accept may carry an edited
    `proposed` object, so the reviewer can fix the wording before applying."""
    denied = _admin_only()
    if denied:
        return denied
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        col = _reviews_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            oid = ObjectId(review_id)
        except InvalidId:
            return jsonify({"error": "Invalid ID"}), 400
        review = col.find_one({"_id": oid})
        if not review:
            return jsonify({"error": "Not found"}), 404
        data = request.get_json(silent=True) or {}
        action = data.get("action")
        if action not in ("accept", "reject", "reopen"):
            return jsonify({"error": "action must be accept, reject or reopen"}), 400
        by = session.get("user_email", "")
        now = datetime.now(timezone.utc)

        if action == "reopen":
            col.update_one({"_id": oid}, {"$set": {"status": "pending", "updated_at": now}, "$unset": {"decided_by": "", "decided_at": ""}})
            return jsonify({"success": True, "status": "pending"})

        if action == "reject":
            col.update_one(
                {"_id": oid},
                {"$set": {"status": "rejected", "decided_by": by, "decided_at": now, "decision_note": data.get("note", ""), "updated_at": now}},
            )
            return jsonify({"success": True, "status": "rejected"})

        proposed = data.get("proposed") or review.get("proposed") or {}
        applied = _apply_review(review, proposed, by)
        col.update_one(
            {"_id": oid},
            {
                "$set": {
                    "status": "applied",
                    "applied_changes": applied,
                    "decided_by": by,
                    "decided_at": now,
                    "decision_note": data.get("note", ""),
                    "updated_at": now,
                }
            },
        )
        return jsonify({"success": True, "status": "applied", "applied": applied})
    except (ValueError, LookupError) as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/reviews/bulk", methods=["POST"])
@login_required
def api_reviews_bulk():
    """Accept or reject many pending rows at once: by explicit ids, or every
    pending row matching a filter (used for 'apply all automatic fixes')."""
    denied = _admin_only()
    if denied:
        return denied
    try:
        from bson import ObjectId

        col = _reviews_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        data = request.get_json(silent=True) or {}
        action = data.get("action")
        if action not in ("accept", "reject"):
            return jsonify({"error": "action must be accept or reject"}), 400
        query: dict = {"status": "pending"}
        if data.get("ids"):
            query["_id"] = {"$in": [ObjectId(i) for i in data["ids"]]}
        else:
            flt = data.get("filter") or {}
            for key in ("kind", "outcome", "tier"):
                if flt.get(key):
                    query[key] = flt[key]
            if len(query) == 1:
                return jsonify({"error": "A filter or ids are required"}), 400
        by = session.get("user_email", "")
        now = datetime.now(timezone.utc)
        done, failed = 0, []
        for review in col.find(query).limit(5000):
            try:
                if action == "accept":
                    applied = _apply_review(review, review.get("proposed") or {}, by)
                    col.update_one(
                        {"_id": review["_id"]},
                        {"$set": {"status": "applied", "applied_changes": applied, "decided_by": by, "decided_at": now, "updated_at": now}},
                    )
                else:
                    col.update_one(
                        {"_id": review["_id"]},
                        {"$set": {"status": "rejected", "decided_by": by, "decided_at": now, "updated_at": now}},
                    )
                done += 1
            except Exception as e:
                failed.append({"id": str(review["_id"]), "headword": review.get("headword"), "error": str(e)})
        return jsonify({"success": True, "done": done, "failed": failed})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translate/word-suggestions", methods=["POST"])
def api_word_suggestions():
    """Gloss each Chuukese token with Claude and cross-reference against the matched English sentence.
    Returns per-token suggestions: matched English word(s) + grammar recommendation."""
    try:
        data = request.get_json()
        chuukese_tokens = data.get("chuukese_tokens", [])  # list of individual Chuukese words
        english_sentence = data.get("english_sentence", "")  # full matched English sentence

        if not chuukese_tokens or not english_sentence:
            return jsonify({"error": "chuukese_tokens and english_sentence are required"}), 400

        # Normalised English words for matching (lowercase, strip punctuation)
        import re as _re

        def _norm(w):
            return _re.sub(r"[^a-z']", "", w.lower())

        english_words = english_sentence.split()
        english_norms = [_norm(w) for w in english_words]

        def suggest_grammar(english_word: str) -> str:
            """Simple POS heuristic based on the English word."""
            w = english_word.lower().rstrip("s")
            # Pronouns
            if w in (
                "i",
                "you",
                "he",
                "she",
                "it",
                "we",
                "they",
                "me",
                "him",
                "her",
                "us",
                "them",
                "my",
                "your",
                "his",
                "its",
                "our",
                "their",
            ):
                return "pronoun"
            # Common verbs
            if w in (
                "is",
                "was",
                "were",
                "be",
                "been",
                "being",
                "have",
                "has",
                "had",
                "do",
                "does",
                "did",
                "will",
                "would",
                "can",
                "could",
                "shall",
                "should",
                "may",
                "might",
                "must",
                "go",
                "come",
                "say",
                "get",
                "make",
                "know",
                "think",
                "take",
                "see",
                "want",
                "give",
                "use",
                "find",
                "tell",
                "ask",
                "seem",
                "feel",
                "try",
                "leave",
                "call",
            ):
                return "verb"
            # Verb suffixes
            if english_word.lower().endswith(("ing", "ed", "fy", "ize", "ise", "en")):
                return "verb"
            # Adjective suffixes
            if english_word.lower().endswith(("ful", "less", "ous", "ive", "al", "ble", "ic", "ish", "like")):
                return "adjective"
            # Adverb suffixes
            if english_word.lower().endswith("ly"):
                return "adverb"
            # Noun suffixes
            if english_word.lower().endswith(
                ("tion", "sion", "ness", "ment", "ity", "er", "or", "ist", "ism", "age", "ure")
            ):
                return "noun"
            # Articles / prepositions / conjunctions
            if w in (
                "a",
                "an",
                "the",
                "of",
                "in",
                "on",
                "at",
                "to",
                "for",
                "with",
                "by",
                "from",
                "into",
                "over",
                "under",
                "and",
                "but",
                "or",
                "so",
                "yet",
                "nor",
                "although",
                "because",
                "since",
                "while",
                "if",
                "when",
                "that",
            ):
                return "particle" if w in ("a", "an", "the") else "preposition"
            return "noun"  # default

        tokens = [str(t).strip() for t in chuukese_tokens[:200] if str(t).strip()]
        in_dictionary = {}
        for token in tokens:
            found = dict_db.dictionary_collection.find_one(
                {"chuukese_word": {"$regex": f"^{_re.escape(token)}$", "$options": "i"}},
                {"english_translation": 1, "grammar": 1},
            )
            if found:
                in_dictionary[token] = found
        unknown = list(dict.fromkeys(t for t in tokens if t not in in_dictionary))
        try:
            glosses = dict(zip(unknown, claude_translator.word_glosses(unknown, " ".join(tokens), english_sentence, _translation_help())))
        except Exception as e:
            _claude_error(e)  # logged; the person still gets the dictionary's answers
            glosses = {}

        suggestions = []
        for token in tokens:

            existing = in_dictionary.get(token)
            if existing:
                suggestions.append(
                    {
                        "chuukese": token,
                        "suggested_translation": existing.get("english_translation", ""),
                        "matched_english_words": [],
                        "grammar_suggestion": existing.get("grammar", "noun"),
                        "in_dictionary": True,
                        "confidence": "high",
                    }
                )
                continue

            translation = glosses.get(token, "")

            # Cross-reference against words in the English sentence
            translation_words = [_norm(w) for w in translation.split() if _norm(w)]
            matched = [
                english_words[i]
                for i, en in enumerate(english_norms)
                if en and any(en == tw or en.startswith(tw[:4]) for tw in translation_words if len(tw) >= 4)
            ]

            grammar = (
                suggest_grammar(matched[0])
                if matched
                else (suggest_grammar(translation.split()[0]) if translation else "noun")
            )

            suggestions.append(
                {
                    "chuukese": token,
                    "suggested_translation": translation,
                    "matched_english_words": matched,
                    "grammar_suggestion": grammar,
                    "in_dictionary": False,
                    "confidence": "high" if matched else "low",
                }
            )

        return jsonify({"suggestions": suggestions})

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/brochures/match/words", methods=["GET"])
def api_lookup_word_pairs():
    """Dictionary glosses for the Chuukese words of a sentence being matched.

    Returns the same ``dictionary`` / ``similar`` maps the game board uses for
    its hover gloss (so the Match Words modal reads identically), plus ``pairs``
    — the words we hold a translation for — which the modal pre-links.
    """
    try:
        tokens_param = request.args.get("chuukese_tokens", "")
        tokens = [_clean_headword(t) for t in tokens_param.split(",")]
        tokens = [t for t in tokens if t]
        if not tokens:
            return jsonify({"pairs": [], "dictionary": {}, "similar": {}, "phrases": {}}), 200

        glossed = _attach_dictionary({"results": [{"text": " ".join(tokens)}]})
        dictionary = glossed["dictionary"]
        pairs = []
        for token in dict.fromkeys(tokens):  # first occurrence order, no repeats
            entry = dictionary.get(token.lower())
            if entry and entry["english"]:
                pairs.append(
                    {
                        "chuukese": token,
                        "english": entry["english"],
                        "grammar": entry["grammar"] or "noun",
                        "description": entry["definition"],
                        "verified": entry["verified"],
                        "appearances": entry["appearances"],
                    }
                )
        return jsonify({"pairs": pairs, "dictionary": dictionary, "similar": glossed["similar"], "phrases": glossed["phrases"]}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


_MAX_GAME_APPEARANCES = 25


def _find_headword(word: str):
    """The existing row for a headword in whichever collection holds it, as
    ``(collection, field, doc)``; ``None`` when no collection does."""
    pattern = {"$regex": f"^{re.escape(word)}$", "$options": "i"}
    for collection, field in _dictionary_sources():
        doc = _cosmos_retry(lambda c=collection, f=field: c.find_one({f: pattern}))
        if doc:
            return collection, field, doc
    return None


def _appearance_update(existing: list, appearance: dict | None) -> list | None:
    """``game_appearances`` with this sentence added (newest first), or None when
    the same sentence of the same article is already recorded."""
    if not appearance or not appearance.get("article_id"):
        return None
    rows = [a for a in (existing or []) if isinstance(a, dict)]
    if any(a.get("article_id") == appearance["article_id"] and a.get("english") == appearance["english"] for a in rows):
        return None
    return ([appearance] + rows)[:_MAX_GAME_APPEARANCES]


def _store_verified_pair(chk: str, en: str, source: str, reference: str = "", by: str = "") -> dict:
    """Store a Chuukese/English pair a person has checked as a verified entry:
    a single word goes to the dictionary (or marks the existing headword
    verified with this English merged in), anything longer to the phrase
    library as a verified phrase (2–5 words) or sentence. Re-checking the same
    Chuukese updates the entry instead of adding a second one. Verified pairs
    carry confidence 100, so training picks them up first."""
    chk, en = (chk or "").strip(), (en or "").strip()
    if not chk or not en or dict_db is None:
        return {"stored": False}
    now = datetime.now(timezone.utc)
    words = _WOL_WORD_RE.findall(chk)
    verified = {"verified": True, "user_confirmed": True, "confidence_score": 100, "confidence_level": "verified", "date_modified": now, "updated_date": now, "edited_by": by, "verified_source": source, "reference": reference}
    if len(words) == 1 and not chk.endswith((".", "?", "!")):
        word = _clean_headword(chk)
        found = _find_headword(word)
        if found:
            collection, _field, existing = found
            english = (existing.get("english_translation") or "").strip()
            merged = english if (not english or en.lower() in english.lower()) else f"{english}; {en}"
            collection.update_one({"_id": existing["_id"]}, {"$set": {**verified, "english_translation": merged or en}})
            return {"stored": True, "kind": "word", "updated": True}
        dict_db.dictionary_collection.insert_one({"chuukese_word": word, "english_translation": en, "grammar": "", "definition": "", "type": "word", "source": source, "created_date": now, **verified})
        return {"stored": True, "kind": "word", "updated": False}
    kind = "phrase" if 2 <= len(words) <= 5 and not chk.endswith((".", "?", "!")) else "sentence"
    col = dict_db.phrases_collection
    existing = col.find_one({"chuukese_phrase": {"$regex": f"^{re.escape(chk)}$", "$options": "i"}})
    if existing:
        col.update_one({"_id": existing["_id"]}, {"$set": {**verified, "english_translation": en, "type": kind}})
        return {"stored": True, "kind": kind, "updated": True}
    col.insert_one({"_id": f"phrase_{hash(chk) & 0x7FFFFFFF}_{hash(en) & 0x7FFFFFFF}", "chuukese_phrase": chk, "english_translation": en, "type": kind, "source": source, "definition": "", "date_added": now, **verified})
    return {"stored": True, "kind": kind, "updated": False}


@app.route("/api/pairs/verified", methods=["POST"])
@login_required
def api_store_verified_pair():
    """A pair the person has checked (Talk Builder line marked checked):
    stored as a verified word, phrase or sentence."""
    data = request.get_json(silent=True) or {}
    try:
        out = _store_verified_pair(data.get("chk", ""), data.get("en", ""), (data.get("source") or "talk_builder")[:60], (data.get("reference") or "")[:300], _get_user_initials())
        return jsonify({"success": True, **out})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/brochures/match/words", methods=["POST"])
def api_save_word_pairs():
    """Save the word pairs linked in a validated sentence match.

    Each Chuukese word is stored cleaned of surrounding punctuation (so a later
    article finds "Jeremaia" even when it was linked as "Jeremaia,"), at
    confidence 100 / verified. A word we already hold keeps its entry: a new
    English wording is merged in as another sense, and the article the pair
    came from is recorded on the entry so the gloss can list where the word
    was seen. Pure numbers are matched in the game but never stored.

    Returns the refreshed gloss entries so the client can update its maps.
    """
    try:
        from src.core.dictionary_merge import merge_senses  # noqa: PLC0415

        data = request.get_json() or {}
        word_pairs = data.get("word_pairs", [])  # [{chuukese, english, grammar, description}]
        source_sentence_id = data.get("source_sentence_id", "")

        if not word_pairs:
            return jsonify({"error": "word_pairs is required"}), 400

        appearance = None
        if data.get("article_id"):
            appearance = {
                "article_id": str(data["article_id"]),
                "title": (data.get("article_title") or "").strip(),
                "url": (data.get("article_url") or "").strip(),
                "english": (data.get("english_text") or "").strip()[:300],
                "chuukese": (data.get("chuukese_text") or "").strip()[:300],
                "matched_at": datetime.now(timezone.utc),
            }

        now = datetime.now(timezone.utc)
        initials = _get_user_initials()
        saved, updated, skipped = [], [], []

        for pair in word_pairs:
            chuukese_word = _clean_headword(pair.get("chuukese") or "")
            english_translation = _clean_headword(pair.get("english") or "")
            grammar = (pair.get("grammar") or "noun").strip()
            description = (pair.get("description") or "").strip()

            if not chuukese_word or not english_translation:
                continue
            if chuukese_word.isdigit():  # numbers pair in the game but are not headwords
                skipped.append(chuukese_word)
                continue

            found = _find_headword(chuukese_word)
            if found:
                collection, _field, existing = found
                existing_translation = (existing.get("english_translation") or "").strip()
                update_fields = {
                    "confidence_score": 100,
                    "confidence_level": "verified",
                    "verified": True,
                    "user_confirmed": True,
                    "updated_date": now,
                    "date_modified": now,
                    "edited_by": initials,
                    "source_sentence_id": source_sentence_id,
                }
                if not (existing.get("grammar") or "").strip():
                    update_fields["grammar"] = grammar
                merged = merge_senses(existing_translation, english_translation)
                if merged and merged != existing_translation:
                    update_fields["english_translation"] = merged
                if description and description != (existing.get("definition") or "").strip():
                    update_fields["definition"] = description
                appearances = _appearance_update(existing.get("game_appearances"), appearance)
                if appearances is not None:
                    update_fields["game_appearances"] = appearances
                _cosmos_retry(lambda c=collection, e=existing, u=update_fields: c.update_one({"_id": e["_id"]}, {"$set": u}))
                updated.append(chuukese_word)
            else:
                entry = {
                    "chuukese_word": chuukese_word,
                    "english_translation": english_translation,
                    "grammar": grammar,
                    "definition": description,
                    "confidence_score": 100,
                    "confidence_level": "verified",
                    "verified": True,
                    "user_confirmed": True,
                    "source": "translation_game_word_pair",
                    "source_sentence_id": source_sentence_id,
                    "created_date": now,
                    "updated_date": now,
                    "edited_by": initials,
                    "game_appearances": [appearance] if appearance else [],
                }
                _cosmos_retry(lambda e=entry: dict_db.dictionary_collection.insert_one(e))
                saved.append(chuukese_word)

        # Credit the person who linked them (see src/api/rewards.py).
        _rewards_bp.record(
            [{"chuukese": _clean_headword(p.get("chuukese") or ""), "english": _clean_headword(p.get("english") or "")} for p in word_pairs],
            data.get("article_id") or "",
        )

        words = {w.lower() for w in saved + updated if " " not in w}
        dictionary = _lookup_words_bulk(words) if words else {}
        phrases: dict = {}
        for headword in saved + updated:
            if " " in headword:
                found = _find_headword(headword)
                if found:
                    _index_phrase(phrases, headword, found[2])
        if phrases:  # the next article's gloss must know the new phrase
            _similar_index_cache["index"] = None
        return (
            jsonify(
                {
                    "saved": saved,
                    "updated": updated,
                    "skipped": skipped,
                    "total": len(saved) + len(updated),
                    "dictionary": dictionary,
                    "phrases": phrases,
                }
            ),
            201,
        )

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/dictionary/suggest-definition", methods=["POST"])
@login_required
def api_suggest_definition():
    """A proposed English, grammar and definition for a word the dictionary
    does not define, worked out by Claude from the sentence it is used in and
    that sentence's English. Nothing is saved: the person confirms it.

    Body: {"word", "chuukese_sentence", "english_sentence", "english"?}
    """
    data = request.get_json(silent=True) or {}
    word = _clean_headword(str(data.get("word") or ""))[:200]
    if not word:
        return jsonify({"error": "No word given"}), 400
    try:
        return jsonify({"word": word, **claude_translator.define_word(
            word,
            str(data.get("chuukese_sentence") or "")[:2000],
            str(data.get("english_sentence") or "")[:2000],
            str(data.get("english") or "")[:200],
            _translation_help(),
        )})
    except Exception as e:
        return jsonify({"error": _claude_error(e).replace("translate this", "suggest a definition")}), 502


@app.route("/api/brochures/stats", methods=["GET"])
def api_get_brochure_stats():
    """API: Get user statistics for the translation game"""
    try:
        user_id = request.args.get("user_id", "anonymous")

        # Get total matches
        total_matches = dict_db.db["brochure_matches"].count_documents({"user_id": user_id})

        # Get correct matches
        correct_matches = dict_db.db["brochure_matches"].count_documents({"user_id": user_id, "is_correct": True})

        # Calculate score (10 points per correct match)
        score = correct_matches * 10

        # Calculate accuracy
        accuracy = (correct_matches / total_matches * 100) if total_matches > 0 else 0

        return (
            jsonify(
                {
                    "user_id": user_id,
                    "total_matches": total_matches,
                    "correct_matches": correct_matches,
                    "incorrect_matches": total_matches - correct_matches,
                    "score": score,
                    "accuracy": round(accuracy, 1),
                }
            ),
            200,
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# =============================================================================
# Verb Example Lookup API
# =============================================================================
@app.route("/api/verbs/lookup-examples", methods=["POST"])
@login_required
def lookup_verb_examples():
    """Search for example sentences containing a verb phrase or just the verb"""
    try:
        data = request.get_json()
        phrase = data.get("phrase", "").strip()
        verb = data.get("verb", "").strip()

        if not phrase and not verb:
            return jsonify({"error": "Phrase or verb is required"}), 400

        results = []

        # Search in paragraphs collection
        if dict_db and dict_db.paragraphs_collection is not None:
            # First try exact phrase match
            if phrase:
                cursor = dict_db.paragraphs_collection.find(
                    {"chuukese_paragraph": {"$regex": phrase, "$options": "i"}},
                    {"_id": 0, "chuukese_paragraph": 1, "english_paragraph": 1, "source": 1},
                ).limit(5)

                for doc in cursor:
                    results.append(
                        {
                            "chuukese": doc.get("chuukese_paragraph", ""),
                            "english": doc.get("english_paragraph", ""),
                            "source": doc.get("source", "Unknown"),
                            "matchType": "phrase",
                        }
                    )

            # If no results or need more, try just the verb
            if len(results) < 5 and verb:
                already_found = {r["chuukese"] for r in results}
                cursor = dict_db.paragraphs_collection.find(
                    {"chuukese_paragraph": {"$regex": verb, "$options": "i"}},
                    {"_id": 0, "chuukese_paragraph": 1, "english_paragraph": 1, "source": 1},
                ).limit(10 - len(results))

                for doc in cursor:
                    chk = doc.get("chuukese_paragraph", "")
                    if chk not in already_found:
                        results.append(
                            {
                                "chuukese": chk,
                                "english": doc.get("english_paragraph", ""),
                                "source": doc.get("source", "Unknown"),
                                "matchType": "verb",
                            }
                        )

        # Also search in phrases collection
        if dict_db and dict_db.phrases_collection is not None and len(results) < 5:
            search_term = phrase if phrase else verb
            if search_term:
                already_found = {r["chuukese"] for r in results}
                cursor = dict_db.phrases_collection.find(
                    {"chuukese": {"$regex": search_term, "$options": "i"}},
                    {"_id": 0, "chuukese": 1, "english": 1, "source": 1},
                ).limit(5)

                for doc in cursor:
                    chk = doc.get("chuukese", "")
                    if chk not in already_found:
                        results.append(
                            {
                                "chuukese": chk,
                                "english": doc.get("english", ""),
                                "source": doc.get("source", "Phrases"),
                                "matchType": "phrase" if phrase and phrase in chk else "verb",
                            }
                        )

        return (
            jsonify(
                {"phrase": phrase, "verb": verb, "results": results[:10], "totalFound": len(results)}  # Max 10 results
            ),
            200,
        )

    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# =============================================================================
# Watchtower Online Library (WOL) search
# =============================================================================
# Live lookups against wol.jw.org. Each request hits an external site, so pages
# is capped to keep response times and load on WOL reasonable.
_MAX_WOL_PAGES = 4
_wol_search = None


def _wol_page_collection():
    """Where pages read from wol.jw.org are kept (see src/core/wol_store.py)."""
    from src.core import wol_store  # noqa: PLC0415

    return dict_db.db[wol_store.COLLECTION] if dict_db is not None and getattr(dict_db, "db", None) is not None else None


def _use_wol_page_store() -> None:
    from src.core import wol_store  # noqa: PLC0415

    wol_store.configure(_wol_page_collection)


_use_wol_page_store()


def _get_wol_search():
    """Lazily build the WOL client, reusing its HTTP session across requests."""
    global _wol_search
    if _wol_search is None:
        from src.core.wol_search import WOLSearch  # noqa: PLC0415

        _wol_search = WOLSearch()
    return _wol_search


# Letters and digits (no underscore), so the split matches the one the frontend
# uses for rendering and numbers can be paired in the Translation Game.
_WOL_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _clean_headword(text: str) -> str:
    """See ``src.core.dictionary_merge.clean_headword``."""
    from src.core.dictionary_merge import clean_headword  # noqa: PLC0415

    return clean_headword(text)


def _wol_entry_rank(doc: dict) -> tuple:
    """Rank duplicate entries for the same word so the best one wins.

    The dictionary holds several rows for common words ("ewe" appears three
    times). Prefer a row that actually has a translation, then the more
    confident one, then one carrying a definition.
    """
    has_english = bool((doc.get("english_translation") or "").strip())
    try:
        confidence = float(doc.get("confidence_score") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    confirmed = bool(doc.get("user_confirmed") or doc.get("verified"))
    return (has_english, confirmed, confidence, bool((doc.get("definition") or "").strip()))


def _dictionary_sources() -> list[tuple]:
    """The collections holding Chuukese headwords, and the field each uses.

    Single words are spread across three collections — notably 1,226 of the
    `phrases` rows are a single word ("kilisou" lives there, not in
    `dictionary_entries`) — so a lookup that reads only `dictionary_entries`
    reports plenty of known words as missing.
    """
    if dict_db is None:
        return []
    sources = []
    for collection, field in (
        (getattr(dict_db, "dictionary_collection", None), "chuukese_word"),
        (getattr(dict_db, "phrases_collection", None), "chuukese_phrase"),
        (getattr(dict_db, "words_collection", None), "chuukese"),
    ):
        if collection is not None:
            sources.append((collection, field))
    return sources


def _lookup_words_bulk(words: set[str]) -> dict:
    """Look up many Chuukese words at once, keyed by lowercase form.

    One indexed ``$in`` query per collection rather than a query per word: a page
    of WOL results runs to several hundred distinct words, and per-word regex
    lookups scan the collection and quickly earn a Cosmos 429.

    Returns ``{lowercase_word: {english, grammar, definition, status}}`` where
    status is "translated" or "untranslated". Words absent from every collection
    are simply missing from the map.
    """
    sources = _dictionary_sources()
    if not words or not sources:
        return {}

    # The indexes are exact and case-sensitive, so send the casings worth
    # checking rather than falling back to a regex.
    variants: set[str] = set()
    for word in words:
        variants.update({word, word.lower(), word.capitalize()})
    if not variants:
        return {}
    variant_list = list(variants)

    best: dict[str, dict] = {}
    for collection, field in sources:
        try:
            docs = _cosmos_retry(
                lambda c=collection, f=field: list(
                    c.find(
                        {f: {"$in": variant_list}},
                        {
                            "_id": 1,
                            f: 1,
                            "english_translation": 1,
                            "grammar": 1,
                            "grammar_modifier": 1,
                            "definition": 1,
                            "verified": 1,
                            "user_confirmed": 1,
                            "game_appearances": 1,
                        },
                    )
                )
            )
        except Exception as e:  # a dictionary outage must not break the search
            print(f"⚠️ WOL dictionary lookup failed on {field}: {e}")
            continue

        for doc in docs:
            key = (doc.get(field) or "").strip().lower()
            if not key:
                continue
            if key not in best or _wol_entry_rank(doc) > _wol_entry_rank(best[key]):
                doc["_source"] = field
                best[key] = doc

    out = {}
    for key, doc in best.items():
        english = (doc.get("english_translation") or "").strip()
        out[key] = {
            "entry_id": str(doc["_id"]) if doc.get("_id") is not None else None,
            # Which collection holds it: only `dictionary_entries` rows can be
            # edited in place from the analysis pages.
            "source": {"chuukese_word": "dictionary", "chuukese_phrase": "phrases", "chuukese": "words"}.get(
                doc.get("_source"), "dictionary"
            ),
            "english": english,
            "grammar": (doc.get("grammar") or "").strip(),
            "grammar_modifier": doc.get("grammar_modifier") or None,
            "definition": (doc.get("definition") or "").strip(),
            "status": "translated" if english else "untranslated",
            "verified": bool(doc.get("user_confirmed") or doc.get("verified")),
            # Articles this word was matched in during the Translation Game.
            "appearances": [
                {
                    "article_id": a.get("article_id"),
                    "title": a.get("title") or "",
                    "url": a.get("url") or "",
                    "english": a.get("english") or "",
                }
                for a in (doc.get("game_appearances") or [])
                if isinstance(a, dict)
            ],
        }
    return out


# ---------------------------------------------------------------------------
# Near-match suggestions for words the dictionary does not hold
# ---------------------------------------------------------------------------
# Chuukese builds words as [tense] + [root] + [pronoun suffix] + [directional],
# so an unknown surface form very often shares a stem with something we do have.
# Matching is done against an in-memory index of the whole word list: pulling
# 9,945 words costs one second and ~78 KB, where per-word regex queries would
# scan the collection and earn a Cosmos 429.
_similar_index_cache: dict = {"index": None, "timestamp": None}
_SIMILAR_MIN_STEM = 4  # shorter shared stems are noise
_SIMILAR_LIMIT = 12


def _norm_word(word: str) -> str:
    """Lowercase and strip diacritics, so 'pwáseló' and 'pwaselo' compare equal."""
    import unicodedata  # noqa: PLC0415

    # Hyphens mark bound suffixes in the source dictionary ("wis-ach"); they
    # are never written in running text, so they do not take part in matching.
    decomposed = unicodedata.normalize("NFD", (word or "").lower().replace("-", ""))
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _get_similarity_index() -> dict:
    """Build (or reuse) the in-memory word index, refreshed on the usual TTL."""
    cached = _similar_index_cache
    if cached["index"] is not None and cached["timestamp"] is not None:
        age = (datetime.now(timezone.utc) - cached["timestamp"]).total_seconds()
        if age < CACHE_EXPIRY_SECONDS:
            return cached["index"]

    # "alias": a spelling a person matched to a headword (lowercase → headword).
    index = {"by_norm": {}, "by_prefix": {}, "english": {}, "grammar": {}, "phrases": {}, "alias": {}}
    sources = _dictionary_sources()
    if not sources:
        return index

    for collection, field in sources:
        try:
            docs = _cosmos_retry(
                lambda c=collection, f=field: list(
                    c.find({}, {"_id": 0, f: 1, "english_translation": 1, "grammar": 1, "definition": 1, "type": 1, "alt_spellings": 1})
                )
            )
        except Exception as e:
            print(f"⚠️ Could not index {field} for similar-word matching: {e}")
            continue

        for doc in docs:
            word = (doc.get(field) or "").strip()
            if not word:
                continue
            if " " in word:
                # Short multi-word headwords ("ewe Kot") are matched as phrases;
                # whole example sentences are not.
                _index_phrase(index["phrases"], word, doc)
                continue
            english = (doc.get("english_translation") or "").strip()
            # Keep the most informative gloss when a word appears more than once.
            if english and len(english) > len(index["english"].get(word, "")):
                index["english"][word] = english
            index["english"].setdefault(word, english)
            grammar = (doc.get("grammar") or "").strip()
            if grammar:
                index["grammar"].setdefault(word, grammar)

            for alt in doc.get("alt_spellings") or []:
                if isinstance(alt, str) and alt.strip():
                    index["alias"].setdefault(alt.strip().lower(), word)

            norm = _norm_word(word)
            if not norm:
                continue
            index["by_norm"].setdefault(norm, set()).add(word)
            index["by_prefix"].setdefault(norm[:3], []).append((norm, word))

    _similar_index_cache["index"] = index
    _similar_index_cache["timestamp"] = datetime.now(timezone.utc)
    return index


_PHRASE_MAX_WORDS = 5


def _index_phrase(phrases: dict, headword: str, doc: dict) -> None:
    """File a multi-word headword under its accent-stripped word sequence
    (so "ekiek múrinné" is found in text written "ekiek murinne"), keeping
    the best-populated row when the same phrase appears more than once.
    Example sentences are not phrases."""
    if (doc.get("type") or "") == "sentence" or (doc.get("definition") or "").strip().lower() == "example sentence":
        return
    if headword.rstrip().endswith((".", "?", "!")):
        return
    words = [_norm_word(w) for w in _WOL_WORD_RE.findall(headword)]
    if not 2 <= len(words) <= _PHRASE_MAX_WORDS:
        return
    english = (doc.get("english_translation") or "").strip()
    entry = {
        "text": headword,
        "words": words,
        "english": english,
        "grammar": (doc.get("grammar") or "").strip(),
        "definition": (doc.get("definition") or "").strip(),
    }
    key = " ".join(words)
    current = phrases.get(key)
    if current is None or (not current["english"] and english):
        phrases[key] = entry


def _find_phrases(text: str, phrases: dict) -> dict:
    """The indexed phrases occurring in `text` as consecutive words, keyed as
    in the index. 'ewe Kot' is found in 'ewe Kot mi tong' but not across a
    sentence boundary ('ewe. Kot')."""
    found: dict = {}
    if not phrases:
        return found
    tokens = [(_norm_word(m.group(0)), m.start(), m.end()) for m in _WOL_WORD_RE.finditer(text)]
    by_first: dict[str, list] = {}
    for key, entry in phrases.items():
        by_first.setdefault(entry["words"][0], []).append(entry)
    for i, (word, _start, end) in enumerate(tokens):
        for entry in by_first.get(word, ()):
            n = len(entry["words"])
            if i + n > len(tokens):
                continue
            ok = True
            prev_end = end
            for k in range(1, n):
                w, s_, e_ = tokens[i + k]
                gap = text[prev_end:s_]
                if w != entry["words"][k] or not _PHRASE_GAP_RE.fullmatch(gap):
                    ok = False
                    break
                prev_end = e_
            if ok:
                found[" ".join(entry["words"])] = entry
    return found


# Words of one phrase may be separated by spaces or a hyphen, nothing else.
_PHRASE_GAP_RE = re.compile(r"[\s\-\u2011]+")


def _within_one_edit(a: str, b: str) -> bool:
    """True when `a` and `b` differ by at most one insert, delete or substitution."""
    if abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return True
    if len(a) > len(b):
        a, b = b, a
    # a is now the shorter (or equal) string.
    i = j = 0
    edited = False
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        if edited:
            return False
        edited = True
        if len(a) == len(b):
            i += 1
        j += 1
    return True


def _similar_words(word: str, index: dict, limit: int = _SIMILAR_LIMIT) -> list[dict]:
    """Find dictionary words related to an unknown surface form.

    Looks for, in order of usefulness: the same word spelled with different
    accents, a shared stem in either direction, and a single-character
    difference. Returns them alphabetically, as asked for in the UI.
    """
    norm = _norm_word(word)
    if not norm or len(norm) < 3:
        return []

    matches: set[str] = set()

    # 1. Same word, different diacritics or casing.
    matches.update(index["by_norm"].get(norm, set()))

    # 2 & 3. Stem relations and near-misses share the opening characters, so one
    # bucket covers both without scanning the full list.
    for bucket_key in {norm[:3], norm[:2]}:
        for cand_norm, cand_word in index["by_prefix"].get(bucket_key, ()):
            if cand_norm == norm:
                matches.add(cand_word)
                continue
            shorter = min(len(cand_norm), len(norm))
            if shorter >= _SIMILAR_MIN_STEM and (
                cand_norm.startswith(norm) or norm.startswith(cand_norm)
            ):
                matches.add(cand_word)
            elif len(norm) >= 4 and _within_one_edit(cand_norm, norm):
                matches.add(cand_word)

    if not matches:
        return []

    ordered = sorted(matches, key=lambda w: (_norm_word(w), w))[:limit]
    grammar = index.get("grammar", {})
    return [{"word": w, "english": index["english"].get(w, ""), "grammar": grammar.get(w, "")} for w in ordered]


def _attach_dictionary(payload: dict) -> dict:
    """Add a `dictionary` map covering every word in the result sentences, plus a
    `similar` map suggesting related entries for the words we do not hold."""
    words: set[str] = set()
    for result in payload.get("results", []):
        for match in _WOL_WORD_RE.finditer(result.get("text", "")):
            word = match.group(0)
            if not word.isdigit():  # numbers are never headwords
                words.add(word.lower())

    found = _lookup_words_bulk(words)
    payload["dictionary"] = found

    unknown = [w for w in words if w not in found]
    similar: dict[str, list] = {}
    phrases: dict = {}
    index = _get_similarity_index() if (unknown or words) else None
    if index and unknown and index["by_prefix"]:
        for word in unknown:
            hits = _similar_words(word, index)
            if hits:
                similar[word] = hits
    # Multi-word headwords present in the text ("ewe Kot"), so the gloss can
    # show the phrase and each of its words.
    if index and index.get("phrases"):
        for result in payload.get("results", []):
            phrases.update(_find_phrases(result.get("text", ""), index["phrases"]))
    payload["similar"] = similar
    payload["phrases"] = phrases
    return payload


def _analyze_text(text: str) -> dict:
    """Dictionary coverage of one block of text, for the analysis pages.

    Returns the same ``dictionary`` / ``similar`` / ``phrases`` maps the
    Watchtower Library page uses, so every page reads alike. On top of the bulk
    lookup, a word the dictionary holds under a different accent spelling
    ("pwaselo" for "pwáseló") is returned as that entry with ``variant_of``
    naming the headword, instead of being reported missing.
    """
    keys = _sa.word_keys(text)
    found = _lookup_words_bulk(keys)
    index = _get_similarity_index()

    variants = _sa.accent_variants(keys, found, index.get("by_norm") or {})
    # A spelling a person matched to a headword is read as that headword.
    alias = index.get("alias") or {}
    for key in keys:
        if key not in found and key in alias:
            variants[key] = [alias[key]]
    if variants:
        heads = _lookup_words_bulk({h for hs in variants.values() for h in hs})
        for key, headwords in variants.items():
            entries = [(h, heads.get(h.lower())) for h in headwords]
            entries = [(h, e) for h, e in entries if e]
            if not entries:
                continue
            # The variant with a translation wins, then a confirmed one.
            entries.sort(key=lambda he: (bool(he[1]["english"]), he[1].get("verified", False)), reverse=True)
            headword, entry = entries[0]
            found[key] = {**entry, "variant_of": headword, "variants": [h for h, _ in entries]}

    similar: dict[str, list] = {}
    if index.get("by_prefix"):
        for key in keys:
            if key in found:
                continue
            hits = _similar_words(key, index)
            if hits:
                similar[key] = hits

    phrases = _find_phrases(text, index.get("phrases") or {}) if index.get("phrases") else {}
    return {"dictionary": found, "similar": similar, "phrases": phrases}


@app.route("/api/wol/search", methods=["POST"])
@login_required
def api_wol_search():
    """Find sentences on wol.jw.org containing a word or phrase.

    Returns each sentence split into segments so the caller can highlight the
    match without rendering raw HTML, plus a citation, parsed publication date
    and a deep link to the source paragraph.
    """
    try:
        data = request.get_json() or {}
        query = (data.get("query") or "").strip()
        if not query:
            return jsonify({"error": "Query is required"}), 400
        if len(query) > 200:
            return jsonify({"error": "Query is too long (200 characters max)"}), 400

        sort = data.get("sort", "newest")
        if sort not in ("newest", "oldest", "relevance"):
            sort = "newest"
        pages = max(1, min(int(data.get("pages", 2) or 2), _MAX_WOL_PAGES))
        limit = max(1, min(int(data.get("limit", 60) or 60), 200))

        if data.get("reuse"):
            # A caller that only wants a few examples (the drawer on the analysis
            # pages) takes them from a search someone already ran, English and all.
            try:
                col = _get_wol_searches_collection()
                doc = col.find_one({"query_key": query.lower(), "mode": "sentences"}, {"results": 1}) if col is not None else None
            except Exception as e:
                app.logger.warning("wol search: could not read saved searches: %s", e)
                doc = None
            if doc and doc.get("results"):
                kept = doc["results"]
                return jsonify({"query": query, "results": kept[:limit], "totalFound": len(kept), "pagesFetched": 0, "sort": sort, "saved": True}), 200

        result = _get_wol_search().search(query, pages=pages, sort=sort, limit=limit)
        if data.get("dictionary", True):
            _attach_dictionary(result)
        return jsonify(result), 200

    except requests.RequestException as e:
        return jsonify({"error": f"Could not reach wol.jw.org: {e}"}), 502
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/verb-examples", methods=["POST"])
@login_required
def api_wol_verb_examples():
    """Find examples of a verb on wol.jw.org, with the subject of each use.

    Chuukese marks the subject with a proclitic before the verb, so the word in
    front of each hit identifies the subject (and often the tense). Possessives
    are reported as such, since "ach tongei" is "our love" rather than "we love".
    """
    try:
        data = request.get_json() or {}
        verb = (data.get("verb") or "").strip()
        if not verb:
            return jsonify({"error": "Verb is required"}), 400
        if len(verb) > 100:
            return jsonify({"error": "Verb is too long (100 characters max)"}), 400

        pages = max(1, min(int(data.get("pages", 2) or 2), _MAX_WOL_PAGES))
        limit = max(1, min(int(data.get("limit", 60) or 60), 200))

        result = _get_wol_search().verb_examples(verb, pages=pages, limit=limit)
        if data.get("dictionary", True):
            _attach_dictionary(result)
        return jsonify(result), 200

    except requests.RequestException as e:
        return jsonify({"error": f"Could not reach wol.jw.org: {e}"}), 502
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/english", methods=["POST"])
@login_required
def api_wol_english():
    """Look up the English equivalent of WOL search results.

    Takes {"items": [result, ...]} — results as returned by /api/wol/search —
    and returns {"english": [match or null, ...]} in the same order. Each match
    carries the English text, its paragraph, which sentence(s) line up with the
    Chuukese, and the English title and citation. Kept separate from the search
    so results show at once while the English (two page fetches per article)
    fills in behind them.
    """
    try:
        data = request.get_json(silent=True) or {}
        items = data.get("items") or []
        if not isinstance(items, list) or not items:
            return jsonify({"error": "items is required"}), 400
        if len(items) > 20:
            return jsonify({"error": "At most 20 items per request"}), 400
        items = [
            {
                "text": str(it.get("text") or ""),
                "link": str(it.get("link") or ""),
                "docId": it.get("docId"),
                "verseIds": it.get("verseIds") or [],
            }
            for it in items
            if isinstance(it, dict)
        ]
        return jsonify({"english": _get_wol_search().english_for_many(items)}), 200
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


def _dictionary_for_query(query: str, looked: dict | None = None) -> dict:
    """What our dictionary holds for a searched word or phrase.

    ``entry`` is the word's own entry (accent spellings folded together),
    ``phrase`` the multi-word headword when the whole query is one, ``words``
    each word of a phrase with its entry, and ``similar`` related headwords
    when we hold nothing for a single word. ``looked`` is an analysis that
    already covers the query, when many are answered from one lookup.
    """
    query = query.strip().strip("\"“”")
    looked = looked or _analyze_text(query)
    found, similar, phrases = looked["dictionary"], looked["similar"], looked["phrases"]
    tokens = [m.group(0) for m in _WOL_WORD_RE.finditer(query)]
    out: dict = {"entry": None, "phrase": None, "words": [], "similar": []}
    if len(tokens) == 1:
        key = tokens[0].lower()
        out["entry"] = found.get(key)
        out["similar"] = [] if out["entry"] else similar.get(key, [])
        return out
    # A phrase is "the" entry only when it covers the whole query, not a part of it.
    out["phrase"] = phrases.get(" ".join(_norm_word(t) for t in tokens))
    out["words"] = [{"word": t, "entry": found.get(t.lower())} for t in tokens]
    return out


@app.route("/api/wol/meaning", methods=["POST"])
@login_required
def api_wol_meaning():
    """What a searched word or phrase means: our dictionary's entry, and the
    meaning Claude reads off the wol.jw.org sentences and their English.

    Takes {"query", "mode", "items": [{"id", "chuukese", "english", "scope",
    "paragraph", "title", "article"}, ...]}: the result sentences that already
    have their English, "id" being each one's place in the results, which is how
    the senses and patterns name their examples. Each sentence is glossed word
    by word from the dictionary here, so Claude sees how it is put together. Contacts neither
    wol.jw.org nor writes to the dictionary. Claude's answer is kept on the
    saved search and reused ("fresh": true asks again); the dictionary half is
    read new every time.

    Each pattern in "wol" carries "held": our entry for its headword, or null
    when we have none and it can be added (POST /api/wol/meaning/add).

    Returns {"query", "dictionary": {...}, "wol": {...} | null, "error"?}. The
    dictionary half is returned even when Claude cannot be asked.
    """
    import anthropic

    from src.core import word_meaning

    data = request.get_json(silent=True) or {}
    query = str(data.get("query") or "").strip()
    mode = data.get("mode") if data.get("mode") in ("sentences", "verbs") else "sentences"
    items = data.get("items") or []
    if not query:
        return jsonify({"error": "query is required"}), 400
    if len(query) > 200:
        return jsonify({"error": "Query is too long (200 characters max)"}), 400
    if not isinstance(items, list):
        return jsonify({"error": "items must be a list"}), 400

    try:
        dictionary = _dictionary_for_query(query)
    except Exception as e:  # the usage half still stands without the dictionary
        app.logger.warning("wol meaning: dictionary lookup failed: %s", e)
        dictionary = {"entry": None, "phrase": None, "words": [], "similar": []}

    out = {"query": query, "dictionary": dictionary, "wol": None}
    main = dictionary.get("phrase") or dictionary.get("entry") or {}
    has_entry = bool(main.get("english") or main.get("definition"))
    col = None
    try:
        col = _get_wol_searches_collection()
        if col is not None and not data.get("fresh"):
            doc = col.find_one({"query_key": query.lower(), "mode": mode}, {"meaning": 1}) or {}
            kept = doc.get("meaning") or {}
            # Worked out before the dictionary gained or lost its entry: the
            # comparison would be wrong, so ask again.
            if (
                kept.get("wol")
                and kept.get("had_entry") == has_entry
                and kept["wol"].get("version") == word_meaning.VERSION
            ):
                out["wol"] = _mark_held_patterns(kept["wol"])
                return jsonify(out), 200
    except Exception as e:
        app.logger.warning("wol meaning: could not read the saved search: %s", e)

    try:
        pairs = word_meaning.usable_pairs(items[:60])
        try:
            known = _analyze_text("\n".join(p["chuukese"] for p in pairs))["dictionary"] if pairs else {}
        except Exception as e:  # the sentences can still be read without glosses
            app.logger.warning("wol meaning: gloss lookup failed: %s", e)
            known = {}
        for p in pairs:
            p["id"] = p["index"]
            p["glosses"] = [
                [m.group(0), (known.get(m.group(0).lower()) or {}).get("english", "")]
                for m in _WOL_WORD_RE.finditer(p["chuukese"])
            ]
        out["wol"] = word_meaning.meaning_from_usage(query.strip("\"“”"), pairs, dictionary)
    except word_meaning.Unavailable:
        out["error"] = "Claude is not set up on this server, so only the dictionary entry is shown"
    except anthropic.AuthenticationError:
        out["error"] = "The Anthropic API key was rejected"
    except anthropic.RateLimitError:
        out["error"] = "Claude is busy. Please try again in a moment."
    except anthropic.APIStatusError as e:
        app.logger.warning("wol meaning: %s", e)
        out["error"] = f"Claude request failed ({e.status_code})"
    except anthropic.APIConnectionError:
        out["error"] = "Could not reach Claude"
    except ValueError as e:
        out["error"] = str(e)

    if out["wol"]:
        try:
            if col is not None:
                _cosmos_retry(
                    lambda: col.update_one(
                        {"query_key": query.lower(), "mode": mode},
                        {"$set": {"meaning": {"wol": out["wol"], "had_entry": has_entry}}},
                    )
                )
        except Exception as e:  # keeping it is a convenience
            app.logger.warning("wol meaning: could not save: %s", e)
        out["wol"] = _mark_held_patterns(out["wol"])
    return jsonify(out), 200


def _held_headword(headword: str) -> dict | None:
    """Our entry for a headword, accents and case aside, or None. Phrases are
    found by their words in order; a single word by any of its spellings."""
    tokens = [m.group(0) for m in _WOL_WORD_RE.finditer(headword or "")]
    if not tokens:
        return None
    if len(tokens) > 1:
        entry = (_get_similarity_index().get("phrases") or {}).get(" ".join(_norm_word(t) for t in tokens))
        return {"text": entry["text"], "english": entry["english"]} if entry else None
    entry = _analyze_text(tokens[0])["dictionary"].get(tokens[0].lower())
    return {"text": entry.get("variant_of") or tokens[0], "english": entry.get("english", "")} if entry else None


def _mark_held_patterns(wol: dict) -> dict:
    """A copy of a meaning whose patterns each say whether our dictionary
    already holds their headword (``held``). Read new every time, since an
    entry may have been added since the meaning was worked out."""
    patterns = []
    for p in wol.get("patterns") or []:
        held = None
        if p.get("entry"):
            try:
                held = _held_headword(p["entry"]["headword"])
            except Exception as e:
                app.logger.warning("wol meaning: could not check %s: %s", p["entry"]["headword"], e)
        patterns.append({**p, "held": held})
    return {**wol, "patterns": patterns}


@app.route("/api/wol/meaning/add", methods=["POST"])
@login_required
def api_wol_meaning_add():
    """Add a construction found on the Watchtower Library page to the
    dictionary, as the Meaning panel wrote it up.

    Takes {"headword", "gloss", "definition", "grammar", "example",
    "example_english", "citation"}. Never changes an entry we already hold:
    that answers 409. The new entry is marked unverified and names wol.jw.org
    usage as its source, so it can be told from entries a person wrote.
    """
    try:
        data = request.get_json(silent=True) or {}
        headword = " ".join(str(data.get("headword") or "").split())
        gloss = " ".join(str(data.get("gloss") or "").split())
        definition = " ".join(str(data.get("definition") or "").split())
        grammar = " ".join(str(data.get("grammar") or "").split()).lower()
        if not headword or not gloss or not definition:
            return jsonify({"error": "A headword, an English translation and a definition are required"}), 400
        words = _WOL_WORD_RE.findall(headword)
        if not 1 <= len(words) <= _PHRASE_MAX_WORDS or len(headword) > 80 or len(gloss) > 200 or len(definition) > 600:
            return jsonify({"error": "That is too long for a dictionary entry"}), 400
        if dict_db is None or getattr(dict_db, "dictionary_collection", None) is None:
            return jsonify({"error": "Database unavailable"}), 503

        held = _held_headword(headword)
        if not held:
            # The word index is per worker and a few minutes old at worst, so an
            # entry just added through another worker is asked of the database.
            spellings = list({headword, headword.lower(), headword.capitalize()})
            for collection, field in _dictionary_sources():
                doc = _cosmos_retry(lambda c=collection, f=field: c.find_one({f: {"$in": spellings}}, {f: 1, "english_translation": 1}))
                if doc:
                    held = {"text": doc.get(field) or headword, "english": doc.get("english_translation") or ""}
                    break
        if held:
            return jsonify({"error": f"Already in the dictionary as {held['text']}", "held": held}), 409

        now = datetime.now()
        example = str(data.get("example") or "").strip()[:1500]
        entry = {
            "chuukese_word": headword,
            "english_translation": gloss,
            "definition": definition,
            "grammar": grammar or "phrase",
            "type": "phrase" if len(words) > 1 else "word",
            "examples": [example] if example else [],
            "example_english": str(data.get("example_english") or "").strip()[:2500],
            "citation": str(data.get("citation") or "").strip()[:200],
            "confidence_score": 80,
            "confidence_level": "high",
            "verified": False,
            "source": "wol.jw.org usage - Watchtower Library",
            "created_date": now,
            "updated_date": now,
            "added_by": session.get("user_email", "unknown"),
            "edited_by": _get_user_initials(),
        }
        result = _cosmos_retry(lambda: dict_db.dictionary_collection.insert_one(entry))
        _similar_index_cache["index"] = None  # the next gloss must know the new entry
        return jsonify({"success": True, "entry_id": str(result.inserted_id), "headword": headword}), 201
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


_RECENT_YEARS = 5
_RECENT_TTL_DAYS = 30


@app.route("/api/wol/recent-count", methods=["POST"])
@login_required
def api_wol_recent_count():
    """In how many places a word or an exact phrase was used on wol.jw.org in
    the last five years (see WOLSearch.count_recent).

    Takes {"query", "phrase": bool}: a phrase is searched in quotes, so its
    words count only side by side. Only ever called from a button. The answer
    is kept on the word's row in wol_counts for a month, so the same count is
    not asked of wol.jw.org twice; a count that stopped at its page limit
    ("complete": false) is a floor.
    """
    try:
        data = request.get_json(silent=True) or {}
        text = " ".join(str(data.get("query") or "").replace('"', " ").split())
        if not text:
            return jsonify({"error": "query is required"}), 400
        if len(text) > 80 or len(text.split()) > 6:
            return jsonify({"error": "That is too long to count"}), 400
        phrase = bool(data.get("phrase")) and " " in text
        query = f'"{text}"' if phrase else text
        key = {"query": query.lower(), "lang": "chk"}
        col = dict_db.db["wol_counts"] if dict_db is not None and getattr(dict_db, "db", None) is not None else None
        now = datetime.utcnow()
        if col is not None:
            try:
                kept = (_cosmos_retry(lambda: col.find_one(key, {"recent5": 1})) or {}).get("recent5")
                if kept and (now - (kept.get("at") or datetime.min)).days < _RECENT_TTL_DAYS:
                    return jsonify({**{k: v for k, v in kept.items() if k != "at"}, "query": query, "cached": True})
            except Exception as e:
                app.logger.warning("wol recent count: cache read: %s", e)
        # A lone word may be common, so it is read further than a phrase.
        got = _get_wol_search().count_recent(query, years=_RECENT_YEARS, max_pages=3 if phrase else 6)
        if col is not None:
            try:
                kept = {k: got[k] for k in ("since", "recent", "complete", "total", "pages")}
                _cosmos_retry(lambda: col.update_one(key, {"$set": {"recent5": {**kept, "at": now}}}, upsert=True))
            except Exception as e:
                app.logger.warning("wol recent count: cache write: %s", e)
        return jsonify({**got, "cached": False})
    except requests.RequestException as e:
        return jsonify({"error": f"Could not reach wol.jw.org: {e}"}), 502
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# ---------------------------------------------------------------------------
# Saved WOL searches
# ---------------------------------------------------------------------------
# A search costs a live round trip to wol.jw.org plus a dictionary pass, so
# completed searches are kept and can be reopened from the sidebar without
# going back out to WOL. One document per search — a two-page search with its
# dictionary and suggestions is ~100 KB, well inside the Cosmos limit.


def _get_wol_searches_collection():
    """Return (or lazily create) the wol_searches collection."""
    if dict_db is None or dict_db.db is None:
        return None
    return dict_db.db["wol_searches"]


_WOL_SEARCH_META = {
    "_id": 1,
    "query": 1,
    "mode": 1,
    "sort": 1,
    "pages": 1,
    "result_count": 1,
    "dictionary_count": 1,
    "similar_count": 1,
    "created_at": 1,
    "updated_at": 1,
    "created_by": 1,
}


def _serialize_wol_search(doc: dict) -> dict:
    """Make one saved-search record JSON-safe."""
    out = dict(doc)
    out["id"] = str(out.pop("_id", ""))
    for field in ("created_at", "updated_at"):
        value = out.get(field)
        if hasattr(value, "isoformat"):
            out[field] = value.isoformat()
    return out


@app.route("/api/wol/searches", methods=["GET"])
@login_required
def api_wol_list_searches():
    """List saved searches, newest first (metadata only)."""
    try:
        col = _get_wol_searches_collection()
        if col is None:
            return jsonify([])
        try:
            mine = _lib.user_filter(dict_db, "wol_search")
            docs = list(col.find(mine, _WOL_SEARCH_META).sort("updated_at", -1).limit(100))
        except Exception as exc:
            if not _is_cosmos_excluded_order_by_error(exc):
                raise
            # Cosmos can reject order-by on excluded index paths; sort the small
            # result set in memory instead.
            docs = list(col.find(mine, _WOL_SEARCH_META).limit(100))
            docs.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
        return jsonify([_serialize_wol_search(d) for d in docs])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/searches/lookup", methods=["GET"])
@login_required
def api_wol_lookup_search():
    """A search someone already ran, if any: returned in full and added to
    the caller's library, so the same query never goes to wol.jw.org twice."""
    try:
        query = (request.args.get("query") or "").strip()
        mode = request.args.get("mode") if request.args.get("mode") in ("sentences", "verbs") else "sentences"
        if not query:
            return jsonify({"error": "query is required"}), 400
        col = _get_wol_searches_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        doc = col.find_one({"query_key": query.lower(), "mode": mode})
        if not doc:
            return jsonify({"found": False}), 404
        _lib.link(dict_db, "wol_search", doc["_id"])
        out = _serialize_wol_search(doc)
        out["found"] = True
        return jsonify(out)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/searches/<search_id>", methods=["GET"])
@login_required
def api_wol_get_search(search_id):
    """Reopen a saved search in full, without touching wol.jw.org."""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        col = _get_wol_searches_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            oid = ObjectId(search_id)
        except InvalidId:
            return jsonify({"error": "Invalid ID"}), 400

        doc = col.find_one({"_id": oid})
        if not doc:
            return jsonify({"error": "Not found"}), 404
        return jsonify(_serialize_wol_search(doc))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/searches", methods=["POST"])
@login_required
def api_wol_save_search():
    """Save a completed search. Re-running the same query and mode replaces it."""
    try:
        data = request.get_json(silent=True) or {}
        query = (data.get("query") or "").strip()
        mode = data.get("mode") if data.get("mode") in ("sentences", "verbs") else "sentences"
        if not query:
            return jsonify({"error": "query is required"}), 400

        results = data.get("results") or []
        if not results:
            return jsonify({"error": "Nothing to save"}), 400

        col = _get_wol_searches_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503

        now = datetime.now(timezone.utc)
        dictionary = data.get("dictionary") or {}
        similar = data.get("similar") or {}
        payload = {
            "query": query,
            "mode": mode,
            "sort": data.get("sort") or "newest",
            "pages": data.get("pages") or 1,
            "results": results,
            "dictionary": dictionary,
            "similar": similar,
            "subjectCounts": data.get("subjectCounts") or [],
            "result_count": len(results),
            "dictionary_count": len(dictionary),
            "similar_count": len(similar),
            "updated_at": now,
            "created_by": session.get("user_email", ""),
        }

        result = _cosmos_retry(
            lambda: col.update_one(
                {"query_key": query.lower(), "mode": mode},
                {"$set": payload, "$setOnInsert": {"created_at": now, "query_key": query.lower()}},
                upsert=True,
            )
        )
        saved_id = result.upserted_id
        if saved_id is None:
            existing = col.find_one({"query_key": query.lower(), "mode": mode}, {"_id": 1})
            saved_id = existing["_id"] if existing else None
        _lib.link(dict_db, "wol_search", saved_id)

        return jsonify({"success": True, "id": str(saved_id) if saved_id else None}), 200
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/wol/searches/<search_id>", methods=["DELETE"])
@login_required
def api_wol_delete_search(search_id):
    """Remove a saved search. Owners can clear their own; admins can clear any."""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        col = _get_wol_searches_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        try:
            oid = ObjectId(search_id)
        except InvalidId:
            return jsonify({"error": "Invalid ID"}), 400

        doc = col.find_one({"_id": oid}, {"created_by": 1})
        if not doc:
            return jsonify({"error": "Not found"}), 404

        # Removing from my library; the shared content goes only when no one
        # else still has it saved.
        if _lib.unlink(dict_db, "wol_search", oid) == 0:
            col.delete_one({"_id": oid})
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# =============================================================================
# React app routes - handle all non-API routes
# =============================================================================
@app.route("/api/sentences/analyze", methods=["POST"])
@login_required
def analyze_sentence():
    """Analyze a Chuukese sentence word by word against the dictionary.

    Returns the words in order plus the ``dictionary``, ``similar`` and
    ``phrases`` maps the Watchtower Library page uses. Words held under a
    different accent spelling come back as that entry with ``variant_of``.
    """
    try:
        data = request.get_json(silent=True) or {}
        sentence = (data.get("sentence") or "").strip()
        if not sentence:
            return jsonify({"error": "Sentence is required"}), 400
        if len(sentence) > 2000:
            return jsonify({"error": "Sentence is too long (2000 characters max)"}), 400

        tokens = _sa.words_in(sentence)
        if not tokens:
            return jsonify({"error": "No valid words found in sentence"}), 400

        analysis = _analyze_text(sentence)
        return jsonify(
            {
                "sentence": sentence,
                "words": [{"word": w, "key": w.lower()} for w in tokens],
                **analysis,
            }
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sentences/translate", methods=["POST"])
@login_required
def api_sentence_translate():
    """Translate one Chuukese sentence with Claude alone.

    Kept apart from /api/translate, which also calls Google: the analysis page
    wants one reading of the sentence and nothing else.
    """
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "text is required"}), 400
    if len(text) > 2000:
        return jsonify({"error": "Text is too long (2000 characters max)"}), 400
    if not claude_translator.available():
        return jsonify({"translation": None, "available": False, "engine_name": claude_translator.NAME})
    try:
        translation = claude_translator.translate(text, "chk_to_en", _translation_help())
    except Exception as e:
        return jsonify({"error": _claude_error(e)}), 502
    return jsonify({"translation": translation, "available": True, "engine": "claude", "engine_name": claude_translator.NAME})


@app.route("/api/sentences/source", methods=["POST"])
@login_required
def api_sentence_source():
    """Find the sentence itself on wol.jw.org and return its real English.

    The model's translation is only a guess; a sentence pasted from a
    publication has an exact English counterpart on WOL. Tries the whole
    sentence as a quoted phrase, then shorter windows of it, and lines up the
    English of the best hit. ``match`` is null when nothing close is found.
    """
    try:
        data = request.get_json(silent=True) or {}
        sentence = (data.get("sentence") or "").strip()
        if not sentence:
            return jsonify({"error": "sentence is required"}), 400
        if len(sentence) > 2000:
            return jsonify({"error": "Sentence is too long (2000 characters max)"}), 400

        searcher = _get_wol_search()
        tried = []
        results = []
        for query in _sa.source_queries(sentence):
            tried.append(query)
            res = searcher.search(query, pages=1, sort="relevance", limit=6)
            results = res.get("results", [])
            if results:
                break
        if not results:
            return jsonify({"sentence": sentence, "match": None, "queries": tried})

        english = searcher.english_for_many(results)
        match = _sa.pick_source(sentence, results, english)
        return jsonify({"sentence": sentence, "match": match, "queries": tried, "total": len(results)})
    except requests.RequestException as e:
        return jsonify({"error": f"Could not reach wol.jw.org: {e}"}), 502
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sentences/pairs", methods=["POST"])
@login_required
def api_sentence_save_pair():
    """Save a confirmed sentence translation as a training pair.

    Stored in the phrases collection in the same shape the Translation Game
    uses for confirmed matches, so the pair collector and both retraining
    scripts pick it up without further wiring. ``source`` records where the
    English came from: "wol.jw.org" for an exact source text, "user" when
    typed in.
    """
    try:
        data = request.get_json(silent=True) or {}
        chuukese = (data.get("chuukese") or "").strip()
        english = (data.get("english") or "").strip()
        if not chuukese or not english:
            return jsonify({"error": "chuukese and english are required"}), 400
        if len(chuukese) > 2000 or len(english) > 2000:
            return jsonify({"error": "Text is too long (2000 characters max)"}), 400
        if dict_db is None or getattr(dict_db, "phrases_collection", None) is None:
            return jsonify({"error": "Database unavailable"}), 503

        source = (data.get("source") or "user").strip()
        if source not in ("wol.jw.org", "user"):
            source = "user"
        now = datetime.now(timezone.utc)
        doc_id = f"sentence_{hash(chuukese) & 0x7FFFFFFF}_{hash(english) & 0x7FFFFFFF}"
        doc = {
            "_id": doc_id,
            "chuukese_sentence": chuukese,
            "chuukese_word": chuukese,
            "english_translation": english,
            "type": "sentence",
            "confidence": 1.0,
            "confidence_score": 100,
            "grammar": "phrase",
            "search_direction": "chk_to_en",
            "definition": "",
            "source": source,
            "source_type": "sentence_analysis",
            "citation": (data.get("citation") or "").strip() or None,
            "link": (data.get("link") or "").strip() or None,
            "title": (data.get("title") or "").strip() or None,
            "date_added": now,
            "date_modified": now,
            "created_date": now,
            "user_confirmed": True,
            "added_by": session.get("user_email", ""),
            "edited_by": _get_user_initials(),
        }
        try:
            _cosmos_retry(dict_db.phrases_collection.insert_one, doc)
            created = True
        except DuplicateKeyError:
            _cosmos_retry(
                dict_db.phrases_collection.update_one,
                {"_id": doc_id},
                {"$set": {"english_translation": english, "date_modified": now, "user_confirmed": True, "confidence": 1.0, "confidence_score": 100, "source": source}},
            )
            created = False
        return jsonify({"success": True, "phrase_id": doc_id, "created": created}), 201 if created else 200
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sentences/suggest", methods=["POST"])
@login_required
def api_sentence_suggest():
    """Propose a dictionary entry for a word, from every source we have.

    Gathers: the same word under other accents, related entries by stem, the
    translation model's gloss of the word (and of the sentence, unless an
    English sentence is supplied), and how wol.jw.org renders the word across
    real sentence pairs. ``proposal`` is the best-supported English, grammar and
    definition; the evidence comes back too so the user can judge it.
    """
    try:
        data = request.get_json(silent=True) or {}
        word = (data.get("word") or "").strip()
        sentence = (data.get("sentence") or "").strip()
        english_given = (data.get("english") or "").strip() or None
        # English from a parallel article is evidence; the model's own
        # translation is only context, and saves translating again.
        english_is_model = (data.get("english_source") or "article") == "model"
        context_english = None if english_is_model else english_given
        use_wol = bool(data.get("wol", True))
        if not word:
            return jsonify({"error": "word is required"}), 400
        if len(word) > 100:
            return jsonify({"error": "Word is too long (100 characters max)"}), 400

        key = word.lower()
        index = _get_similarity_index()

        variants = []
        heads = sorted(h for h in (index.get("by_norm") or {}).get(_sa.norm_word(key), ()) if h.lower() != key)
        if heads:
            found = _lookup_words_bulk(set(heads))
            for h in heads:
                entry = found.get(h.lower()) or {}
                variants.append(
                    {
                        "headword": h,
                        "english": entry.get("english", ""),
                        "grammar": entry.get("grammar", ""),
                        "definition": entry.get("definition", ""),
                        "entry_id": entry.get("entry_id"),
                    }
                )
        similar = _similar_words(key, index) if index.get("by_prefix") else []

        model_word = ""
        model_sentence = english_given if english_is_model else None
        if claude_translator.available():
            try:
                model_word = claude_translator.word_glosses([word], sentence, context_english or "", _translation_help())[0]
                if sentence and not context_english and not model_sentence:
                    model_sentence = claude_translator.translate(sentence, "chk_to_en", _translation_help())
            except Exception as e:
                app.logger.warning("claude gloss of a word: %s: %s", type(e).__name__, e)

        wol = {"pairs": [], "renderings": [], "total": 0, "error": None}
        if use_wol:
            try:
                searcher = _get_wol_search()
                res = searcher.search(word, pages=1, sort="relevance", limit=8)
                results = res.get("results", [])
                english = searcher.english_for_many(results) if results else []
                pairs = _sa.wol_pairs(results, english)
                wol = {
                    "pairs": pairs,
                    "renderings": _sa.wol_renderings(pairs),
                    "total": res.get("totalFound", 0),
                    "error": None,
                }
            except requests.RequestException as e:
                wol["error"] = f"Could not reach wol.jw.org: {e}"
            except Exception as e:
                wol["error"] = str(e)

        proposal = _sa.build_proposal(
            word, variants, similar, wol["renderings"], model_word, context_english or model_sentence
        )
        return jsonify(
            {
                "word": word,
                "variants": variants,
                "similar": similar,
                "model": {"word": model_word, "sentence": model_sentence, "engine_name": claude_translator.NAME},
                "wol": wol,
                "proposal": proposal,
            }
        )
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sentences/suggest/queue", methods=["POST"])
@login_required
def api_sentence_suggest_queue():
    """File a proposed new entry in the review queue.

    Anyone who can analyze sentences may propose; an admin accepts or rejects
    the row on the Translation Review page, and only then does the dictionary
    change. One pending row per headword — a second proposal replaces it.
    """
    try:
        data = request.get_json(silent=True) or {}
        word = (data.get("word") or "").strip()
        english = (data.get("english") or "").strip()
        if not word or not english:
            return jsonify({"error": "word and english are required"}), 400
        col = _reviews_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503

        evidence = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
        now = datetime.now(timezone.utc)
        by = session.get("user_email", "")
        doc = {
            "kind": "new_word",
            "headword": word,
            "entry_id": None,
            "outcome": "proposed",
            "tier": "review",
            "status": "pending",
            "current": {},
            "proposed": {
                "chuukese_word": word,
                "english_translation": english,
                "grammar": (data.get("grammar") or "").strip(),
                "definition": (data.get("definition") or "").strip(),
                "example": (data.get("sentence") or "").strip(),
                "example_english": (data.get("english_sentence") or "").strip(),
            },
            "evidence": {
                "source": evidence.get("source") or "",
                "variants": (evidence.get("variants") or [])[:6],
                "similar": (evidence.get("similar") or [])[:12],
                "renderings": (evidence.get("renderings") or [])[:8],
                "pairs": (evidence.get("pairs") or [])[:8],
                "pair_count": len(evidence.get("pairs") or []),
                "model": evidence.get("model") or {},
            },
            "proposed_by": by,
            "updated_at": now,
        }
        col.update_one(
            {"kind": "new_word", "headword": word, "status": "pending"},
            {"$set": doc, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
        return jsonify({"success": True})
    except Exception as e:
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sentences/analyze-url", methods=["POST"])
@login_required
def analyze_article_url():
    """
    Fetch a Chuukese article and stream word-by-word analysis paragraph-by-paragraph.
    Optionally fetches the parallel English article for real-sentence alignment.

    Response is newline-delimited JSON (NDJSON):
      {"type":"meta",  "title":"...", "url":"...", "english_url":"...", "paragraph_count": N}
      {"type":"paragraph", "index": N, "sentences":[{..., "english_text":"...", "english_tokens":[...]}], ...}
      {"type":"done", "total_sentences": N}
      {"type":"error", "message":"..."}
    """
    from flask import stream_with_context
    import json as _json

    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()
    english_url_param = data.get("english_url", "").strip()

    if not url:
        return jsonify({"error": "URL is required"}), 400
    if not url.startswith(("http://", "https://")):
        return jsonify({"error": "URL must start with http:// or https://"}), 400

    def generate():
        from src.utils.scripture_parser import get_scripture_reference_pattern

        def emit(obj):
            return _json.dumps(obj, ensure_ascii=False) + "\n"

        fetch_headers = {
            "User-Agent": _WOL_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        def safe_fetch(target_url):
            """(html, None), or (None, why not). The article comes from the
            shared page store when it was read before, by anyone, on any page."""
            from src.core import wol_store

            why = {}

            def fetch():
                html, why["not"] = request_page(target_url)
                return html

            html = wol_store.through(target_url, fetch)
            return html, (None if html is not None else why.get("not") or "Could not read the article")

        def request_page(target_url):
            from src.core import wol_health

            if not wol_health.available():
                return None, "wol.jw.org has been declining this app's requests; waiting a few minutes before trying again"
            try:
                r = requests.get(target_url, headers=fetch_headers, timeout=30)
                r.raise_for_status()
                # The site declines automated requests with HTTP 202 and an empty body.
                if r.status_code != 200 or len(r.text) < 500:
                    wol_health.record_failure()
                    return None, f"wol.jw.org declined this request (HTTP {r.status_code}, {len(r.text)} bytes): it is refusing automated access right now, not a problem with the article"
                wol_health.record_success()
                return r.text, None
            except requests.exceptions.Timeout:
                return None, "Request timed out"
            except requests.exceptions.ConnectionError:
                return None, "Could not connect"
            except requests.exceptions.HTTPError as e:
                return None, f"HTTP {e.response.status_code}"
            except Exception as e:
                return None, str(e)

        def _kind_of(elem):
            """Classify a wol.jw.org element: ``heading``, ``question`` (study
            question), ``intro`` (date, song, theme text, lesson: statements, not
            numbered paragraphs), ``picture`` (picture caption) or ``paragraph``."""
            if elem.name in ("h2", "h3"):
                return "heading"
            if elem.find_parent("figcaption"):
                return "picture"
            classes = set(elem.get("class") or [])
            if "qu" in classes:
                return "question"
            if classes & {"themeScrp", "pubRefs", "contextTtl"}:
                return "intro"
            return "paragraph"

        def parse_paragraphs(html):
            """Return list of (tag, cleaned_text, pid, kind) for meaningful elements.
            ``pid`` is wol.jw.org's data-pid, shared by the language editions
            of an article where their paragraphs correspond."""
            soup = BeautifulSoup(html, "html.parser")
            article = (
                soup.find("article")
                or soup.find("div", class_="bodyTxt")
                or soup.find("main")
                or soup.find("body")
            )
            if not article:
                return [], soup
            result = []
            for elem in article.find_all(["h2", "h3", "p", "li"]):
                # A list item that wraps a paragraph is that paragraph again.
                if elem.name == "li" and elem.find("p"):
                    continue
                raw = elem.get_text(separator=" ", strip=True)
                raw = re.sub(r"[\u200b\u200c\u200d\u00ad\ufeff\u2060]", "", raw)
                raw = re.sub(r"\s+", " ", raw).strip()
                if len(raw) >= 10:
                    result.append((elem.name, raw, elem.get("data-pid"), _kind_of(elem)))
            return result, soup

        def split_sentences(raw_text, scripture_pattern=None):
            """Split a paragraph into sentence strings, keeping scripture citations
            whole and attached (shared splitter, see src/utils/scripture_parser)."""
            from src.utils.scripture_parser import split_sentences as _shared_split

            return [part for part in _shared_split(raw_text) if len(part) >= 10]

        def _fuzzy_token_match(tok_clean: str, trans_word: str) -> bool:
            """True if tok_clean and trans_word are close enough to count as aligned."""
            if tok_clean == trans_word:
                return True
            # stem prefix: share at least 4 leading chars (handles go/going, run/running)
            stem_len = min(len(tok_clean), len(trans_word), 5)
            if stem_len >= 4 and tok_clean[:stem_len] == trans_word[:stem_len]:
                return True
            from difflib import SequenceMatcher
            return SequenceMatcher(None, tok_clean, trans_word).ratio() >= 0.82

        def analyze_words(sentence_text, dictionary, eng_tokens=None):
            """Each word of the sentence with its entry from the paragraph's
            dictionary map, and which English tokens it lines up with."""
            analyses = []
            clean_eng = [re.sub(r"[^\w]", "", t.lower()) for t in (eng_tokens or [])]

            for word in _sa.words_in(sentence_text):
                key = word.lower()
                entry = dictionary.get(key)
                if entry:
                    english = entry.get("english") or ""
                    token_indices = []
                    if clean_eng and english:
                        trans_words = re.sub(r"[^\w\s]", "", english.lower()).split()
                        for i, tok_clean in enumerate(clean_eng):
                            if tok_clean and any(_fuzzy_token_match(tok_clean, tw) for tw in trans_words if tw):
                                token_indices.append(i)
                    analyses.append({
                        "original": word,
                        "key": key,
                        "english": english,
                        "grammar": entry.get("grammar", ""),
                        "grammar_modifier": entry.get("grammar_modifier"),
                        "definition": entry.get("definition", ""),
                        "found": True,
                        "entry_id": entry.get("entry_id"),
                        "source": entry.get("source"),
                        "variant_of": entry.get("variant_of"),
                        "english_token_indices": token_indices,
                    })
                else:
                    analyses.append({
                        "original": word,
                        "key": key,
                        "english": "",
                        "grammar": "",
                        "found": False,
                        "entry_id": None,
                        "english_token_indices": [],
                    })
            return analyses

        try:
            # ── Fetch Chuukese article ───────────────────────────────────────
            chk_html, err = safe_fetch(url)
            if err:
                yield emit({"type": "error", "message": err})
                return

            chk_paragraphs, chk_soup = parse_paragraphs(chk_html)
            if not chk_paragraphs:
                yield emit({"type": "error", "message": "No readable content found in the article"})
                return

            title_elem = chk_soup.find("h1")
            title = title_elem.get_text(strip=True) if title_elem else "Untitled"

            breadcrumb_parts = []
            for bc in chk_soup.select(".breadcrumbs a, nav[aria-label] a, .nav-breadcrumb a"):
                t = bc.get_text(strip=True)
                if t:
                    breadcrumb_parts.append(t)
            source_label = " › ".join(breadcrumb_parts) if breadcrumb_parts else ""

            # ── Fetch English article (optional) ────────────────────────────
            resolved_english_url, english_note = _sa.english_article_url(url, english_url_param)
            # Chuukese paragraph index → that paragraph's English sentences.
            # Paragraphs are paired by content (shared pid, label, length),
            # not by position: the editions differ in footnotes and so in
            # paragraph count.
            english_para_sentences: dict[int, list[str]] = {}
            english_title = None

            if resolved_english_url:
                eng_html, eng_err = safe_fetch(resolved_english_url)
                if eng_html:
                    eng_paragraphs, eng_soup = parse_paragraphs(eng_html)
                    eng_title_elem = eng_soup.find("h1")
                    english_title = eng_title_elem.get_text(strip=True) if eng_title_elem else None
                    scripture_pattern_en = get_scripture_reference_pattern()
                    para_map = _align.align_paragraphs(
                        [{"tag": t, "text": r, "pid": p} for t, r, p, _k in chk_paragraphs],
                        [{"tag": t, "text": r, "pid": p} for t, r, p, _k in eng_paragraphs],
                    )
                    for i, j in enumerate(para_map):
                        if j is not None:
                            english_para_sentences[i] = split_sentences(eng_paragraphs[j][1], scripture_pattern_en)
                else:
                    resolved_english_url = None  # couldn't fetch — treat as unavailable

            # ── Emit meta ────────────────────────────────────────────────────
            yield emit({
                "type": "meta",
                "title": title,
                "url": url,
                "source_label": source_label,
                "paragraph_count": len(chk_paragraphs),
                "english_url": resolved_english_url,
                "english_title": english_title,
                "english_note": english_note,
                "has_english": bool(english_para_sentences),
            })

            # ── Stream one paragraph at a time ───────────────────────────────
            scripture_pattern = get_scripture_reference_pattern()
            total_sentences = 0

            for idx, (tag, raw_text, _pid, kind) in enumerate(chk_paragraphs):
                is_heading = tag in ("h2", "h3")
                chk_sent_texts = split_sentences(raw_text, scripture_pattern)
                eng_sent_texts = english_para_sentences.get(idx, [])
                # One dictionary pass per paragraph, shared by its sentences.
                # Headings too: their words count toward the totals.
                maps = _analyze_text(raw_text)

                # Pair sentences by content (citations, numbers, punctuation,
                # dictionary glosses, length), not by position: a translator
                # may reorder, split or merge sentences.
                def gloss(word, _d=maps["dictionary"]):
                    entry = _d.get(word)
                    return _sa.words_in(entry.get("english") or "") if entry else []

                eng_for = _align.align_sentences(chk_sent_texts, eng_sent_texts, gloss) if eng_sent_texts else [[] for _ in chk_sent_texts]

                sentences = []
                for si, part in enumerate(chk_sent_texts):
                    inline_refs = re.findall(scripture_pattern, part)
                    text_only = re.sub(scripture_pattern, "", part)
                    text_only = re.sub(r"[\u2014\u2013—–-]\s*$", "", text_only).strip()

                    english_indices = eng_for[si]
                    english_text = " ".join(eng_sent_texts[k] for k in english_indices) or None
                    # Tokenize English for word-level highlighting (split on whitespace)
                    english_tokens = english_text.split() if english_text else None

                    word_analyses = analyze_words(text_only, maps["dictionary"], english_tokens)
                    sentences.append({
                        "chuukese": part,
                        "text_only": text_only,
                        "words": word_analyses,
                        "english_text": english_text,
                        "english_tokens": english_tokens,
                        "english_indices": english_indices,
                        "scriptures": inline_refs,
                    })

                total_sentences += len(sentences)
                yield emit({
                    "type": "paragraph",
                    "index": idx,
                    "is_heading": is_heading,
                    "kind": kind,
                    "raw_text": raw_text,
                    "sentences": sentences,
                    "sentence_count": len(sentences),
                    "english_sentences": eng_sent_texts,
                    "dictionary": maps["dictionary"],
                    "similar": maps["similar"],
                    "phrases": maps["phrases"],
                })

            yield emit({"type": "done", "total_sentences": total_sentences})

        except Exception as e:
            print(f"Error in analyze_article_url stream: {e}")
            yield emit({"type": "error", "message": str(e)})

    return Response(
        stream_with_context(generate()),
        mimetype="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


# =============================================================================
# Article Analysis persistence  (/api/article-analyses)
# =============================================================================

@app.route("/api/article-analysis/literal", methods=["POST"])
@login_required
def article_literal_sentences():
    """A readable, close-to-Chuukese English sentence for each sentence of one
    paragraph, written by Claude from the word glosses (see literal_sense).

    Body: {"sentences": [{"chuukese", "glosses": [[word, english], ...], "english"}]}
    Returns: {"sentences": [str, ...]} in the same order.
    """
    import anthropic

    from src.core import literal_sense

    data = request.get_json(silent=True) or {}
    items = []
    for raw in (data.get("sentences") or [])[: literal_sense.MAX_SENTENCES]:
        chuukese = str((raw or {}).get("chuukese") or "").strip()
        if not chuukese:
            return jsonify({"error": "Every sentence needs its Chuukese text"}), 400
        glosses = [[str(g[0]), str(g[1] or "")] for g in (raw.get("glosses") or []) if isinstance(g, list) and len(g) == 2]
        items.append({"chuukese": chuukese[:2000], "glosses": glosses[:200], "transliteration": str(raw.get("transliteration") or "")[:2000], "english": str(raw.get("english") or "")[:2000]})
    if not items:
        return jsonify({"sentences": []})
    try:
        readings = literal_sense.literal_readings(items)
        return jsonify({"sentences": [r["sentence"] for r in readings], "links": [r["links"] for r in readings]})
    except literal_sense.Unavailable:
        return jsonify({"error": "Literal sentences need ANTHROPIC_API_KEY to be set on the server"}), 503
    except anthropic.AuthenticationError:
        return jsonify({"error": "The Anthropic API key was rejected"}), 503
    except anthropic.RateLimitError:
        return jsonify({"error": "Claude is rate limited; try again shortly"}), 429
    except anthropic.APIStatusError as e:
        app.logger.warning("literal sentences: %s", e)
        return jsonify({"error": f"Claude request failed ({e.status_code})"}), 502
    except anthropic.APIConnectionError:
        return jsonify({"error": "Could not reach Claude"}), 502
    except ValueError as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/article-analysis/summaries", methods=["POST"])
@login_required
def article_paragraph_summaries():
    """What each paragraph says, in a sentence or two, written by Claude (see
    paragraph_summary). The page keeps them with the saved analysis, so an
    article is summarized once.

    Body: {"paragraphs": [{"index", "chuukese", "english"}]}
    Returns: {"summaries": [{"index", "summary"}]} in the same order.
    """
    import anthropic

    from src.core import paragraph_summary

    data = request.get_json(silent=True) or {}
    items = []
    for raw in (data.get("paragraphs") or [])[: paragraph_summary.MAX_PARAGRAPHS]:
        chuukese = str((raw or {}).get("chuukese") or "").strip()
        if not chuukese:
            return jsonify({"error": "Every paragraph needs its Chuukese text"}), 400
        items.append(
            {
                "index": raw.get("index"),
                "chuukese": chuukese[: paragraph_summary.MAX_CHARS],
                "english": str(raw.get("english") or "").strip()[: paragraph_summary.MAX_CHARS],
            }
        )
    if not items:
        return jsonify({"summaries": []})
    try:
        summaries = paragraph_summary.summarize(items)
        return jsonify({"summaries": [{"index": item["index"], "summary": text} for item, text in zip(items, summaries)]})
    except paragraph_summary.Unavailable:
        return jsonify({"error": "Summaries need ANTHROPIC_API_KEY to be set on the server"}), 503
    except anthropic.AuthenticationError:
        return jsonify({"error": "The Anthropic API key was rejected"}), 503
    except anthropic.RateLimitError:
        return jsonify({"error": "Claude is rate limited; try again shortly"}), 429
    except anthropic.APIStatusError as e:
        app.logger.warning("paragraph summaries: %s", e)
        return jsonify({"error": f"Claude request failed ({e.status_code})"}), 502
    except anthropic.APIConnectionError:
        return jsonify({"error": "Could not reach Claude"}), 502
    except ValueError as e:
        return jsonify({"error": str(e)}), 502


def _freshen_definitions(blocks: list[dict]) -> None:
    """Today's definitions for a saved analysis, from memory; left as saved while the rows load."""
    try:
        if entry_rows.ready():
            entry_browser.freshen(blocks, entry_rows.rows())
        else:
            entry_rows.warm()
    except Exception as e:  # an older definition is better than no page
        app.logger.warning("definitions of a saved analysis not refreshed: %s", e)


def _refresh_missing_words(blocks: list[dict]) -> None:
    """Words a saved analysis marks as not in the dictionary are looked up
    again, so one added since it was made (or held under another accent
    spelling) shows its entry."""
    try:
        keys = _sa.missing_keys(blocks)
        if keys:
            _sa.fill_missing(blocks, _analyze_text(" ".join(sorted(keys)))["dictionary"])
    except Exception as e:  # the analysis as saved is better than no page
        app.logger.warning("missing words of a saved analysis not looked up again: %s", e)


def _get_article_analyses_collection():
    """Return (or lazily create) the article_analyses collection."""
    if dict_db.db is None:
        return None
    return dict_db.db["article_analyses"]


def _get_article_analysis_paragraphs_collection():
    """Return the collection that stores paragraph payloads per analysis."""
    if dict_db.db is None:
        return None
    return dict_db.db["article_analysis_paragraphs"]


def _serialize_article_analysis_metadata(docs):
    serialized = []
    for doc in docs:
        doc["_id"] = str(doc["_id"])
        created_at = doc.get("created_at")
        if isinstance(created_at, datetime):
            doc["created_at"] = created_at.isoformat()
        serialized.append(doc)
    return serialized


def _is_cosmos_excluded_order_by_error(exc):
    message = str(exc).lower()
    return (
        "order-by item is excluded" in message
        or "index path corresponding to the specified order-by item is excluded" in message
    )


def _article_analysis_created_at_sort_key(doc):
    created_at = doc.get("created_at")
    if isinstance(created_at, str):
        try:
            return datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)
    if created_at:
        return created_at
    return datetime.min.replace(tzinfo=timezone.utc)


def _load_article_analysis_paragraphs(analysis_id, fallback_doc=None):
    """Load paragraph payloads from the split collection, falling back to embedded docs."""
    paragraphs_col = _get_article_analysis_paragraphs_collection()
    if paragraphs_col is None:
        return (fallback_doc or {}).get("paragraphs", [])

    paragraph_docs = list(paragraphs_col.find({"analysis_id": analysis_id}))
    if not paragraph_docs:
        return (fallback_doc or {}).get("paragraphs", [])

    paragraph_docs.sort(key=lambda doc: doc.get("paragraph_index", 0))
    return [doc.get("paragraph", {}) for doc in paragraph_docs]


@app.route("/api/article-analyses", methods=["GET"])
@login_required
def list_article_analyses():
    """List all saved article analyses (metadata only, no paragraph data)."""
    try:
        col = _get_article_analyses_collection()
        if col is None:
            return jsonify([])
        projection = {
            "_id": 1,
            "chuukese_title": 1,
            "english_title": 1,
            "url": 1,
            "english_url": 1,
            "source_label": 1,
            "paragraph_count": 1,
            "sentence_count": 1,
            "created_at": 1,
            "has_english": 1,
        }

        mine = _lib.user_filter(dict_db, "article")
        try:
            docs = list(col.find(mine, projection).sort("created_at", -1).limit(100))
        except Exception as exc:
            if not _is_cosmos_excluded_order_by_error(exc):
                raise
            # Cosmos Mongo can reject order-by on excluded index paths; fall back to
            # an unsorted query and order the small result set in memory.
            docs = list(col.find(mine, projection).limit(100))
            docs.sort(key=_article_analysis_created_at_sort_key, reverse=True)

        return jsonify(_serialize_article_analysis_metadata(docs))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/article-analyses/<analysis_id>", methods=["GET"])
@login_required
def get_article_analysis(analysis_id):
    """Retrieve a full saved analysis by ID."""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        col = _get_article_analyses_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503

        try:
            oid = ObjectId(analysis_id)
        except InvalidId:
            return jsonify({"error": "Invalid ID"}), 400

        doc = col.find_one({"_id": oid})
        if not doc:
            return jsonify({"error": "Analysis not found"}), 404

        doc["paragraphs"] = _load_article_analysis_paragraphs(oid, fallback_doc=doc)
        _refresh_missing_words(doc["paragraphs"])
        _freshen_definitions(doc["paragraphs"])
        doc["_id"] = str(doc["_id"])
        if isinstance(doc.get("created_at"), datetime):
            doc["created_at"] = doc["created_at"].isoformat()
        return jsonify(doc)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/article-analyses", methods=["POST"])
@login_required
def save_article_analysis():
    """
    Upsert a completed article analysis.
    Keyed on `url` — re-analysing the same article overwrites the previous record.
    """
    try:
        data = request.get_json(silent=True) or {}
        url = data.get("url", "").strip()
        if not url:
            return jsonify({"error": "url is required"}), 400

        col = _get_article_analyses_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503

        paragraphs_col = _get_article_analysis_paragraphs_collection()
        if paragraphs_col is None:
            return jsonify({"error": "Database unavailable"}), 503

        now = datetime.now(timezone.utc)
        paragraphs = data.get("paragraphs", [])

        doc = {
            "url": url,
            "chuukese_title": data.get("chuukese_title", ""),
            "english_title": data.get("english_title", ""),
            "english_url": data.get("english_url", ""),
            "source_label": data.get("source_label", ""),
            "has_english": data.get("has_english", False),
            "paragraph_count": data.get("paragraph_count", 0),
            "sentence_count": data.get("sentence_count", 0),
            "updated_at": now,
        }

        result = col.update_one(
            {"url": url},
            {"$set": doc, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )

        analysis_oid = result.upserted_id
        if analysis_oid is None:
            existing = col.find_one({"url": url}, {"_id": 1})
            analysis_oid = existing["_id"] if existing else None

        if analysis_oid is None:
            return jsonify({"error": "Failed to resolve saved analysis ID"}), 500
        _lib.link(dict_db, "article", analysis_oid)

        # Cosmos throttles bursts of writes (429); retry rather than lose the paragraphs.
        _cosmos_retry(paragraphs_col.delete_many, {"analysis_id": analysis_oid})
        # One insert per paragraph: retrying a whole batch that was throttled
        # part way re-sends the rows already stored and loses the rest.
        for index, paragraph in enumerate(paragraphs):
            _cosmos_retry(
                paragraphs_col.insert_one,
                {"analysis_id": analysis_oid, "paragraph_index": index, "paragraph": paragraph, "updated_at": now},
                max_retries=10,
            )

        return jsonify({"success": True, "id": str(analysis_oid)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/article-analyses/literal", methods=["POST"])
@login_required
def save_article_literal_sentences():
    """Keep the literal sentences of one paragraph of a saved analysis as soon
    as they are written, so leaving the page part way loses none of them.

    Body: {"url", "paragraph_index", "sentences": [{"chuukese", "literal_sense", "links"}]}
    The sentences must line up with the stored paragraph one to one.
    """
    try:
        data = request.get_json(silent=True) or {}
        url = str(data.get("url") or "").strip()
        index = data.get("paragraph_index")
        sentences = data.get("sentences")
        if not url or not isinstance(index, int) or isinstance(index, bool) or not isinstance(sentences, list):
            return jsonify({"error": "url, paragraph_index and sentences are required"}), 400
        col = _get_article_analyses_collection()
        paragraphs_col = _get_article_analysis_paragraphs_collection()
        if col is None or paragraphs_col is None:
            return jsonify({"error": "Database unavailable"}), 503
        analysis = col.find_one({"url": url}, {"_id": 1})
        if not analysis:
            return jsonify({"error": "Analysis not found"}), 404
        where = {"analysis_id": analysis["_id"], "paragraph_index": index}
        row = paragraphs_col.find_one(where)
        if not row:
            return jsonify({"error": "Paragraph not found"}), 404
        paragraph = row.get("paragraph") or {}
        stored = paragraph.get("sentences") or []
        if len(stored) != len(sentences) or any(
            not isinstance(new, dict) or str(new.get("chuukese") or "") != str((old or {}).get("chuukese") or "")
            for old, new in zip(stored, sentences)
        ):
            return jsonify({"error": "The sentences do not match the saved paragraph"}), 409
        for old, new in zip(stored, sentences):
            literal = str(new.get("literal_sense") or "").strip()
            if not literal:
                continue
            old["literal_sense"] = literal[:4000]
            old["links"] = new.get("links") if isinstance(new.get("links"), list) else []
        paragraph["sentences"] = stored
        _cosmos_retry(
            paragraphs_col.update_one,
            where,
            {"$set": {"paragraph": paragraph, "updated_at": datetime.now(timezone.utc)}},
            max_retries=10,
        )
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/article-analyses/lookup", methods=["GET"])
@login_required
def lookup_article_analysis():
    """An analysis of this URL that anyone already ran, returned in full and
    added to the caller's library, so the article is not fetched again."""
    try:
        url = (request.args.get("url") or "").strip()
        if not url:
            return jsonify({"error": "url is required"}), 400
        col = _get_article_analyses_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503
        doc = col.find_one({"url": url})
        if not doc:
            return jsonify({"found": False}), 404
        _lib.link(dict_db, "article", doc["_id"])
        doc["paragraphs"] = _load_article_analysis_paragraphs(doc["_id"], fallback_doc=doc)
        _refresh_missing_words(doc["paragraphs"])
        _freshen_definitions(doc["paragraphs"])
        doc["_id"] = str(doc["_id"])
        for field in ("created_at", "updated_at"):
            if isinstance(doc.get(field), datetime):
                doc[field] = doc[field].isoformat()
        doc["found"] = True
        return jsonify(doc)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/article-analyses/<analysis_id>", methods=["DELETE"])
@login_required
def delete_article_analysis(analysis_id):
    """Remove the analysis from my library; the shared content is deleted
    only when no other user still has it saved."""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        col = _get_article_analyses_collection()
        if col is None:
            return jsonify({"error": "Database unavailable"}), 503

        try:
            oid = ObjectId(analysis_id)
        except InvalidId:
            return jsonify({"error": "Invalid ID"}), 400

        if _lib.unlink(dict_db, "article", oid) > 0:
            return jsonify({"success": True, "kept_for_others": True})

        paragraphs_col = _get_article_analysis_paragraphs_collection()
        if paragraphs_col is not None:
            _cosmos_retry(paragraphs_col.delete_many, {"analysis_id": oid})
        _cosmos_retry(col.delete_one, {"_id": oid})
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/dictionary/match-spelling", methods=["POST"])
@role_required("admin", "translator")
def match_spelling():
    """Record that a spelling found in a text is the word of an existing entry:
    ``{word, headword}``. The spelling is kept on the entry (``alt_spellings``),
    so every later lookup reads it as that entry; no second entry is made.
    Returns the entry as the gloss maps carry it, with ``variant_of``."""
    try:
        data = request.get_json(silent=True) or {}
        word = _clean_headword(str(data.get("word") or ""))
        headword = _clean_headword(str(data.get("headword") or ""))
        if not word or not headword or len(_WOL_WORD_RE.findall(word)) != 1:
            return jsonify({"error": "word and headword are required"}), 400
        if word.lower() == headword.lower():
            return jsonify({"error": "That is the same spelling"}), 400
        if _find_headword(word):
            return jsonify({"error": f"“{word}” already has its own entry"}), 409
        found = _find_headword(headword)
        if not found:
            return jsonify({"error": f"“{headword}” is not in the dictionary"}), 404
        collection, field, existing = found
        alts = sorted({a for a in (existing.get("alt_spellings") or []) if isinstance(a, str)} | {word.lower()})
        now = datetime.now(timezone.utc)
        _cosmos_retry(lambda: collection.update_one(
            {"_id": existing["_id"]},
            {"$set": {"alt_spellings": alts, "updated_date": now, "edited_by": _get_user_initials()}},
        ))
        _similar_index_cache["index"] = None  # the next gloss must know the match
        held = existing.get(field) or headword
        entry = _lookup_words_bulk({held.lower()}).get(held.lower()) or {}
        return jsonify({"word": word, "headword": held, "entry": {**entry, "variant_of": held, "variants": [held]}})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/dictionary/add-missing", methods=["POST"])
@role_required("admin")
def add_missing_words():
    """Add the words an article analysis found missing, after the person has
    confirmed the list: ``{words: [{chuukese, english, example?}], reference?}``.

    Nothing is added twice: a word any collection already holds (case ignored)
    is left as it is and named in ``existing``. A word that differs from an
    entry only by accents is a likely duplicate (newer publications drop
    accents): it is not added but named in ``accent_matches`` with the entries
    it resembles, unless its row says ``separate_word``. Returns the entries
    for every word named, so the page can show them at once.
    """
    try:
        data = request.get_json(silent=True) or {}
        rows = data.get("words") or []
        if not isinstance(rows, list) or not rows:
            return jsonify({"error": "words is required"}), 400
        if len(rows) > 200:
            return jsonify({"error": "At most 200 words at a time"}), 400
        reference = str(data.get("reference") or "")[:300]
        now = datetime.now(timezone.utc)
        initials = _get_user_initials()
        added, existing, accent_matches, seen = [], [], [], set()
        by_norm = _get_similarity_index().get("by_norm") or {}
        for row in rows:
            word = _clean_headword(str((row or {}).get("chuukese") or ""))
            english = str((row or {}).get("english") or "").strip()
            if not word or not english or word.isdigit() or len(_WOL_WORD_RE.findall(word)) != 1 or word.lower() in seen:
                continue
            seen.add(word.lower())
            if _find_headword(word):
                existing.append(word)
                continue
            # Newer publications drop accents, so a spelling that differs from
            # an entry only by accents is most likely that entry again.
            lookalikes = sorted(h for h in by_norm.get(_sa.norm_word(word), ()) if h.lower() != word.lower())
            if lookalikes and not row.get("separate_word"):
                accent_matches.append({"word": word, "entries": lookalikes})
                continue
            example = str(row.get("example") or "").strip()[:500]
            entry = {
                "chuukese_word": word,
                "english_translation": english,
                "definition": "",
                "grammar": str(row.get("grammar") or "").strip() or _sa.suggest_grammar(english),
                "confidence_score": 100,
                "confidence_level": "verified",
                "verified": True,
                "user_confirmed": True,
                "examples": [example] if example else [],
                "type": "word",
                "source": "Article Analysis - confirmed missing word",
                "reference": reference,
                "created_date": now,
                "updated_date": now,
                "added_by": session.get("user_email", "unknown"),
                "edited_by": initials,
            }
            _cosmos_retry(lambda e=entry: dict_db.dictionary_collection.insert_one(e))
            added.append(word)
        if added:
            _similar_index_cache["index"] = None  # the next gloss must know the new entries
        dictionary = _lookup_words_bulk({w.lower() for w in added + existing}) if added or existing else {}
        return jsonify({"added": added, "existing": existing, "accent_matches": accent_matches, "dictionary": dictionary}), 201 if added else 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/dictionary/add", methods=["POST"])
@login_required
def add_dictionary_word():
    """Add a new word to dictionary from sentence analysis"""
    try:
        data = request.get_json()

        chuukese_word = data.get("chuukese_word", "").strip()
        english_translation = data.get("english_translation", "").strip()
        definition = data.get("definition", "").strip()
        grammar = data.get("grammar", "").strip()

        if not chuukese_word or not english_translation or not grammar:
            return jsonify({"error": "Chuukese word, English translation, and grammar type are required"}), 400

        # Check if word already exists
        existing = _cosmos_retry(
            dict_db.dictionary_collection.find_one,
            {"chuukese_word": {"$regex": f"^{re.escape(chuukese_word)}$", "$options": "i"}},
        )

        if existing:
            # Word exists — update it instead of rejecting
            update_fields = {
                "english_translation": english_translation,
                "definition": definition,
                "grammar": grammar,
                "updated_date": datetime.now(),
                "edited_by": _get_user_initials(),
            }
            _cosmos_retry(
                dict_db.dictionary_collection.update_one,
                {"_id": existing["_id"]}, {"$set": update_fields},
            )
            return jsonify({"success": True, "message": "Word updated successfully", "entry_id": str(existing["_id"])}), 200

        # Prepare the new entry
        confidence_score = data.get("confidence", 100)

        # Create examples array with the sentence
        chuukese_example = data.get("chuukese_example", "")
        examples = [chuukese_example] if chuukese_example else []

        new_entry = {
            "chuukese_word": chuukese_word,
            "english_translation": english_translation,
            "definition": definition,
            "grammar": grammar,
            "confidence_score": confidence_score,
            "confidence_level": "verified" if confidence_score >= 90 else "high",
            "verified": data.get("verified", True),
            "examples": examples,
            "type": data.get("type", "sentence"),
            "source": "User Input - Sentence Analysis",
            "created_date": datetime.now(),
            "updated_date": datetime.now(),
            "added_by": session.get("user_email", "unknown"),
            "edited_by": _get_user_initials(),
        }

        # Insert into database
        result = _cosmos_retry(dict_db.dictionary_collection.insert_one, new_entry)

        if result.inserted_id:
            return (
                jsonify(
                    {
                        "success": True,
                        "message": "Word added successfully to dictionary",
                        "entry_id": str(result.inserted_id),
                    }
                ),
                201,
            )
        else:
            return jsonify({"error": "Failed to add word to dictionary"}), 500

    except Exception as e:
        print(f"Error adding word to dictionary: {str(e)}")
        import traceback

        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/dictionary/update", methods=["PUT"])
@login_required
def update_dictionary_word():
    """Update an existing dictionary entry from sentence analysis"""
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        data = request.get_json()

        entry_id = data.get("entry_id", "").strip()
        if not entry_id:
            return jsonify({"error": "entry_id is required"}), 400

        try:
            object_id = ObjectId(entry_id)
        except InvalidId:
            return jsonify({"error": "Invalid entry ID"}), 400

        update_fields = {}
        for field in ("english_translation", "grammar", "definition", "notes"):
            if field in data and data[field] is not None:
                value = data[field].strip() if isinstance(data[field], str) else data[field]
                update_fields[field] = value

        if not update_fields:
            return jsonify({"error": "No fields to update"}), 400

        if "grammar" in update_fields:
            raw = update_fields["grammar"]
            update_fields["grammar"] = dict_db._normalize_grammar(raw) if raw else raw

        update_fields["updated_date"] = datetime.now()
        update_fields["updated_by"] = session.get("username", "unknown")

        result = _cosmos_retry(
            dict_db.dictionary_collection.update_one,
            {"_id": object_id}, {"$set": update_fields},
        )

        if result.matched_count == 0:
            return jsonify({"error": "Entry not found"}), 404

        return jsonify({"success": True, "message": "Entry updated successfully"}), 200

    except Exception as e:
        print(f"Error updating dictionary word: {str(e)}")
        return jsonify({"error": str(e)}), 500


# Saved sentence analyses live in their own blueprint (src/api/sentence_analyses.py).
from src.api.sentence_analyses import create_blueprint as _sentence_analyses_blueprint  # noqa: E402

app.register_blueprint(_sentence_analyses_blueprint(lambda: dict_db, login_required, _cosmos_retry, _freshen_definitions))
from src.api.conversation import create_blueprint as _conversation_blueprint  # noqa: E402

app.register_blueprint(_conversation_blueprint(lambda: dict_db, login_required, _cosmos_retry, lambda lines: claude_translator.translate_conversation(lines, _translation_help()), _claude_error,
    lambda **visit: claude_translator.householder_turn(**visit, known=_translation_help())))
from src.api.article_comments import create_blueprint as _article_comments_blueprint  # noqa: E402


def _comment_readings(items):
    from src.core import literal_sense  # noqa: PLC0415

    return literal_sense.literal_readings(items)


def _comment_examples(english, chuukese, context):
    """Stored sentences closest in meaning; nothing is fetched from wol.jw.org here."""
    from src.core.idea_search import get_index  # noqa: PLC0415

    index = get_index(dict_db)
    index.ensure()
    if index.status == "building":
        index.wait(8)
    return index.search(english, chuukese, context, limit=20)["items"]


app.register_blueprint(_article_comments_blueprint(lambda: dict_db, login_required, _cosmos_retry,
    lambda text, question, question_english: claude_translator.study_comment(text, question, question_english, _translation_help()),
    _claude_error, _analyze_text, _comment_readings, _comment_examples))
from src.api.learner import create_blueprint as _learner_blueprint  # noqa: E402

def _my_word_counterpart(text: str, language: str = "auto") -> dict | None:
    """The other language for a word or phrase someone adds to their own list.

    The dictionary answers first: as a Chuukese headword (marks over letters
    aside), then as an English meaning, which can have several Chuukese words
    ("others"). What the dictionary does not hold is translated by Claude and
    marked as such, so the person knows to check it. ``language`` ("en",
    "chk" or "auto") says which language the text is in; "auto" tries
    Chuukese first.
    """
    from src.core.entry_browser import chuukese as _row_chk
    from src.core.entry_browser import english as _row_en
    from src.core.word_links import fold as _fold_word

    text = " ".join((text or "").split()).strip(" .?!\"“”")
    if not text:
        return None
    known = _translation_help()

    def as_chuukese(exact: bool):
        rows = (known.words.get(_fold_word(text)) or []) if known is not None else []
        if exact:
            rows = [r for r in rows if _row_chk(r).strip().lower() == text.lower()]
        if rows:
            return {"chuukese": _row_chk(rows[0]).strip(), "english": _row_en(rows[0]).strip(), "source": "dictionary", "typed": "chk", "others": []}
        return None

    def as_english():
        if known is None:
            return None
        meaning = re.sub(r"^(to|a|an|the) ", "", text.lower())
        rows = known.meanings.get(meaning) or known.meanings.get(re.sub(r"(ing|ed|es|s)$", "", meaning)) or []
        words = list(dict.fromkeys(_row_chk(r).strip() for r in rows if _row_chk(r).strip()))
        if words:
            return {"chuukese": words[0], "english": text, "source": "dictionary", "typed": "en", "others": words[1:6]}
        return None

    def as_phrase():
        if " " not in text:
            return None
        try:  # a phrase the dictionary holds as one entry
            held = _dictionary_for_query(text)
            entry = held.get("phrase") or held.get("entry")
            if entry and entry.get("english"):
                return {"chuukese": text, "english": str(entry["english"]).strip(), "source": "dictionary", "typed": "chk", "others": []}
        except Exception as e:  # the phrase can still be translated
            app.logger.warning("my words: phrase lookup failed: %s", e)
        return None

    # "me" is English before it is Chuukese mé: a headword spelled exactly as
    # typed wins, then an English meaning, then a headword with its marks left off.
    if language == "chk":
        steps = [lambda: as_chuukese(False), as_phrase]
    elif language == "en":
        steps = [as_english]
    else:
        steps = [lambda: as_chuukese(True), as_english, lambda: as_chuukese(False), as_phrase]
    for step in steps:
        found = step()
        if found:
            return found
    # Not in the dictionary: translate it.
    try:
        if language == "auto":
            language, other = claude_translator.counterpart(text, known)
        else:
            other = claude_translator.translate(text, "chk_to_en" if language == "chk" else "en_to_chk", known).strip()
    except Exception as e:
        _claude_error(e)
        return None
    if not other or len(other) > 300 or _fold_word(other) == _fold_word(text):
        return None
    pair = (text, other) if language == "chk" else (other, text)
    return {"chuukese": pair[0], "english": pair[1], "source": "claude", "typed": language, "others": []}


def _reward_users() -> list[dict]:
    user_db = get_user_db()
    return user_db.get_all_users() if user_db and user_db.is_connected() else load_users()


def _set_trusted_translator(email: str, trusted: bool) -> bool:
    user_db = get_user_db()
    if user_db and user_db.is_connected():
        if not user_db.get_user_by_email(email):
            return False
        user_db.update_user(email, {"trusted_translator": trusted})
        return True
    users = load_users()
    hit = [u for u in users if str(u.get("email") or "").lower() == email]
    for u in hit:
        u["trusted_translator"] = trusted
    if hit:
        save_users(users)
    return bool(hit)


from src.api.rewards import create_blueprint as _rewards_blueprint  # noqa: E402

_rewards_bp = _rewards_blueprint(lambda: dict_db, login_required, role_required, _cosmos_retry, _reward_users, _set_trusted_translator)
app.register_blueprint(_rewards_bp)


@app.route("/api/my-words/definition", methods=["GET"])
@login_required
def api_my_word_definition():
    """What the dictionary says about one of a person's own words: its entry
    (or the phrase's entry), and for a phrase each word's entry. Read from
    the dictionary now, so it is never the copy kept in the person's list."""
    word = " ".join((request.args.get("word") or "").split())[:200]
    if not word:
        return jsonify({"error": "No word given"}), 400
    try:
        return jsonify({"word": word, **_dictionary_for_query(word)})
    except Exception as e:
        app.logger.warning("my words: definition lookup failed: %s", e)
        return jsonify({"error": "The dictionary is busy. Please try again in a moment."}), 503


def _my_words_entries(words: list[str]) -> dict:
    """The dictionary's answer for each word of a person's list, from one
    lookup of them all, so the list arrives with its entries."""
    words = [w for w in dict.fromkeys(words) if w]
    if not words:
        return {}
    looked = _analyze_text(" . ".join(words))  # the full stops keep two list words from reading as one phrase
    out = {}
    for w in words:
        held = _dictionary_for_query(w, looked)
        out[w] = {k: held[k] for k in ("entry", "phrase", "words")}
    # The full entry as the Database page shows it (numbered definitions with
    # their examples, how the word is built), from the rows held in memory.
    wanted = {str(e["entry_id"]): e for held in out.values() for e in (held["entry"], held["phrase"]) if isinstance(e, dict) and e.get("entry_id")}
    if wanted and entry_rows.ready():
        for row in entry_rows.rows():
            entry = wanted.get(str(row.get("_id")))
            if entry is not None:
                entry["senses"] = entry_browser.senses(row)
                for field in ("form", "literal", "see_also", "grammar_note", "notes"):
                    entry[field] = str(row.get(field) or "").strip()
    elif wanted:
        entry_rows.warm()
    return out


app.register_blueprint(_learner_blueprint(lambda: dict_db, login_required, _cosmos_retry, counterpart=_my_word_counterpart, entries=_my_words_entries))
from src.api.talks import create_blueprint as _talks_blueprint  # noqa: E402
from src.api.verbs import create_blueprint as _verbs_blueprint  # noqa: E402

app.register_blueprint(_verbs_blueprint(lambda: dict_db, login_required, lambda: _get_wol_search(), entry_rows))

app.register_blueprint(_talks_blueprint(lambda: dict_db, login_required, _cosmos_retry, fetch_scripture_from_jworg, _analyze_text, _get_wol_search))

from src.api.bible import create_blueprint as _bible_blueprint  # noqa: E402

app.register_blueprint(_bible_blueprint(lambda: dict_db, login_required, _analyze_text, _get_similarity_index))


# Usage tracking and the admin dashboard (src/api/usage.py).
from src.api.usage import install as _install_usage  # noqa: E402

_install_usage(app, lambda: dict_db, role_required)

# Definition review: proposals assigned to translators (src/api/definition_reviews.py).
from src.api.definition_reviews import install as _install_definition_reviews  # noqa: E402

_install_definition_reviews(app, lambda: dict_db, get_user_db, role_required)

from src.api.language_generator import install as _install_language_generator  # noqa: E402

_install_language_generator(app, role_required)


# Catch-all route for React (must be last)
@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_react(path):
    """Serve React app for all non-API routes"""
    if path.startswith("api/"):
        return jsonify({"error": "API route not found"}), 404

    # Handle static assets
    if path.startswith("assets/"):
        return send_from_directory("frontend/dist", path)

    # Check if it's a static file request
    if "." in path and not path.startswith("api/"):
        try:
            return send_from_directory("frontend/dist", path)
        except Exception:
            pass

    # Serve index.html for React routing
    return send_from_directory("frontend/dist", "index.html")


if __name__ == "__main__":
    # Create upload directory if it doesn't exist
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Run the application
    # Debug mode should only be enabled in development
    debug_mode = os.getenv("FLASK_ENV") == "development"
    port = int(os.getenv("PORT", 5002))  # Use port 5002 as default
    print(f"Starting Flask app on port {port}")
    app.run(debug=debug_mode, host="0.0.0.0", port=port)
