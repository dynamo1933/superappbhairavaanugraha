import os
import sys
import json
import csv
import re
import socket
import io
import base64
from datetime import datetime, timedelta, timezone

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from dotenv import load_dotenv
load_dotenv()

from flask import (
    Flask, render_template, jsonify, request, send_from_directory,
    abort, Response, redirect, url_for, flash, send_file, session
)
from sqlalchemy import text as sa_text
from flask_login import (
    LoginManager, current_user, login_required, login_user, logout_user
)
from flask_wtf.csrf import CSRFProtect, generate_csrf, CSRFError

# ==============================================================================
# BASE PATHS & DIRECTORY STRUCTURE
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

IS_VERCEL = bool(os.getenv('VERCEL') or os.getenv('AWS_LAMBDA_FUNCTION_NAME'))
IS_PRODUCTION = os.getenv('FLASK_ENV') == 'production' or os.getenv('PRODUCTION', '').lower() in ('true', '1') or IS_VERCEL

# Self-contained bundled data repositories (no machine-specific local paths)
BHAIRVA_DIR = os.environ.get('BHAIRVA_DIR', os.path.join(BASE_DIR, 'data', 'bhairva'))
INSTA_DIR = os.environ.get('INSTA_DIR', os.path.join(BASE_DIR, 'data', 'instagram_scrap'))

# Ensure runtime directories exist safely (use /tmp on Vercel read-only filesystem)
if IS_VERCEL:
    instance_dir = os.path.join('/tmp', 'instance')
    uploads_dir = os.path.join('/tmp', 'uploads')
else:
    instance_dir = os.path.join(BASE_DIR, 'instance')
    uploads_dir = os.path.join(BASE_DIR, 'uploads')

for d in (instance_dir, uploads_dir):
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as e:
        print(f"[*] Note: Could not create directory {d}: {e}", file=sys.stderr)


# Add paths for optional helper imports
if os.path.exists(BHAIRVA_DIR) and BHAIRVA_DIR not in sys.path:
    sys.path.append(BHAIRVA_DIR)
if os.path.exists(INSTA_DIR) and INSTA_DIR not in sys.path:
    sys.path.append(INSTA_DIR)

try:
    import db_helper
except Exception as e:
    db_helper = None

# ==============================================================================
# FLASK APPLICATION CREATION & CONFIGURATION
# ==============================================================================
app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, 'templates'),
    static_folder=os.path.join(BASE_DIR, 'static')
)
app.config['TEMPLATES_AUTO_RELOAD'] = not IS_PRODUCTION
app.jinja_env.auto_reload = not IS_PRODUCTION

# Secret key configuration
secret_key = os.getenv('SECRET_KEY') or os.getenv('FLASK_SECRET_KEY')
if not secret_key or secret_key.strip() in ('', 'your-secret-key-here-change-in-production', 'bhairava-anugraha-superapp-sacred-key-2026'):
    secret_key = None
    # Try reading persistent key from instance directory if available
    secret_file = os.path.join(instance_dir, '.secret_key')
    if os.path.exists(secret_file):
        try:
            with open(secret_file, 'r', encoding='utf-8') as sf:
                secret_key = sf.read().strip()
        except Exception:
            secret_key = None
    
    # If still not set, derive a deterministic project-level key so all serverless
    # worker containers (Vercel, AWS Lambda) share the identical secret and keep user
    # sessions and CSRF tokens valid across multi-instance requests
    if not secret_key:
        import hashlib
        turso_seed = os.getenv('TURSO_AUTH_TOKEN') or os.getenv('SQLALCHEMY_DATABASE_URI') or (
            "eyJhbGciOiJFZERTQSIsInR5cCI6IkpXVCJ9."
            "eyJhIjoicnciLCJpYXQiOjE3ODM3MDkwNTcsImlkIjoiMDE5ZjRkNTQtZTAwMS03OWIzLTg1YTgtYzYzODhkNzU5MjRkIiwia2lkIjoiU3FmUWRuTTltd05Obm9FdTNCbEF3MWctUmk4ZnpVd2dZM2dYZzhlUjVUZyIsInJpZCI6ImVmZTdkMzlhLTAyNjQtNDUwMy1hOGM1LWI2ZWY4YmNiYzZiNCJ9."
            "nEuEh3uEJsfdRQ43r5o5gHU1dvLoP4HIffq20trhGAC5ymjTbZSGnC9RY9quvTVAaydI3hT4fJhW8d9_XmZxBA"
        )
        secret_key = hashlib.sha256(f"bhairava_anugraha_prod_session_salt_{turso_seed}".encode('utf-8')).hexdigest()
        try:
            with open(secret_file, 'w', encoding='utf-8') as sf:
                sf.write(secret_key)
        except Exception:
            pass

app.config['SECRET_KEY'] = secret_key
app.config['UPLOAD_FOLDER'] = uploads_dir
app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['WTF_CSRF_TIME_LIMIT'] = int(os.getenv('WTF_CSRF_TIME_LIMIT', 3600 * 24 * 7))  # 7-day CSRF validity
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.jinja_env.auto_reload = True

# Production Security, Session, and Remember Cookie settings
from datetime import timedelta
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=90)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# Enforce HTTPS-only cookies when configured in environment (recommended in production HTTPS)
app.config['SESSION_COOKIE_SECURE'] = os.getenv('SESSION_COOKIE_SECURE', 'false').lower() in ('true', '1')

# Flask-Login Remember Me Cookie settings (90-day persistence)
app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=90)
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
app.config['REMEMBER_COOKIE_SECURE'] = os.getenv('SESSION_COOKIE_SECURE', 'false').lower() in ('true', '1')
app.config['REMEMBER_COOKIE_PATH'] = '/'
app.config['REMEMBER_COOKIE_NAME'] = 'remember_token'

# Support standard reverse proxies (Nginx, Cloudflare, Render, Railway, Vercel)
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# ==============================================================================
# DATABASE CONFIGURATION (STRICT TURSO CLOUD POLICY)
# Local SQLite is completely disabled. All environments (Dev, Test, Prod, Vercel)
# must communicate exclusively with the Turso cloud database.
# ==============================================================================
DEFAULT_TURSO_DATABASE_URL = "sqlite+libsql://daivanugraha-dynamo1933.aws-ap-south-1.turso.io"
DEFAULT_TURSO_AUTH_TOKEN = (
    "eyJhbGciOiJFZERTQSIsInR5cCI6IkpXVCJ9."
    "eyJhIjoicnciLCJpYXQiOjE3ODM3MDkwNTcsImlkIjoiMDE5ZjRkNTQtZTAwMS03OWIzLTg1YTgtYzYzODhkNzU5MjRkIiwia2lkIjoiU3FmUWRuTTltd05Obm9FdTNCbEF3MWctUmk4ZnpVd2dZM2dYZzhlUjVUZyIsInJpZCI6ImVmZTdkMzlhLTAyNjQtNDUwMy1hOGM1LWI2ZWY4YmNiYzZiNCJ9."
    "nEuEh3uEJsfdRQ43r5o5gHU1dvLoP4HIffq20trhGAC5ymjTbZSGnC9RY9quvTVAaydI3hT4fJhW8d9_XmZxBA"
)

# Load native Turso / LibSQL cloud driver
try:
    import turso_driver
    print("[+] Turso / LibSQL cloud database driver loaded successfully.", file=sys.stderr)
except Exception as e:
    raise RuntimeError(
        f"FATAL: Failed to load native Turso cloud driver: {e}. "
        f"Local database fallback is strictly disabled."
    ) from e

db_url = (
    os.getenv('DATABASE_URL') or 
    os.getenv('SQLALCHEMY_DATABASE_URI') or 
    os.getenv('TURSO_DATABASE_URL') or 
    DEFAULT_TURSO_DATABASE_URL
)
if db_url:
    db_url = db_url.strip().replace("\n", "").replace("\r", "")

# Normalize scheme to sqlite+libsql
if db_url.startswith("libsql://"):
    db_url = db_url.replace("libsql://", "sqlite+libsql://", 1)
elif db_url.startswith("https://"):
    db_url = db_url.replace("https://", "sqlite+libsql://", 1)

# STRICT ENFORCEMENT: Reject any local SQLite path
if "sqlite:///" in db_url and not db_url.startswith("sqlite+libsql://"):
    print(
        f"[!] WARNING: Local SQLite database URI ({db_url}) is strictly forbidden. "
        f"Enforcing Turso cloud connection.",
        file=sys.stderr
    )
    db_url = DEFAULT_TURSO_DATABASE_URL

# Ensure proper trailing slash before parameters
if "sqlite+libsql://" in db_url and "?" in db_url:
    parts = db_url.split("?", 1)
    if not parts[0].endswith("/"):
        db_url = f"{parts[0]}/?{parts[1]}"
elif db_url.startswith("sqlite+libsql://") and not db_url.endswith("/"):
    db_url = f"{db_url}/"

# Extract or resolve auth token
import urllib.parse as urlparse
turso_auth_token = os.getenv('TURSO_AUTH_TOKEN')
try:
    parsed_url = urlparse.urlparse(db_url)
    query_params = urlparse.parse_qs(parsed_url.query)
    if 'authToken' in query_params and query_params['authToken']:
        turso_auth_token = query_params['authToken'][0]
    clean_url = f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path or '/'}"
    if not clean_url.endswith('/'):
        clean_url += '/'
    clean_url += "?secure=true"
    db_url = clean_url
except Exception as e:
    print(f"[*] Note parsing Turso URI: {e}", file=sys.stderr)

if not turso_auth_token:
    turso_auth_token = DEFAULT_TURSO_AUTH_TOKEN

app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'connect_args': {'auth_token': turso_auth_token}
}
print(f"[+] Active Database: Turso Cloud ({urlparse.urlparse(db_url).netloc})", file=sys.stderr)

# ==============================================================================
# MODELS, FORMS, EXTENSIONS & BLUEPRINTS
# ==============================================================================
from models import (
    db, User, DonationPurpose, OfflineDonation, MandalaSadhanaRegistration,
    StageAccessRequest, ChatMessage, PasswordResetRequest, UserCustomMandala,
    MandalaAttempt, CharanaSubmission, SadhanaJournal, SadhanaQuery, AppNotification,
    STAGE_ID_TO_CHARANA_MANDALA, CHARANA_LABELS, LEGACY_CHARANA_MANDALA_COLUMNS,
    grant_mandala_access_and_start, unlock_next_mandala_sequentially,
    ASHTAMI_VOW_CHOICE, CHARANA_VOW_CHOICE_MAP,
)
from notifications import (
    notify_admins_charana_submitted, notify_admins_sadhana_query,
    notify_sadhaka_charana_decision, notify_sadhaka_query_reply,
    send_email_placeholder
)
from auth import (
    auth, forgot_password,
    admin_add_mandala, admin_toggle_mandala, admin_complete_mandala, admin_delete_mandala
)
from forms import (
    DonationPurposeForm, OfflineDonationForm, DonationSearchForm,
    MandalaSadhanaRegistrationForm, MandalaSadhanaSearchForm
)
from google_sheets import get_sheets_manager

db.init_app(app)
with app.app_context():
    # LibSQL DBAPI executemany returns rowcount=1 for batched multi-row UPDATE/DELETE
    db.engine.dialect.supports_sane_multi_rowcount = False
csrf = CSRFProtect(app)
csrf.exempt(forgot_password)
csrf.exempt(admin_add_mandala)
csrf.exempt(admin_toggle_mandala)
csrf.exempt(admin_complete_mandala)
csrf.exempt(admin_delete_mandala)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'auth.login'
login_manager.login_message = 'Please log in to access this sacred portal.'
login_manager.login_message_category = 'info'

def _wants_json_response():
    """Return True when the incoming request expects a JSON error payload rather than HTML."""
    accept = (request.headers.get('Accept') or '').lower()
    return (
        request.is_json
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in accept
        or request.path.startswith('/api/')
    )

@login_manager.unauthorized_handler
def handle_unauthorized():
    if _wants_json_response():
        return jsonify({
            'success': False,
            'message': 'Your session has expired. Please refresh and sign in again.'
        }), 401
    flash(login_manager.login_message, login_manager.login_message_category)
    return redirect(url_for('auth.login', next=request.url))

app.register_blueprint(auth, url_prefix='/auth')

# Convenient alias routes for admin custom mandala management
app.add_url_rule('/admin/user/<int:user_id>/add-mandala', endpoint='admin_add_mandala_alias', view_func=admin_add_mandala, methods=['POST'])
app.add_url_rule('/admin/user/<int:user_id>/toggle-mandala', endpoint='admin_toggle_mandala_alias', view_func=admin_toggle_mandala, methods=['POST'])
app.add_url_rule('/admin/user/<int:user_id>/complete-mandala', endpoint='admin_complete_mandala_alias', view_func=admin_complete_mandala, methods=['POST'])
app.add_url_rule('/admin/user/<int:user_id>/delete-mandala/<int:mandala_id>', endpoint='admin_delete_mandala_alias', view_func=admin_delete_mandala, methods=['POST'])

def initialize_database():
    """Ensure database schema is created and create default admin user if not present"""
    if IS_VERCEL:
        # Turso cloud database is persistent and already fully initialized in production.
        # Bypassing DDL inspection ensures instantaneous cold-start responses on Vercel without timeouts.
        return

    try:
        with app.app_context():
            db.create_all()

            # Ensure newly added registration columns exist in user table
            try:
                inspector = db.inspect(db.engine)
                if 'user' in inspector.get_table_names():
                    existing_cols = [c['name'] for c in inspector.get_columns('user')]
                    with db.engine.connect() as conn:
                        if 'country_code' not in existing_cols:
                            conn.execute(db.text("ALTER TABLE user ADD COLUMN country_code VARCHAR(10) DEFAULT '+91'"))
                        if 'city' not in existing_cols:
                            conn.execute(db.text("ALTER TABLE user ADD COLUMN city VARCHAR(100)"))
                        if 'state' not in existing_cols:
                            conn.execute(db.text("ALTER TABLE user ADD COLUMN state VARCHAR(100)"))
                        if 'country' not in existing_cols:
                            conn.execute(db.text("ALTER TABLE user ADD COLUMN country VARCHAR(100) DEFAULT 'India'"))
                        if 'approval_notes' not in existing_cols:
                            conn.execute(db.text("ALTER TABLE user ADD COLUMN approval_notes TEXT"))
                        conn.commit()
                if 'mandala_sadhana_registration' in inspector.get_table_names():
                    msr_cols = [c['name'] for c in inspector.get_columns('mandala_sadhana_registration')]
                    with db.engine.connect() as conn:
                        if 'user_id' not in msr_cols:
                            conn.execute(db.text("ALTER TABLE mandala_sadhana_registration ADD COLUMN user_id INTEGER"))
                        if 'charana' not in msr_cols:
                            conn.execute(db.text("ALTER TABLE mandala_sadhana_registration ADD COLUMN charana VARCHAR(50)"))
                        if 'mandala_number' not in msr_cols:
                            conn.execute(db.text("ALTER TABLE mandala_sadhana_registration ADD COLUMN mandala_number INTEGER"))
                        if 'status' not in msr_cols:
                            conn.execute(db.text("ALTER TABLE mandala_sadhana_registration ADD COLUMN status VARCHAR(20) DEFAULT 'active'"))
                        conn.commit()
            except Exception as schema_err:
                print(f"[-] Schema column migration notice: {schema_err}", file=sys.stderr)

            admin = User.query.filter_by(role='admin').first()
            if not admin:
                admin = User(
                    username='admin',
                    email='admin@daivaanughara.com',
                    full_name='Administrator',
                    role='admin',
                    is_approved=True,
                    is_active=True,
                    purpose='Administrator account for sacred system management, stage approvals, and donations.',
                    mandala_1_access=True,
                    mandala_2_access=True,
                    mandala_3_access=True,
                    rudraksha_8_mukhi_access=True,
                    rudraksha_11_mukhi_access=True,
                    rudraksha_14_mukhi_access=True,
                    pratham_charana_diksha_access=True,
                    dutiya_charana_access=True,
                    tritiya_charana_access=True,
                    devi_mandala_1_access=True,
                    devi_mandala_2_access=True,
                    devi_mandala_3_access=True
                )
                admin.set_password('admin123')
                db.session.add(admin)
                db.session.commit()
                print("[+] Admin user verified/initialized: admin / admin123")
    except Exception as e:
        print(f"[-] Database initialization notice: {e}", file=sys.stderr)

_db_initialized = False

@app.before_request
def ensure_db_initialized():
    global _db_initialized
    if not _db_initialized:
        _db_initialized = True
        initialize_database()

if not IS_VERCEL:
    try:
        initialize_database()
        _db_initialized = True
    except Exception as e:
        print(f"[-] Initial database setup notice: {e}", file=sys.stderr)

@login_manager.user_loader
def load_user(user_id):
    try:
        return User.query.get(int(user_id))
    except Exception:
        return None

@app.before_request
def update_last_active():
    try:
        if current_user.is_authenticated:
            if request.cookies.get('remember_token'):
                session.permanent = True
            now = datetime.utcnow()
            # Throttle last_active updates to once every 5 minutes to prevent redundant DB writes
            if not current_user.last_active or (now - current_user.last_active).total_seconds() > 300:
                current_user.last_active = now
                db.session.commit()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass

@app.context_processor
def inject_user():
    return dict(user=current_user, current_user=current_user)


@app.context_processor
def inject_csrf_token():
    return dict(csrf_token=generate_csrf)


@app.context_processor
def inject_next_ashtami():
    return dict(next_ashtami_data=get_next_kalashtami())

@app.context_processor
def inject_admin_notifications():
    unread_chat = 0
    pending_users = 0
    pending_requests = 0
    unread_user_chat = 0
    pending_password_resets = 0
    pending_charana_submissions = 0
    unread_sadhana_queries = 0
    unread_admin_notifications = 0
    unread_user_notifications = 0
    if current_user.is_authenticated:
        try:
            if current_user.is_admin():
                row = db.session.execute(sa_text(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM chat_message WHERE is_from_admin = 0 AND is_read = 0),
                        (SELECT COUNT(*) FROM "user" WHERE is_approved = 0 AND is_active = 1 AND role = 'user'),
                        (SELECT COUNT(*) FROM stage_access_request WHERE status = 'pending'),
                        (SELECT COUNT(*) FROM password_reset_request WHERE status = 'pending'),
                        (SELECT COUNT(*) FROM charana_submission WHERE status = 'pending'),
                        (SELECT COUNT(*) FROM sadhana_query WHERE is_read_by_admin = 0),
                        (SELECT COUNT(*) FROM app_notification WHERE recipient_role = 'admin' AND is_read = 0)
                    """
                )).fetchone()
                if row:
                    (
                        unread_chat,
                        pending_users,
                        pending_requests,
                        pending_password_resets,
                        pending_charana_submissions,
                        unread_sadhana_queries,
                        unread_admin_notifications,
                    ) = [int(v or 0) for v in row]
            else:
                row = db.session.execute(
                    sa_text(
                        """
                        SELECT
                            (SELECT COUNT(*) FROM chat_message WHERE recipient_id = :uid AND is_from_admin = 1 AND is_read = 0),
                            (SELECT COUNT(*) FROM app_notification WHERE recipient_role = 'user' AND recipient_id = :uid AND is_read = 0)
                        """
                    ),
                    {'uid': current_user.id}
                ).fetchone()
                if row:
                    unread_user_chat = int(row[0] or 0)
                    unread_user_notifications = int(row[1] or 0)
        except Exception:
            pass
    return dict(
        unread_chat_count=unread_chat,
        unread_user_chat_count=unread_user_chat,
        pending_users_count=pending_users,
        pending_stage_requests=pending_requests,
        pending_password_resets_count=pending_password_resets,
        pending_charana_submissions_count=pending_charana_submissions,
        unread_sadhana_queries_count=unread_sadhana_queries,
        unread_admin_notifications_count=unread_admin_notifications,
        unread_user_notifications_count=unread_user_notifications,
    )

# ==============================================================================
# INSTAGRAM_SCRAP LOGIC & CACHING (BHAIRAV LOKA CODEX)
# ==============================================================================
POSTS_FILE = os.path.join(INSTA_DIR, 'posts_metadata.json')
IMAGES_DIR = os.path.join(INSTA_DIR, 'scraped_images')

def extract_title_and_clean_caption(caption):
    if not caption:
        return "Untitled Darshan", ""
    lines = [line.strip() for line in caption.splitlines() if line.strip()]
    if not lines:
        return "Untitled Darshan", ""
    first_line = re.sub(r'^[•\-\*~#]+\s*', '', lines[0]).strip()
    if (len(first_line) < 3 or first_line.startswith('#')) and len(lines) > 1:
        first_line = lines[1]
    title = first_line[:77] + "..." if len(first_line) > 80 else first_line
    return title, caption

def extract_hashtags(caption):
    return re.findall(r'#(\w+)', caption) if caption else []

def format_timestamp(iso_str):
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%B %d, %Y")
    except Exception:
        return iso_str[:10] if len(iso_str) >= 10 else iso_str

def load_filtered_posts():
    if not os.path.exists(POSTS_FILE):
        return []
    with open(POSTS_FILE, 'r', encoding='utf-8') as f:
        data = json.load(f)
    filtered = []
    for item in data:
        caption = item.get('caption', '') or ''
        is_video = item.get('is_video', False)
        if len(caption) > 100 and not is_video:
            title, clean_cap = extract_title_and_clean_caption(caption)
            tags = extract_hashtags(caption)
            filtered.append({
                "id": item.get('id', ''),
                "shortcode": item.get('shortcode', ''),
                "title": title,
                "caption": clean_cap,
                "caption_length": len(clean_cap),
                "word_count": len(clean_cap.split()),
                "date": format_timestamp(item.get('timestamp', '')),
                "raw_timestamp": item.get('timestamp', ''),
                "likes": item.get('likes', 0),
                "comments": item.get('comments', 0),
                "image_filename": item.get('image_filename', ''),
                "hashtags": tags
            })
    filtered.sort(key=lambda x: x['raw_timestamp'] or '', reverse=True)
    results = filtered[:150]
    for idx, p in enumerate(results, start=1):
        p['index'] = idx
        p['post_id'] = p['id']
    return results

CACHED_POSTS = load_filtered_posts()

def get_summary_stats():
    total = len(CACHED_POSTS)
    if total == 0:
        return {"total": 0, "total_likes": 0, "total_words": 0, "top_tags": []}
    total_likes = sum(p['likes'] for p in CACHED_POSTS)
    total_comments = sum(p['comments'] for p in CACHED_POSTS)
    total_words = sum(p['word_count'] for p in CACHED_POSTS)
    avg_length = round(sum(p['caption_length'] for p in CACHED_POSTS) / total)
    tag_counts = {}
    for p in CACHED_POSTS:
        for t in p['hashtags']:
            tl = t.lower()
            tag_counts[tl] = tag_counts.get(tl, 0) + 1
    top_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:12]
    return {
        "total": total,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "total_words": total_words,
        "avg_length": avg_length,
        "top_tags": [{"tag": t[0], "count": t[1]} for t in top_tags]
    }

# ==============================================================================
# ASHTAMI SACRED TIMINGS & API (LOADED FROM kalashtami_2027_2029_v1.csv)
# ==============================================================================
IST_TZ = timezone(timedelta(hours=5, minutes=30))
KALASHTAMI_CSV_PATH = os.path.join(BASE_DIR, 'data', 'kalashtami_2027_2029_v1.csv')


def _format_ist_time_label(dt):
    """Format a timezone-aware IST datetime like 'Dec 30, 12:37 PM' cleanly across OSes."""
    hour = dt.strftime('%I').lstrip('0') or '12'
    return f"{dt.strftime('%b %d')}, {hour}:{dt.strftime('%M %p')}"


def _load_kalashtami_dates(csv_path=KALASHTAMI_CSV_PATH):
    """Load canonical Krishna Paksha Ashtami (Kalashtami) timings in IST from CSV."""
    entries = []
    if not os.path.exists(csv_path):
        return entries

    with open(csv_path, 'r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            begin_raw = (row.get('Ashtami_Begins_IST') or '').strip()
            end_raw = (row.get('Ashtami_Ends_IST') or '').strip()
            date_raw = (row.get('Kalashtami_Date') or '').strip()
            if not begin_raw or not end_raw or not date_raw:
                continue
            start_dt = datetime.strptime(begin_raw, '%Y-%m-%d %H:%M').replace(tzinfo=IST_TZ)
            end_dt = datetime.strptime(end_raw, '%Y-%m-%d %H:%M').replace(tzinfo=IST_TZ)
            notes = (row.get('Notes') or '').strip()
            title = (
                'Kaal Bhairav Jayanti · Krishna Paksha Ashtami'
                if 'jayanti' in notes.lower()
                else 'Krishna Paksha Ashtami'
            )
            entries.append({
                'date': date_raw,
                'weekday': (row.get('Weekday') or '').strip(),
                'start_time': start_dt.strftime('%H:%M'),
                'end_time': end_dt.strftime('%Y-%m-%d %H:%M'),
                'start_iso': start_dt.isoformat(),
                'end_iso': end_dt.isoformat(),
                'display_ist': f"{_format_ist_time_label(start_dt)} – {_format_ist_time_label(end_dt)} IST",
                'title': title,
                'notes': notes,
                'description': notes or 'Krishna Paksha Ashtami — Sacred Gateway of Kaal Bhairava',
            })
    return entries


ASHTAMI_DATES = _load_kalashtami_dates()


def get_next_kalashtami(now_ref=None):
    """Return the active or next upcoming Krishna Paksha Ashtami entry from the CSV dataset."""
    if now_ref is None:
        ref_ist = datetime.now(IST_TZ)
    elif now_ref.tzinfo is None:
        ref_ist = now_ref.replace(tzinfo=IST_TZ)
    else:
        ref_ist = now_ref.astimezone(IST_TZ)

    for entry in ASHTAMI_DATES:
        try:
            end_dt = datetime.fromisoformat(entry['end_iso'])
            if end_dt > ref_ist:
                return dict(entry)
        except Exception:
            continue

    if ASHTAMI_DATES:
        return dict(ASHTAMI_DATES[-1])
    return {
        'date': '2026-12-30',
        'weekday': 'Wednesday',
        'start_time': '12:37',
        'end_time': '2026-12-31 12:33',
        'start_iso': '2026-12-30T12:37:00+05:30',
        'end_iso': '2026-12-31T12:33:00+05:30',
        'display_ist': 'Dec 30, 12:37 PM – Dec 31, 12:33 PM IST',
        'title': 'Krishna Paksha Ashtami',
        'notes': '',
        'description': 'Krishna Paksha Ashtami — Sacred Gateway of Kaal Bhairava',
    }

# ==============================================================================
# CORE WEB ROUTES & PORTALS
# ==============================================================================
@app.route('/', endpoint='index')
@app.route('/home', endpoint='home')
def index():
    """Main Landing Sanctuary in Bhairva Dark-Gold Theme"""
    return render_template('index.html', active_page='home', page_title='Bhairava Anugraha · Super App')

@app.route('/jnana-samvada')
def jnana_samvada_page():
    """Jnāna Samvāda Codex Page (Bhairava QnA Codex)"""
    return render_template('qna.html', active_page='jnana_samvada', page_title='Jnāna Samvāda Codex')

@app.route('/qna')
def qna_redirect():
    return redirect('/jnana-samvada', code=302)

@app.route('/bhairav-loka')
def bhairav_loka_page():
    """Redirect deprecated Bhairav Loka route to Sādhana Paddhati"""
    return redirect(url_for('sadhana_paddhati_page'), code=302)

CHARANA_ORDER = ['purva', 'pratham', 'rudraksha_8', 'rudraksha_11', 'dutiya', 'rudraksha_14', 'tritiya']

CHARANA_PADDHATI_META = {
    'purva': {
        'title': 'Purva Charan',
        'sadhana_type': 'Purva Charaṇa',
        'icon': 'ॐ',
        'phase': 'Phase I · Purva Charan',
        'summary': 'Foundational purification through Asana Siddhi, Prana stillness, and daily Batuka Bhairava Japa across 3 Mandalas (48 days each).',
        'guidelines': [
            'Establish a steady seat (Asana) and consistent Sandhya practice window daily.',
            'Take the Sacred Mandala Vow before commencing each 48-day Mandala cycle.',
            'Maintain Satvik discipline, Brahmacharya, and daily Japa count without interruption.'
        ],
        'mantra': '|| ॐ बटुक भैरवाय नमः ||'
    },
    'pratham': {
        'title': 'Pratham Charana Diksha',
        'sadhana_type': 'Prathama Charaṇa',
        'icon': '🙏',
        'phase': 'Phase II · Pratham Charana Diksha',
        'summary': 'Formal lineage transmission with Guru Sankalpa, Anusthana Sthirata, and foundational Rudraksha Diksha preparation.',
        'guidelines': [
            'Observe Mauna (silence) and dedicated Guru Paduka contemplation prior to Japa.',
            'Follow Guruji’s specific subsequent Sadhana Paddhati instructions communicated upon Purva Charan approval.',
            'Complete 3 Mandalas of 48 days each before submitting Pratham Charana for review.'
        ],
        'mantra': '|| ॐ ह्रीं बटुकाय आपदुद्धारणाय कुरु कुरु बटुकाय ह्रीं ॐ ||'
    },
    'rudraksha_8': {
        'title': '8 Mukhi Rudraksha Diksha',
        'sadhana_type': 'Rudrākṣa Anugraha Sādhana',
        'icon': '📿',
        'phase': 'Phase II · Ashta Murti Bhairava',
        'summary': 'Obstacle dissolution and grounding under Lord Ganesha and the Ashta Murti Bhairava current.',
        'guidelines': [
            'Perform Prana Pratisthana & sacred consecration of the 8 Mukhi Rudraksha as guided.',
            'Anchor root and navel energy through steady breath retention and Ashta Murti invocation.',
            'Record observations and experiences across all 3 Mandalas.'
        ],
        'mantra': '|| ॐ हुं नमः · अष्टमूर्ति भैरवाय नमः ||'
    },
    'rudraksha_11': {
        'title': '11 Mukhi Rudraksha Diksha',
        'sadhana_type': 'Rudrākṣa Anugraha Sādhana',
        'icon': '⚡',
        'phase': 'Phase II · Ekadasha Rudra Armor',
        'summary': 'Awakening fearlessness, pranic fortification, and the ten-directional protective shield of the Eleven Rudras.',
        'guidelines': [
            'Consecrate and wear/worship the 11 Mukhi Rudraksha with unbroken Sankalpa.',
            'Cultivate fearlessness and sensory restraint during the 48-day cycles.',
            'Raise contextual queries immediately if intense pranic shifts occur.'
        ],
        'mantra': '|| ॐ ह्रीं हुं नमः · एकादश रुद्राय नमः ||'
    },
    'dutiya': {
        'title': 'Dutiya Charana',
        'sadhana_type': 'Dvitīya Charaṇa',
        'icon': '🌙',
        'phase': 'Phase III · Deep Antar-Sadhana',
        'summary': 'Transition from external ritual to inner Mouna, Madhyama/Pashyanti contemplation, and Spanda realization in the heart cave.',
        'guidelines': [
            'Practice extended daily Mauna and internal Ajapa-Japa awareness.',
            'Shift focus from mechanical counting to subtle heart-space resonance.',
            'Journal subtle inner shifts before submitting Dutiya Charana completion.'
        ],
        'mantra': '|| ॐ भैरवाय च विद्महे कालकालाय धीमहि ||'
    },
    'rudraksha_14': {
        'title': '14 Mukhi Rudraksha Diksha',
        'sadhana_type': 'Rudrākṣa Anugraha Sādhana',
        'icon': '💎',
        'phase': 'Phase III · Deva Mani Gateway',
        'summary': 'Ajna Chakra awakening, subtle Drishti, and direct intuitive witness consciousness through the Deva Mani Rudraksha.',
        'guidelines': [
            'Center awareness calmly at the Bhrumadhya (third-eye center) without strain.',
            'Preserve strict mental purity and solitude during meditation sessions.',
            'Complete all 3 Mandalas before entering Tritiya Charana review.'
        ],
        'mantra': '|| ॐ नमः शिवाय · देवमणि रूपाय भैरवाय नमः ||'
    },
    'tritiya': {
        'title': 'Tritiya Charana',
        'sadhana_type': 'Tṛtīya Charaṇa',
        'icon': '⭐',
        'phase': 'Phase III · Sahaja Samadhi & Supreme Union',
        'summary': 'Non-dual Drishti and spontaneous Sahaja awareness where every breath and action becomes a living offering to Bhairava.',
        'guidelines': [
            'Abide in effortless witness consciousness throughout daily duties.',
            'Hold total surrender to Guru Bhairava and Maa Kamakhya.',
            'Submit your culminating Tritiya Charana realization dossier to Guruji.'
        ],
        'mantra': '|| सर्वं भैरव स्वरूपम् · ॐ भैरवाय नमः ||'
    }
}

def _resolve_stage_to_charana_mandala(stage_id):
    """Map numeric stage_id (1..9, 42..93, or custom > 1000) to (charana, mandala_number, custom_mandala)."""
    if stage_id > 1000:
        cm = UserCustomMandala.query.get(stage_id - 1000)
        if cm:
            return cm.charana, cm.mandala_number, cm
        return None, None, None
    pair = STAGE_ID_TO_CHARANA_MANDALA.get(stage_id)
    if pair:
        return pair[0], pair[1], None
    return None, None, None


def _sync_legacy_user_mandala_state(user, charana, mandala_number, started_at=None, completed_at=None, clear_completed=False):
    """Keep legacy User columns and UserCustomMandala rows synchronized with MandalaAttempt actions."""
    charana = (charana or 'purva').lower().strip()
    fields = LEGACY_CHARANA_MANDALA_COLUMNS.get((charana, mandala_number))
    if fields:
        _, start_col, comp_col = fields
        if started_at is not None:
            setattr(user, start_col, started_at)
        if clear_completed:
            setattr(user, comp_col, None)
        elif completed_at is not None:
            setattr(user, comp_col, completed_at)

    custom_m = UserCustomMandala.query.filter_by(user_id=user.id, charana=charana, mandala_number=mandala_number).first()
    if custom_m:
        if started_at is not None:
            custom_m.started_at = started_at
        if clear_completed:
            custom_m.is_completed = False
            custom_m.completed_at = None
        elif completed_at is not None:
            custom_m.is_completed = True
            custom_m.completed_at = completed_at
    user.clear_journey_cache()


def _get_or_create_active_attempt(user, charana, mandala_number, started_at=None, vow_id=None):
    """Return current in_progress MandalaAttempt or create one preserving attempt_number sequence."""
    charana = (charana or 'purva').lower().strip()
    active = MandalaAttempt.query.filter_by(
        user_id=user.id, charana=charana, mandala_number=mandala_number, status='in_progress'
    ).order_by(MandalaAttempt.id.desc()).first()
    if active:
        if vow_id and not active.vow_id:
            active.vow_id = vow_id
        return active

    last_att = MandalaAttempt.query.filter_by(
        user_id=user.id, charana=charana, mandala_number=mandala_number
    ).order_by(MandalaAttempt.attempt_number.desc(), MandalaAttempt.id.desc()).first()
    next_num = (last_att.attempt_number + 1) if last_att else 1

    # Preserve existing legacy start date if this is the very first attempt row
    if started_at is None and not last_att:
        mandalas = user.get_charana_mandalas(charana)
        m_info = next((m for m in mandalas if m['mandala_number'] == mandala_number), None)
        if m_info and m_info.get('started_at'):
            started_at = m_info['started_at']

    att = MandalaAttempt(
        user_id=user.id,
        charana=charana,
        mandala_number=mandala_number,
        attempt_number=next_num,
        vow_id=vow_id,
        status='in_progress',
        started_at=started_at or datetime.utcnow()
    )
    db.session.add(att)
    db.session.flush()
    return att


@app.route('/sadhana-paddhati', endpoint='sadhana_paddhati_page')
@app.route('/padati', endpoint='padati')
def sadhana_paddhati_page():
    """Sādhana Paddhati & Spiritual Journey Workflow - Connected to Backend"""
    try:
        active_view = request.args.get('view', 'bhairava')
        stage_id = request.args.get('stage', None)
        
        is_auth = current_user.is_authenticated if current_user else False
        is_admin = is_auth and current_user.is_admin()
        
        target_user = current_user if is_auth else None
        selected_user_id = request.args.get('user_id', type=int)
        if is_admin and selected_user_id:
            found_target = User.query.get(selected_user_id)
            if found_target:
                target_user = found_target

        u_for_data = target_user or current_user
        all_seekers = []
        if is_admin:
            all_seekers = User.query.filter(User.role != 'admin').order_by(User.full_name.asc(), User.username.asc()).all()

        charana_states = {}
        incomplete_mandala_logs = []
        completed_mandala_logs = []
        user_vows = []
        guruji_decisions = []
        sadhana_queries = []

        stage_access_lookup = {}
        stage_completed_lookup = {}
        subject_is_admin = False
        target_active_charana = None

        # Get Charana mandalas & completion states for all 7 stages (preloaded in 4 queries total)
        if u_for_data and u_for_data.is_authenticated:
            subject_is_admin = u_for_data.is_admin()
            if not subject_is_admin:
                target_active_charana = u_for_data.get_current_charana()
            preloaded = u_for_data.preload_journey_data()
            mandalas_map = {c_key: u_for_data.get_charana_mandalas(c_key) for c_key in CHARANA_ORDER}
            for m_list in mandalas_map.values():
                for m_item in m_list:
                    stage_access_lookup[m_item['stage_id']] = bool(m_item.get('is_accessible'))
                    stage_completed_lookup[m_item['stage_id']] = bool(m_item.get('is_completed'))

            purva_mandalas = mandalas_map['purva']
            pratham_mandalas = mandalas_map['pratham']
            rudraksha_8_mandalas = mandalas_map['rudraksha_8']
            rudraksha_11_mandalas = mandalas_map['rudraksha_11']
            dutiya_mandalas = mandalas_map['dutiya']
            rudraksha_14_mandalas = mandalas_map['rudraksha_14']
            tritiya_mandalas = mandalas_map['tritiya']

            purva_completed = u_for_data.is_charana_completed('purva')
            pratham_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('pratham')
            pratham_completed = u_for_data.is_charana_completed('pratham')
            rudraksha_8_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('rudraksha_8')
            rudraksha_8_completed = u_for_data.is_charana_completed('rudraksha_8')
            rudraksha_11_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('rudraksha_11')
            rudraksha_11_completed = u_for_data.is_charana_completed('rudraksha_11')
            dutiya_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('dutiya')
            dutiya_completed = u_for_data.is_charana_completed('dutiya')
            rudraksha_14_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('rudraksha_14')
            rudraksha_14_completed = u_for_data.is_charana_completed('rudraksha_14')
            tritiya_unlocked = subject_is_admin or u_for_data.is_charana_unlocked('tritiya')
            tritiya_completed = u_for_data.is_charana_completed('tritiya')

            unlocked_map = {
                'purva': True,
                'pratham': pratham_unlocked,
                'rudraksha_8': rudraksha_8_unlocked,
                'rudraksha_11': rudraksha_11_unlocked,
                'dutiya': dutiya_unlocked,
                'rudraksha_14': rudraksha_14_unlocked,
                'tritiya': tritiya_unlocked,
            }

            for c_key in CHARANA_ORDER:
                m_list = mandalas_map[c_key]
                c_unlocked = unlocked_map[c_key]
                c_mandalas_done = (len(m_list) >= 3) and all(m.get('is_completed') for m in m_list)
                c_approved = u_for_data.is_charana_approved(c_key)
                c_sub = u_for_data.get_charana_submission(c_key)
                can_submit = (
                    c_unlocked
                    and c_mandalas_done
                    and not c_approved
                    and (not c_sub or c_sub.status in ('revision_requested', 'rejected'))
                )
                charana_states[c_key] = {
                    'key': c_key,
                    'meta': CHARANA_PADDHATI_META[c_key],
                    'unlocked': c_unlocked,
                    'mandalas_completed': c_mandalas_done,
                    'completed': c_approved or subject_is_admin,
                    'approved': c_approved,
                    'submission': c_sub.to_dict() if c_sub else None,
                    'can_submit': can_submit,
                }

            try:
                all_attempts = preloaded['attempts']
                incomplete_mandala_logs = [
                    a.to_dict() for a in sorted(
                        [x for x in all_attempts if x.status == 'incomplete'],
                        key=lambda a: (a.ended_at or datetime.min, a.id or 0),
                        reverse=True,
                    )
                ]
                completed_mandala_logs = [
                    a.to_dict() for a in sorted(
                        [x for x in all_attempts if x.status == 'completed'],
                        key=lambda a: (a.ended_at or datetime.min, a.id or 0),
                        reverse=True,
                    )
                ]
                user_vows = [v.to_dict() for v in preloaded['vows']]
                guruji_decisions = [
                    s.to_dict() for s in sorted(
                        preloaded['submissions'],
                        key=lambda s: (s.submitted_at or datetime.min, s.id or 0),
                        reverse=True,
                    )
                ]
                sadhana_queries = [
                    q.to_dict() for q in SadhanaQuery.query.filter_by(
                        user_id=u_for_data.id
                    ).order_by(SadhanaQuery.created_at.desc()).all()
                ]
            except Exception:
                pass
        else:
            # Default unauthenticated preview: allows exploration of all sacred milestones
            dummy_user = User()
            purva_mandalas = dummy_user.get_charana_mandalas('purva')
            pratham_mandalas = dummy_user.get_charana_mandalas('pratham')
            rudraksha_8_mandalas = dummy_user.get_charana_mandalas('rudraksha_8')
            rudraksha_11_mandalas = dummy_user.get_charana_mandalas('rudraksha_11')
            dutiya_mandalas = dummy_user.get_charana_mandalas('dutiya')
            rudraksha_14_mandalas = dummy_user.get_charana_mandalas('rudraksha_14')
            tritiya_mandalas = dummy_user.get_charana_mandalas('tritiya')

            purva_completed = False
            pratham_unlocked = True
            pratham_completed = False
            rudraksha_8_unlocked = True
            rudraksha_8_completed = False
            rudraksha_11_unlocked = True
            rudraksha_11_completed = False
            dutiya_unlocked = True
            dutiya_completed = False
            rudraksha_14_unlocked = True
            rudraksha_14_completed = False
            tritiya_unlocked = True
            tritiya_completed = False

            for c_key in CHARANA_ORDER:
                charana_states[c_key] = {
                    'key': c_key,
                    'meta': CHARANA_PADDHATI_META[c_key],
                    'unlocked': True,
                    'mandalas_completed': False,
                    'completed': False,
                    'approved': False,
                    'submission': None,
                    'can_submit': False,
                }

        context = {
            'active_page': 'sadhana',
            'active_view': active_view,
            'stage_id': stage_id,
            'page_title': 'Sādhana Paddhati · Purva Charan & Mahasadhana Flow',
            'is_auth': is_auth,
            'is_admin': is_admin,
            'target_user': target_user,
            'target_active_charana': target_active_charana,
            'selected_user_id': selected_user_id,
            'all_seekers': all_seekers,
            'purva_mandalas': purva_mandalas,
            'pratham_mandalas': pratham_mandalas,
            'rudraksha_8_mandalas': rudraksha_8_mandalas,
            'rudraksha_11_mandalas': rudraksha_11_mandalas,
            'dutiya_mandalas': dutiya_mandalas,
            'rudraksha_14_mandalas': rudraksha_14_mandalas,
            'tritiya_mandalas': tritiya_mandalas,
            'purva_completed': purva_completed,
            'pratham_unlocked': pratham_unlocked,
            'pratham_completed': pratham_completed,
            'rudraksha_8_unlocked': rudraksha_8_unlocked,
            'rudraksha_8_completed': rudraksha_8_completed,
            'rudraksha_11_unlocked': rudraksha_11_unlocked,
            'rudraksha_11_completed': rudraksha_11_completed,
            'dutiya_unlocked': dutiya_unlocked,
            'dutiya_completed': dutiya_completed,
            'rudraksha_14_unlocked': rudraksha_14_unlocked,
            'rudraksha_14_completed': rudraksha_14_completed,
            'tritiya_unlocked': tritiya_unlocked,
            'tritiya_completed': tritiya_completed,
            'charana_states': charana_states,
            'charana_order': CHARANA_ORDER,
            'charana_paddhati_meta': CHARANA_PADDHATI_META,
            'incomplete_mandala_logs': incomplete_mandala_logs,
            'completed_mandala_logs': completed_mandala_logs,
            'user_vows': user_vows,
            'guruji_decisions': guruji_decisions,
            'sadhana_queries': sadhana_queries,
            # State for selected devotee (or current user)
            'acc_1': stage_access_lookup.get(1, False) if is_auth else True,
            'acc_2': stage_access_lookup.get(2, False) if is_auth else False,
            'acc_3': stage_access_lookup.get(3, False) if is_auth else False,
            'acc_4': stage_access_lookup.get(4, False) if is_auth else False,
            'acc_5': stage_access_lookup.get(5, False) if is_auth else False,
            'acc_6': stage_access_lookup.get(6, False) if is_auth else False,
            'acc_7': stage_access_lookup.get(7, False) if is_auth else False,
            'acc_8': stage_access_lookup.get(8, False) if is_auth else False,
            'acc_9': stage_access_lookup.get(9, False) if is_auth else False,
            # Devi Mandala 1 is accessible by default; Devi 2 & 3 require admin access
            'acc_d1': True if not is_auth else (subject_is_admin or bool(u_for_data.has_devi_mandala_access(1))),
            'acc_d2': subject_is_admin or (bool(u_for_data and u_for_data.is_authenticated and u_for_data.has_devi_mandala_access(2))),
            'acc_d3': subject_is_admin or (bool(u_for_data and u_for_data.is_authenticated and u_for_data.has_devi_mandala_access(3))),
            'comp_1': stage_completed_lookup.get(1, False),
            'comp_2': stage_completed_lookup.get(2, False),
            'comp_3': stage_completed_lookup.get(3, False),
            'comp_4': stage_completed_lookup.get(4, False),
            'comp_5': stage_completed_lookup.get(5, False),
            'comp_6': stage_completed_lookup.get(6, False),
            'comp_7': stage_completed_lookup.get(7, False),
            'comp_8': stage_completed_lookup.get(8, False),
            'comp_9': stage_completed_lookup.get(9, False),
        }
        return render_template('sadhana_paddhati.html', **context)
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        try:
            with open(r'C:\Users\dynam\Desktop\superappbhairavaanugraha\error_dump.txt', 'w', encoding='utf-8') as f:
                f.write(tb)
        except Exception:
            pass
        raise

@app.route('/devi')
@app.route('/devi-padathi')
def devi_padathi_redirect():
    """Convenience redirect to Devi section on sadhana-paddhati page"""
    return redirect('/sadhana-paddhati?view=devi#devi-section')

@app.route('/vishesh-sadhana')
def vishesh_sadhana_page():
    """Vishesh Sadhana page with Sacred Dark-Gold Temple Codex layout"""
    return render_template('vishesh_sadhana.html', active_page='vishesh_sadhana', page_title='Vishesh Sādhana - Bhairava Anugraha')

@app.route('/documents')
def documents_page():
    """Serves sacred PDF documentation or documents download"""
    pdf_filename = 'Kāmākhyā–Bhairava.pdf'
    pdf_path = os.path.join(BASE_DIR, 'static', pdf_filename)
    if os.path.exists(pdf_path):
        return send_from_directory(os.path.join(BASE_DIR, 'static'), pdf_filename)
    return redirect('/static/Kāmākhyā–Bhairava.pdf')

@app.route('/ashtami')
def ashtami_page():
    """Ashtami Lunar Gateways & Timings"""
    return render_template('ashtami.html', active_page='ashtami', page_title='Ashtami Sacred Gateways')

@app.route('/guru-bhairava')
def guru_bhairava():
    """Guru Bhairava (Lord Dattatreya) page with Sacred Dark-Gold Temple Codex layout"""
    return render_template('guru_bhairava.html', active_page='guru_bhairava', page_title='Guru Bhairava - Bhairava Anugraha')

@app.route('/prana-pratisthana')
def prana_pratisthana():
    """Prāṇa Pratiṣṭhāna sacred consecration guide with Sacred Dark-Gold Temple Codex layout"""
    return render_template('prana_pratisthana.html', active_page='prana_pratisthana', page_title='Prāṇa Pratiṣṭhāna - Bhairava Anugraha')

@app.route('/about')
def about():
    return render_template('about.html', page_title='About - Bhairava Anugraha')

@app.route('/youtube')
def youtube():
    return render_template('youtube.html', page_title='YouTube - Bhairava Anugraha')

@app.route('/flow-ppt')
@app.route('/presentation')
def flow_presentation():
    """Serves the interactive Flow Presentation HTML deck"""
    return send_file(os.path.join(BASE_DIR, 'Flow_Presentation.html'))

@app.route('/download-ppt')
@app.route('/Bhairava_Anugraha_Flow_Presentation.pptx')
def download_presentation_pptx():
    """Direct download for the 16:9 widescreen PowerPoint presentation"""
    pptx_path = os.path.join(BASE_DIR, 'Bhairava_Anugraha_Flow_Presentation.pptx')
    if not os.path.exists(pptx_path):
        try:
            from generate_flow_ppt import build_presentation
            build_presentation()
        except Exception:
            pass
    if os.path.exists(pptx_path):
        return send_file(pptx_path, as_attachment=True, download_name='Bhairava_Anugraha_Flow_Presentation.pptx')
    return "Presentation deck file not available.", 404

# ==============================================================================
# STAGE PROGRESSION & ACCESS CONTROL
# ==============================================================================
@app.route('/stage/<int:stage_num>')
@login_required
def stage_page(stage_num):
    """Individual stage portal with Sacred Dark-Gold Temple Codex layout and admin access enforcement"""
    resolved_charana, resolved_m_num, custom_m = _resolve_stage_to_charana_mandala(stage_num)
    if not resolved_charana:
        flash('Invalid stage identifier.', 'error')
        return redirect(url_for('sadhana_paddhati_page'))

    # Enforce access checks across all stages (1-9 & dynamic/custom mandalas)
    if stage_num <= 9:
        if not (current_user.is_admin() or current_user.has_mandala_access(stage_num)):
            flash('You do not have access to this sacred stage yet. Please complete previous mandalas or submit an access request to the administrator.', 'warning')
            return redirect(url_for('sadhana_paddhati_page'))
    else:
        mandalas = current_user.get_charana_mandalas(resolved_charana)
        m_item = next((m for m in mandalas if m['mandala_number'] == resolved_m_num), None)
        if not current_user.is_admin() and (not current_user.is_charana_unlocked(resolved_charana) or not m_item or not m_item.get('is_accessible')):
            flash('You do not have access to this Mandala yet. Please complete previous mandalas or await Guruji approval.', 'warning')
            return redirect(url_for('sadhana_paddhati_page'))

    stage_info = None
    try:
        stage_info = current_user.get_stage_info(stage_num) if stage_num <= 9 else None
    except Exception:
        stage_info = None

    mandalas_list = current_user.get_charana_mandalas(resolved_charana)
    mandala_ctx = next((m for m in mandalas_list if m['mandala_number'] == resolved_m_num), None)
    paddhati_meta = CHARANA_PADDHATI_META.get(resolved_charana, CHARANA_PADDHATI_META['purva'])
    charana_sub = current_user.get_charana_submission(resolved_charana)
    mandala_incomplete_logs = [
        a.to_dict() for a in MandalaAttempt.query.filter_by(
            user_id=current_user.id, charana=resolved_charana, mandala_number=resolved_m_num, status='incomplete'
        ).order_by(MandalaAttempt.ended_at.desc(), MandalaAttempt.id.desc()).all()
    ]
    mandala_queries = [
        q.to_dict() for q in SadhanaQuery.query.filter_by(
            user_id=current_user.id, charana=resolved_charana, mandala_number=resolved_m_num
        ).order_by(SadhanaQuery.created_at.desc()).all()
    ]

    stage_data = {
        1: {'name': 'Mandala 1', 'phase': 'Purva Charan', 'description': 'The first sacred mandala of your spiritual journey.', 'icon': 'ॐ', 'type': 'mandala'},
        2: {'name': 'Mandala 2', 'phase': 'Purva Charan', 'description': 'The second sacred mandala, deepening your practice.', 'icon': '✦', 'type': 'mandala'},
        3: {'name': 'Mandala 3', 'phase': 'Purva Charan', 'description': 'The third sacred mandala, completing the foundational purification.', 'icon': '🔱', 'type': 'mandala'},
        4: {'name': '8 Mukhi Rudraksha', 'phase': 'Rudraksha Diksha', 'description': 'Sacred 8 Mukhi Rudraksha initiation after completing Pratham Charana.', 'icon': '📿', 'type': 'rudraksha', 'image': 'images/8 Mukhi _ Achtgesicht Rudraksha Nepal 20-22 mm.jpeg'},
        5: {'name': '11 Mukhi Rudraksha', 'phase': 'Rudraksha Diksha', 'description': 'Sacred 11 Mukhi Rudraksha initiation.', 'icon': '📿', 'type': 'rudraksha', 'image': 'images/rudraksha/rudrakha_11_mukhi.jpeg'},
        6: {'name': '14 Mukhi Rudraksha', 'phase': 'Rudraksha Diksha', 'description': 'Sacred 14 Mukhi Rudraksha initiation, the highest diksha.', 'icon': '💎', 'type': 'rudraksha', 'image': 'images/rudraksha/rudarakha_14_muki.jpeg'},
        7: {'name': 'Pratham Charana Diksha', 'phase': 'Pratham Charana', 'description': 'Sacred initiation into Pratham Charana - the first step of Rudraksha Diksha journey.', 'icon': '🙏', 'type': 'diksha', 'image': 'images/rudraksha/5 mukhi.png'},
        8: {'name': 'Dutiya Charana', 'phase': 'Dutiya Charana', 'description': 'The second phase of your spiritual journey - deepening the internal sadhana practice.', 'icon': '🌙', 'type': 'charana', 'image': 'images/bhairava_black.jpg'},
        9: {'name': 'Tritiya Charana', 'phase': 'Tritiya Charana', 'description': 'The third phase of spiritual evolution - advanced sadhana practices.', 'icon': '⭐', 'type': 'charana', 'image': 'images/bhairava_eight_hands.jpeg'}
    }

    current_stage_data = stage_data.get(stage_num) or {
        'name': (mandala_ctx or {}).get('title') or f"{paddhati_meta['title']} · Mandala {resolved_m_num}",
        'phase': paddhati_meta['phase'],
        'description': (mandala_ctx or {}).get('essence') or paddhati_meta['summary'],
        'icon': paddhati_meta['icon'],
        'type': 'charana'
    }

    if stage_num == 7:
        return render_template(
            'stage_7.html',
            page_title='Pratham Charana Diksha - Bhairava Anugraha',
            stage_num=stage_num,
            stage_info=stage_info,
            stage_data=current_stage_data,
            charana_key=resolved_charana,
            mandala_number=resolved_m_num,
            mandala_ctx=mandala_ctx,
            paddhati_meta=paddhati_meta,
            charana_sub=charana_sub,
            mandala_incomplete_logs=mandala_incomplete_logs,
            mandala_queries=mandala_queries
        )

    return render_template(
        'stage.html',
        page_title=f"{current_stage_data.get('name', 'Stage')} - Bhairava Anugraha",
        stage_num=stage_num,
        stage_info=stage_info,
        stage_data=current_stage_data,
        charana_key=resolved_charana,
        mandala_number=resolved_m_num,
        mandala_ctx=mandala_ctx,
        paddhati_meta=paddhati_meta,
        charana_sub=charana_sub,
        mandala_incomplete_logs=mandala_incomplete_logs,
        mandala_queries=mandala_queries
    )


@app.route('/charana/<charana>/mandala/<int:mandala_num>')
@login_required
def charana_mandala_page(charana, mandala_num):
    """Canonical portal route for any Charana and Mandala number."""
    charana = (charana or 'purva').lower().strip()
    if charana not in CHARANA_PADDHATI_META:
        flash('Invalid Charana identifier.', 'error')
        return redirect(url_for('sadhana_paddhati_page'))
    mandalas = current_user.get_charana_mandalas(charana)
    m_item = next((m for m in mandalas if m['mandala_number'] == mandala_num), None)
    if not m_item:
        flash('Mandala not found in this Charana.', 'error')
        return redirect(url_for('sadhana_paddhati_page'))
    return redirect(url_for('stage_page', stage_num=m_item['stage_id']))

@app.route('/devi-stage/<int:stage_num>')
@login_required
def devi_stage_page(stage_num):
    """Individual Devi Mandala stage page with admin access enforcement"""
    if stage_num < 1 or stage_num > 3:
        flash('Invalid Devi Mandala identifier.', 'error')
        return redirect(url_for('sadhana_paddhati_page'))

    # Devi Mandala 1 is accessible to ALL logged-in seekers by default!
    # Devi Mandalas 2 & 3 require admin access approval
    if stage_num > 1 and not (current_user.is_admin() or current_user.has_devi_mandala_access(stage_num)):
        flash('You do not have access to this Devi Mandala yet. Please submit an access request to the administrator.', 'warning')
        return redirect(url_for('sadhana_paddhati_page'))

    stage_data = {
        1: {'name': 'Mandala 1', 'days': 33, 'description': 'Begin your sacred journey with Maa Kamakhya - 33 days of devotion', 'icon': '🌸'},
        2: {'name': 'Mandala 2', 'days': 33, 'description': 'Deepen your connection with the Divine Feminine - 33 days of practice', 'icon': '🌺'},
        3: {'name': 'Mandala 3', 'days': 33, 'description': 'Complete transformation through 33 days of sacred sadhana', 'icon': '💮'}
    }
    current_stage_data = stage_data.get(stage_num, {})
    return render_template(
        'devi_stage.html',
        page_title=f"Devi {current_stage_data.get('name', 'Mandala')} - Bhairava Anugraha",
        stage_num=stage_num,
        stage_data=current_stage_data
    )

@app.route('/chaya_siddhi')
@login_required
def chaya_siddhi():
    if not (current_user.is_admin() or current_user.mandala_3_access):
        flash('You must complete Mandala 3 foundational sādhanā to enter Chāyā Siddhi.', 'error')
        return redirect(url_for('sadhana_paddhati_page'))
    return render_template('chaya_siddhi.html', page_title='Chāyā Pūjā - Bhairava Anugraha')

# ==============================================================================
# MANDALA SADHANA VOWS & REGISTRATION
# ==============================================================================
@app.route('/mandala-sadhana', methods=['GET', 'POST'])
@login_required
def mandala_sadhana_registration():
    """Mandala Sadhana vow form mapped to a specific Charana & Mandala"""
    if not current_user.is_admin() and not current_user.is_approved:
        flash('Your account is awaiting approval before submitting Mandala Sādhana vows.', 'warning')
        return redirect(url_for('auth.profile'))

    form = MandalaSadhanaRegistrationForm()

    if not current_user.is_admin():
        active_charana = current_user.get_current_charana()
        allowed_charana_choice = CHARANA_VOW_CHOICE_MAP.get(
            active_charana,
            CHARANA_VOW_CHOICE_MAP['purva'],
        )
        form.sadhana_type.choices = [
            ('', 'Choose'),
            allowed_charana_choice,
            ASHTAMI_VOW_CHOICE,
        ]
        active_mandalas = current_user.get_charana_mandalas(active_charana)
        accessible_nums = [m['mandala_number'] for m in active_mandalas if m.get('is_accessible')] or [1]
        incomplete_nums = [
            m['mandala_number'] for m in active_mandalas
            if m.get('is_accessible') and not m.get('is_completed')
        ]
        default_mandala = incomplete_nums[0] if incomplete_nums else accessible_nums[-1]

        req_charana = active_charana
        requested_m = request.args.get('mandala', type=int) or (
            int(form.mandala_number.data)
            if (form.mandala_number.data and str(form.mandala_number.data).isdigit())
            else default_mandala
        )
        req_mandala = requested_m if requested_m in accessible_nums else default_mandala
    else:
        active_charana = None
        accessible_nums = None
        allowed_charana_choice = None
        req_charana = (request.args.get('charana') or form.charana.data or 'purva').lower().strip()
        req_mandala = request.args.get('mandala', type=int) or (
            int(form.mandala_number.data)
            if (form.mandala_number.data and str(form.mandala_number.data).isdigit())
            else 1
        )

    if request.method == 'GET':
        form.charana.data = req_charana
        form.mandala_number.data = str(req_mandala)
        valid_choice_vals = {c[0] for c in form.sadhana_type.choices if c[0]}
        if not current_user.is_admin():
            if not form.sadhana_type.data or form.sadhana_type.data not in valid_choice_vals:
                form.sadhana_type.data = allowed_charana_choice[0]
        elif req_charana in CHARANA_PADDHATI_META and not form.sadhana_type.data:
            form.sadhana_type.data = CHARANA_PADDHATI_META[req_charana]['sadhana_type']
        if not form.sadhana_start_date.data:
            form.sadhana_start_date.data = datetime.utcnow().date()

    if form.validate_on_submit():
        try:
            mandala_48 = (form.mandala_48_commitment.data == 'Yes') if form.mandala_48_commitment.data else False
            send_copy = bool(form.send_copy.data)
            charana_val = (form.charana.data or req_charana or 'purva').lower().strip()
            mandala_val = int(form.mandala_number.data or req_mandala or 1)

            if not current_user.is_admin():
                if charana_val != active_charana:
                    flash('Vows can only be taken for your current active Charaṇa or Aṣṭamī Sādhana.', 'error')
                    return render_template(
                        'mandala_sadhana_form.html',
                        form=form,
                        mapped_charana=req_charana,
                        mapped_charana_title=CHARANA_PADDHATI_META.get(req_charana, {}).get('title', req_charana.title()),
                        mapped_mandala_number=req_mandala,
                        active_page='mandala_vow',
                        page_title='Mandala Sādhana Vow - Bhairava Anugraha'
                    ), 403
                if mandala_val not in accessible_nums:
                    flash('That Mandala is not currently unlocked in your active Charaṇa.', 'error')
                    return render_template(
                        'mandala_sadhana_form.html',
                        form=form,
                        mapped_charana=req_charana,
                        mapped_charana_title=CHARANA_PADDHATI_META.get(req_charana, {}).get('title', req_charana.title()),
                        mapped_mandala_number=req_mandala,
                        active_page='mandala_vow',
                        page_title='Mandala Sādhana Vow - Bhairava Anugraha'
                    ), 403

            registration = MandalaSadhanaRegistration(
                user_id=current_user.id,
                charana=charana_val,
                mandala_number=mandala_val,
                status='active',
                email=form.email.data,
                full_name=form.full_name.data,
                mandala_48_commitment=mandala_48,
                mandala_144_commitment=form.mandala_144_commitment.data or 'No',
                commitment_text=form.commitment_text.data,
                sadhana_start_date=form.sadhana_start_date.data,
                sadhana_type=form.sadhana_type.data,
                send_copy=send_copy
            )
            db.session.add(registration)
            db.session.flush()

            if form.sadhana_type.data != ASHTAMI_VOW_CHOICE[0]:
                start_dt = datetime.combine(form.sadhana_start_date.data, datetime.min.time())
                _get_or_create_active_attempt(
                    current_user, charana_val, mandala_val, started_at=start_dt, vow_id=registration.id
                )
                _sync_legacy_user_mandala_state(current_user, charana_val, mandala_val, started_at=start_dt)
            db.session.commit()

            if send_copy:
                send_email_placeholder(
                    to_email=form.email.data,
                    subject=f"[Bhairava Anugraha] Sacred Mandala Vow Sealed ({CHARANA_PADDHATI_META.get(charana_val, {}).get('title', charana_val)} · Mandala {mandala_val})",
                    body=f"Namaste {form.full_name.data},\n\nYour Mandala Vow has been sealed.\nSadhana: {form.sadhana_type.data}\nStart Date: {form.sadhana_start_date.data}\nResolve:\n{form.commitment_text.data}",
                    metadata={'user_id': current_user.id, 'vow_id': registration.id}
                )

            flash('Sacred Mandala Vow sealed and mapped to your Sādhana Paddhati journey! ॐ नमः शिवाय ॥', 'success')
            return redirect(url_for('sadhana_paddhati_page'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error recording registration: {str(e)}', 'error')

    return render_template(
        'mandala_sadhana_form.html',
        form=form,
        mapped_charana=req_charana,
        mapped_charana_title=CHARANA_PADDHATI_META.get(req_charana, {}).get('title', req_charana.title()),
        mapped_mandala_number=req_mandala,
        active_page='mandala_vow',
        page_title='Mandala Sādhana Vow - Bhairava Anugraha'
    )


@app.route('/api/mandala-sadhana', methods=['POST'])
@login_required
def api_mandala_sadhana_registration():
    """AJAX endpoint for mapped Mandala Sadhana Vow commitments"""
    if not current_user.is_admin() and not current_user.is_approved:
        return jsonify({'success': False, 'error': 'Account pending approval.'}), 403

    try:
        data = request.get_json(silent=True) or {}
        if not current_user.is_admin():
            active_charana = current_user.get_current_charana()
            charana_val = (data.get('charana') or active_charana).lower().strip()
            active_mandalas = current_user.get_charana_mandalas(active_charana)
            accessible_nums = [m['mandala_number'] for m in active_mandalas if m.get('is_accessible')] or [1]
            incomplete_nums = [
                m['mandala_number'] for m in active_mandalas
                if m.get('is_accessible') and not m.get('is_completed')
            ]
            default_mandala = incomplete_nums[0] if incomplete_nums else accessible_nums[-1]
            mandala_val = int(data.get('mandala_number') or default_mandala)

            if charana_val != active_charana:
                return jsonify({
                    'success': False,
                    'error': f'Vows can only be taken for your current active Charaṇa ({active_charana}) or Aṣṭamī Sādhana.',
                }), 403
            if mandala_val not in accessible_nums:
                return jsonify({
                    'success': False,
                    'error': f'Mandala {mandala_val} in {active_charana} is not currently unlocked.',
                }), 403

            allowed_charana_type = CHARANA_VOW_CHOICE_MAP.get(
                active_charana,
                CHARANA_VOW_CHOICE_MAP['purva'],
            )[0]
            sadhana_type = (data.get('sadhana_type') or allowed_charana_type).strip()
            if sadhana_type not in {allowed_charana_type, ASHTAMI_VOW_CHOICE[0]}:
                return jsonify({
                    'success': False,
                    'error': 'Sādhana stream must match your current active Charaṇa or Aṣṭamī Sādhana.',
                }), 400
        else:
            charana_val = (data.get('charana') or 'purva').lower().strip()
            mandala_val = int(data.get('mandala_number') or 1)
            sadhana_type = (data.get('sadhana_type') or CHARANA_PADDHATI_META.get(charana_val, {}).get('sadhana_type', 'Purva Charaṇa')).strip()

        email = (data.get('email') or current_user.email or '').strip()
        full_name = (data.get('full_name') or current_user.full_name or current_user.username or '').strip()
        commitment_text = (data.get('commitment_text') or '').strip()
        start_date_str = data.get('sadhana_start_date') or datetime.utcnow().strftime('%Y-%m-%d')

        if not commitment_text or len(commitment_text) < 10:
            return jsonify({'success': False, 'error': 'Please provide your sincere Sadhana resolve (minimum 10 characters).'}), 400

        mandala_48 = (data.get('mandala_48_commitment', 'Yes') == 'Yes')
        mandala_144 = data.get('mandala_144_commitment') or 'Yes'
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()

        reg = MandalaSadhanaRegistration(
            user_id=current_user.id,
            charana=charana_val,
            mandala_number=mandala_val,
            status='active',
            email=email,
            full_name=full_name,
            mandala_48_commitment=mandala_48,
            mandala_144_commitment=mandala_144,
            commitment_text=commitment_text,
            sadhana_start_date=start_date,
            sadhana_type=sadhana_type,
            send_copy=bool(data.get('send_copy', False))
        )
        db.session.add(reg)
        db.session.flush()

        if sadhana_type != ASHTAMI_VOW_CHOICE[0]:
            start_dt = datetime.combine(start_date, datetime.min.time())
            _get_or_create_active_attempt(
                current_user, charana_val, mandala_val, started_at=start_dt, vow_id=reg.id
            )
            _sync_legacy_user_mandala_state(current_user, charana_val, mandala_val, started_at=start_dt)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Sacred Mandala Vow sealed and mapped to your journey.',
            'registration_id': reg.id,
            'vow': reg.to_dict()
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


# ==============================================================================
# SADHAKA JOURNEY LIFECYCLE APIS (COMPLETION, REINITIATION, CHARANA SUBMISSION, QUERIES)
# ==============================================================================
@app.route('/api/sadhana/mandala/complete', methods=['POST'])
@login_required
def api_complete_mandala():
    """Sadhaka submits completion of a Mandala (enforcing 48-day rule unless admin) with optional experience."""
    try:
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        charana = (data.get('charana') or 'purva').lower().strip()
        mandala_number = int(data.get('mandala_number') or 1)
        experience_text = (data.get('experience_text') or '').strip()

        if charana not in CHARANA_PADDHATI_META:
            return jsonify({'success': False, 'error': 'Invalid Charana.'}), 400

        mandalas = current_user.get_charana_mandalas(charana)
        m_info = next((m for m in mandalas if m['mandala_number'] == mandala_number), None)
        if not m_info:
            return jsonify({'success': False, 'error': 'Mandala not found.'}), 404

        if not current_user.is_admin() and (not current_user.is_charana_unlocked(charana) or not m_info.get('is_accessible')):
            return jsonify({'success': False, 'error': 'You do not have access to this Mandala yet.'}), 403

        if m_info.get('is_completed'):
            return jsonify({'success': False, 'error': 'This Mandala is already marked completed.'}), 400

        dur = m_info.get('duration_days') or 48
        days_elapsed = m_info.get('days_elapsed', 0)
        if not current_user.is_admin() and days_elapsed < dur:
            remaining = max(0, dur - days_elapsed)
            return jsonify({
                'success': False,
                'error': f'Mandala completion can only be submitted after {dur} days of practice. Currently on Day {days_elapsed} of {dur} ({remaining} days remaining). If you are unable to complete it, you may reinitiate the Mandala.',
                'days_elapsed': days_elapsed,
                'days_remaining': remaining
            }), 400

        now = datetime.utcnow()
        att = _get_or_create_active_attempt(current_user, charana, mandala_number, started_at=m_info.get('started_at') or now)
        att.status = 'completed'
        att.ended_at = now
        att.experience_text = experience_text or None

        if att.vow_id:
            linked_vow = MandalaSadhanaRegistration.query.get(att.vow_id)
            if linked_vow:
                linked_vow.status = 'completed'
        else:
            MandalaSadhanaRegistration.query.filter_by(
                user_id=current_user.id, charana=charana, mandala_number=mandala_number, status='active'
            ).update({'status': 'completed'})

        _sync_legacy_user_mandala_state(current_user, charana, mandala_number, started_at=att.started_at, completed_at=now)
        # Sequentially unlock ONLY the next Mandala (N + 1) and start its 48-day clock
        next_mandala_unlocked = unlock_next_mandala_sequentially(current_user, charana, mandala_number, now=now)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'{CHARANA_PADDHATI_META[charana]["title"]} · Mandala {mandala_number} marked as completed! ॐ नमः शिवाय ॥',
            'attempt': att.to_dict(),
            'next_mandala_unlocked': next_mandala_unlocked,
            'mandalas_completed_in_charana': current_user.are_mandalas_completed(charana)
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/sadhana/mandala/reinitiate', methods=['POST'])
@login_required
def api_reinitiate_mandala():
    """Sadhaka reinitiates a Mandala if unable to complete it, logging the incomplete attempt."""
    try:
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        charana = (data.get('charana') or 'purva').lower().strip()
        mandala_number = int(data.get('mandala_number') or 1)
        reason = (data.get('reason') or data.get('incomplete_reason') or '').strip()

        if charana not in CHARANA_PADDHATI_META:
            return jsonify({'success': False, 'error': 'Invalid Charana.'}), 400

        mandalas = current_user.get_charana_mandalas(charana)
        m_info = next((m for m in mandalas if m['mandala_number'] == mandala_number), None)
        if not m_info:
            return jsonify({'success': False, 'error': 'Mandala not found.'}), 404

        if not current_user.is_admin() and (not current_user.is_charana_unlocked(charana) or not m_info.get('is_accessible')):
            return jsonify({'success': False, 'error': 'You do not have access to this Mandala yet.'}), 403

        if m_info.get('is_completed'):
            return jsonify({'success': False, 'error': 'Completed Mandalas cannot be reinitiated.'}), 400

        now = datetime.utcnow()
        current_att = _get_or_create_active_attempt(
            current_user, charana, mandala_number, started_at=m_info.get('started_at') or now
        )
        current_att.status = 'incomplete'
        current_att.ended_at = now
        current_att.incomplete_reason = reason or 'Reinitiated by Sadhaka during Mandala period.'

        if current_att.vow_id:
            vow = MandalaSadhanaRegistration.query.get(current_att.vow_id)
            if vow:
                vow.status = 'incomplete'
        else:
            MandalaSadhanaRegistration.query.filter_by(
                user_id=current_user.id, charana=charana, mandala_number=mandala_number, status='active'
            ).update({'status': 'incomplete'})

        new_att = MandalaAttempt(
            user_id=current_user.id,
            charana=charana,
            mandala_number=mandala_number,
            attempt_number=current_att.attempt_number + 1,
            status='in_progress',
            started_at=now
        )
        db.session.add(new_att)
        _sync_legacy_user_mandala_state(current_user, charana, mandala_number, started_at=now, clear_completed=True)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Mandala {mandala_number} reinitiated (Attempt #{new_att.attempt_number}). Previous attempt has been logged.',
            'incomplete_log': current_att.to_dict(),
            'new_attempt': new_att.to_dict()
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/sadhana/charana/submit', methods=['POST'])
@login_required
def api_submit_charana():
    """Sadhaka submits Charana completion after completing the minimum required 3 Mandalas."""
    try:
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        charana = (data.get('charana') or 'purva').lower().strip()
        journey_summary = (data.get('journey_summary') or '').strip()
        experiences = (data.get('experiences') or '').strip()
        transformation_notes = (data.get('transformation_notes') or '').strip()

        if charana not in CHARANA_PADDHATI_META:
            return jsonify({'success': False, 'error': 'Invalid Charana.'}), 400
        if not journey_summary or not experiences or not transformation_notes:
            return jsonify({'success': False, 'error': 'Please provide your Sadhana journey, experiences, and transformation details.'}), 400

        if not current_user.is_admin() and not current_user.is_charana_unlocked(charana):
            return jsonify({'success': False, 'error': 'This Charana is not unlocked yet.'}), 403

        if not current_user.is_admin() and not current_user.are_mandalas_completed(charana):
            return jsonify({'success': False, 'error': 'Please complete the minimum 3 required Mandalas in this Charana before submitting.'}), 400

        existing_pending = CharanaSubmission.query.filter_by(
            user_id=current_user.id, charana=charana, status='pending'
        ).first()
        if existing_pending:
            return jsonify({'success': False, 'error': 'A submission for this Charana is already awaiting Guruji review.'}), 400

        existing_approved = CharanaSubmission.query.filter_by(
            user_id=current_user.id, charana=charana, status='approved'
        ).first()
        if existing_approved:
            return jsonify({'success': False, 'error': 'This Charana has already been approved and completed.'}), 400

        mandalas = current_user.get_charana_mandalas(charana)
        completed_count = sum(1 for m in mandalas if m.get('is_completed'))

        submission = CharanaSubmission(
            user_id=current_user.id,
            charana=charana,
            completed_mandalas_count=completed_count,
            journey_summary=journey_summary,
            experiences=experiences,
            transformation_notes=transformation_notes,
            status='pending',
            submitted_at=datetime.utcnow()
        )
        db.session.add(submission)
        db.session.flush()

        notify_admins_charana_submitted(current_user, submission, commit=False)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'{CHARANA_PADDHATI_META[charana]["title"]} submitted for Guruji / Administrator review!',
            'submission': submission.to_dict()
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/sadhana/queries', methods=['GET', 'POST'])
@login_required
def api_sadhana_queries():
    """List or raise contextual Sadhana queries during a Mandala period."""
    if request.method == 'GET':
        charana = (request.args.get('charana') or '').lower().strip()
        mandala_num = request.args.get('mandala_number', type=int)

        if current_user.is_admin() and request.args.get('all') == '1':
            q = SadhanaQuery.query
        else:
            q = SadhanaQuery.query.filter_by(user_id=current_user.id)

        if charana:
            q = q.filter_by(charana=charana)
        if mandala_num:
            q = q.filter_by(mandala_number=mandala_num)

        items = q.order_by(SadhanaQuery.created_at.desc()).all()
        if not current_user.is_admin():
            try:
                SadhanaQuery.query.filter_by(user_id=current_user.id, is_read_by_user=False).update({'is_read_by_user': True})
                db.session.commit()
            except Exception:
                db.session.rollback()

        return jsonify({'success': True, 'queries': [item.to_dict() for item in items]})

    try:
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        question = (data.get('question') or data.get('message') or '').strip()
        if not question:
            return jsonify({'success': False, 'error': 'Query text cannot be empty.'}), 400

        charana = (data.get('charana') or '').lower().strip() or None
        mandala_number = int(data['mandala_number']) if data.get('mandala_number') else None
        subject = (data.get('subject') or '').strip() or None

        attempt_id = None
        if charana and mandala_number:
            att = MandalaAttempt.query.filter_by(
                user_id=current_user.id, charana=charana, mandala_number=mandala_number, status='in_progress'
            ).order_by(MandalaAttempt.id.desc()).first()
            attempt_id = att.id if att else None

        q_obj = SadhanaQuery(
            user_id=current_user.id,
            charana=charana,
            mandala_number=mandala_number,
            attempt_id=attempt_id,
            subject=subject,
            question=question,
            status='open',
            is_read_by_admin=False,
            is_read_by_user=True,
            created_at=datetime.utcnow()
        )
        db.session.add(q_obj)
        db.session.flush()

        notify_admins_sadhana_query(current_user, q_obj, commit=False)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Your query has been submitted and an alert has been sent to Guruji / Administration.',
            'query': q_obj.to_dict()
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/notifications', methods=['GET'])
@login_required
def api_get_notifications():
    """Fetch in-app notifications for current Admin or Sadhaka."""
    try:
        if current_user.is_admin():
            items = AppNotification.query.filter_by(recipient_role='admin').order_by(AppNotification.created_at.desc()).limit(25).all()
            unread_count = AppNotification.query.filter_by(recipient_role='admin', is_read=False).count()
        else:
            items = AppNotification.query.filter_by(
                recipient_role='user', recipient_id=current_user.id
            ).order_by(AppNotification.created_at.desc()).limit(25).all()
            unread_count = AppNotification.query.filter_by(
                recipient_role='user', recipient_id=current_user.id, is_read=False
            ).count()
        return jsonify({
            'success': True,
            'unread_count': unread_count,
            'notifications': [n.to_dict() for n in items]
        })
    except Exception as e:
        return jsonify({'success': False, 'unread_count': 0, 'notifications': [], 'error': str(e)})


@app.route('/api/notifications/mark-read', methods=['POST'])
@login_required
def api_mark_notifications_read():
    """Mark one or all notifications as read for current Admin or Sadhaka."""
    try:
        data = request.get_json(silent=True) or {}
        notif_id = data.get('id')
        if current_user.is_admin():
            q = AppNotification.query.filter_by(recipient_role='admin', is_read=False)
            if notif_id:
                q = q.filter_by(id=int(notif_id))
            q.update({'is_read': True})
        else:
            q = AppNotification.query.filter_by(recipient_role='user', recipient_id=current_user.id, is_read=False)
            if notif_id:
                q = q.filter_by(id=int(notif_id))
            q.update({'is_read': True})
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500

# ==============================================================================
# BHIKSHA & DONATIONS MANAGEMENT
# ==============================================================================
@app.route('/bhiksha')
def bhiksha():
    """Public donations & sacred offerings transparency portal"""
    try:
        all_donations = OfflineDonation.query.order_by(OfflineDonation.donation_date.desc()).all()
        purposes = DonationPurpose.query.filter_by(is_active=True).all()
        total_amount = sum(d.amount for d in all_donations)
        verified_donations = [d for d in all_donations if d.is_verified]
        unverified_donations = [d for d in all_donations if not d.is_verified]

        return render_template(
            'donations.html',
            active_page='bhiksha',
            page_title='Sacred Bhiksha Offerings - Bhairava Anugraha',
            donations=all_donations,
            verified_donations=verified_donations,
            unverified_donations=unverified_donations,
            purposes=purposes,
            total_donations=len(all_donations),
            total_amount=total_amount,
            recent_donations=all_donations[:10]
        )
    except Exception as e:
        return render_template('donations.html', active_page='bhiksha', page_title='Bhiksha', error=str(e), donations=[], verified_donations=[], unverified_donations=[], purposes=[], total_donations=0, total_amount=0, recent_donations=[])

@app.route('/admin/users')
@login_required
def admin_users_redirect():
    """Redirect /admin/users to auth blueprint user management desk"""
    return redirect(url_for('auth.admin_users'))

@app.route('/admin/donations')
@login_required
def admin_donations():
    """Admin donations management ledger"""
    if not current_user.is_admin():
        flash('Access denied. Administrator privileges required.', 'error')
        return redirect(url_for('home'))

    all_donations = OfflineDonation.query.order_by(OfflineDonation.donation_date.desc()).all()
    purposes = DonationPurpose.query.all()
    total_amount = sum(d.amount for d in all_donations)
    return render_template(
        'admin/donations.html',
        page_title='Donations Ledger - Admin Desk',
        donations=all_donations,
        all_purposes=purposes,
        total_donations=len(all_donations),
        total_amount=total_amount,
        recent_donations=all_donations[:20],
        data_source='Local Database'
    )

@app.route('/admin/donations/add', methods=['GET', 'POST'])
@login_required
def add_donation():
    """Add new offline donation record"""
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    form = OfflineDonationForm()
    purposes = DonationPurpose.query.filter_by(is_active=True).all()
    form.purpose_id.choices = [(p.id, p.name) for p in purposes]

    if form.validate_on_submit():
        try:
            donation_date = datetime.strptime(form.donation_date.data, '%Y-%m-%d').date()
            donation = OfflineDonation(
                donor_name=form.donor_name.data,
                donor_email=form.donor_email.data,
                donor_phone=form.donor_phone.data,
                amount=float(form.amount.data),
                currency=form.currency.data,
                purpose_id=form.purpose_id.data,
                donation_date=donation_date,
                payment_method=form.payment_method.data,
                reference_number=form.reference_number.data,
                notes=form.notes.data,
                created_by=current_user.id
            )
            db.session.add(donation)
            db.session.commit()
            flash('Donation added successfully!', 'success')
            return redirect(url_for('admin_donations'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error recording donation: {str(e)}', 'error')

    return render_template('admin/add_donation.html', form=form, page_title='Add Donation - Admin Desk')

@app.route('/admin/donations/verify/<int:donation_id>')
@login_required
def verify_donation(donation_id):
    """Verify an offline donation"""
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    donation = OfflineDonation.query.get_or_404(donation_id)
    donation.is_verified = True
    db.session.commit()
    flash(f'Donation #{donation.id} marked as verified!', 'success')
    return redirect(url_for('admin_donations'))

@app.route('/admin/donation-purposes', methods=['GET', 'POST'])
@login_required
def donation_purposes():
    """Manage donation purpose categories"""
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    form = DonationPurposeForm()
    if form.validate_on_submit():
        try:
            purpose = DonationPurpose(
                name=form.name.data,
                description=form.description.data,
                created_by=current_user.id
            )
            db.session.add(purpose)
            db.session.commit()
            flash('Donation purpose created successfully!', 'success')
            return redirect(url_for('donation_purposes'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error creating purpose: {str(e)}', 'error')

    purposes = DonationPurpose.query.all()
    return render_template('admin/donation_purposes.html', form=form, purposes=purposes, page_title='Donation Purposes - Admin Desk')

@app.route('/admin/donation-purposes/toggle/<int:purpose_id>')
@login_required
def toggle_donation_purpose(purpose_id):
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    purpose = DonationPurpose.query.get_or_404(purpose_id)
    purpose.is_active = not purpose.is_active
    db.session.commit()
    flash(f'Purpose status toggled to {"Active" if purpose.is_active else "Inactive"}.', 'success')
    return redirect(url_for('donation_purposes'))

@app.route('/admin/sync-donations')
@app.route('/admin/sync-now')
@login_required
def sync_donations():
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    try:
        sheets_mgr = get_sheets_manager()
        if not sheets_mgr or not sheets_mgr.is_connected():
            flash('Google Sheets not connected. Verify credentials in .env.', 'warning')
            return redirect(url_for('admin_donations'))
        success, message = sheets_mgr.sync_donations_from_sheets()
        flash(message if success else f'Sync failed: {message}', 'success' if success else 'error')
    except Exception as e:
        flash(f'Sync error: {str(e)}', 'error')

    return redirect(url_for('admin_donations'))

@app.route('/admin/api/sync-donations', methods=['POST'])
@login_required
def api_sync_donations():
    if not current_user.is_admin():
        return jsonify({'error': 'Access denied'}), 403
    try:
        sheets_mgr = get_sheets_manager()
        if not sheets_mgr or not sheets_mgr.is_connected():
            return jsonify({'success': False, 'error': 'Google Sheets not connected.'}), 400
        success, message = sheets_mgr.sync_donations_from_sheets()
        return jsonify({'success': success, 'message': message})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/admin/sync-status')
@login_required
def admin_sync_status():
    if not current_user.is_admin():
        return jsonify({'connected': False, 'message': 'Access denied'}), 403
    try:
        sheets_mgr = get_sheets_manager()
        is_connected = bool(sheets_mgr and sheets_mgr.is_connected())
        return jsonify({
            'connected': is_connected,
            'message': 'Connected to Google Sheets' if is_connected else 'Google Sheets not connected'
        })
    except Exception as e:
        return jsonify({'connected': False, 'message': str(e)})

@app.route('/admin/api/donations-from-sheets')
@login_required
def api_donations_from_sheets():
    if not current_user.is_admin():
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    try:
        sheets_mgr = get_sheets_manager()
        if not sheets_mgr or not sheets_mgr.is_connected():
            return jsonify({'success': False, 'error': 'Google Sheets not connected.', 'donations': [], 'count': 0}), 200
        donations = sheets_mgr.get_all_donations()
        return jsonify({
            'success': True,
            'count': len(donations),
            'donations': donations
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e), 'donations': [], 'count': 0}), 200


@app.route('/admin/api/search-users')
@login_required
def api_search_users():
    if not current_user.is_admin():
        return jsonify({'error': 'Access denied'}), 403
    q = request.args.get('q', '').strip()
    if not q or len(q) < 2:
        return jsonify({'users': []})
    users = User.query.filter(
        db.or_(User.full_name.ilike(f'%{q}%'), User.username.ilike(f'%{q}%'), User.email.ilike(f'%{q}%'))
    ).limit(20).all()
    return jsonify({'users': [{'id': u.id, 'full_name': u.full_name, 'username': u.username, 'email': u.email} for u in users]})

@app.route('/admin/api/user-details/<int:user_id>')
@login_required
def api_user_details(user_id):
    if not current_user.is_admin():
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    return jsonify({
        'id': user.id,
        'full_name': user.full_name or user.username,
        'username': user.username,
        'email': user.email or '',
        'phone': user.phone or ''
    })

# ==============================================================================
# ADMIN MANDALA SADHANA REGISTRATIONS DESK
# ==============================================================================
@app.route('/admin/mandala-sadhana')
@login_required
def admin_mandala_sadhana():
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    registrations = MandalaSadhanaRegistration.query.order_by(MandalaSadhanaRegistration.created_at.desc()).all()
    form = MandalaSadhanaSearchForm()
    return render_template(
        'admin/mandala_sadhana.html',
        registrations=registrations,
        form=form,
        search_form=form,
        page_title='Mandala Sādhana Registrations - Admin Desk'
    )

@app.route('/admin/mandala-sadhana/<int:registration_id>')
@login_required
def admin_mandala_sadhana_detail(registration_id):
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    reg = MandalaSadhanaRegistration.query.get_or_404(registration_id)
    return render_template('admin/mandala_sadhana_detail.html', registration=reg, page_title='Vow Inspection - Admin Desk')

@app.route('/admin/mandala-sadhana/export')
@login_required
def admin_mandala_sadhana_export():
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))

    registrations = MandalaSadhanaRegistration.query.all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', 'Full Name', 'Email', 'Sadhana Type', '48 Day Commitment', '144 Day Commitment', 'Start Date', 'Commitment Text', 'Created At'])
    for r in registrations:
        writer.writerow([r.id, r.full_name, r.email, r.sadhana_type, 'Yes' if r.mandala_48_commitment else 'No', r.mandala_144_commitment, r.sadhana_start_date, r.commitment_text, r.created_at])

    output.seek(0)
    return Response(output.getvalue(), mimetype='text/csv', headers={"Content-Disposition": "attachment;filename=mandala_sadhana_registrations.csv"})

# ==============================================================================
# SPIRITUAL GUIDANCE CHAT SYSTEM
# ==============================================================================
# SPIRITUAL GUIDANCE CHAT & MENTORSHIP ENDPOINTS
# ==============================================================================
@app.route('/api/chat/send', methods=['POST'])
@app.route('/api/admin/chat/send', methods=['POST'])
@login_required
def send_chat_message():
    try:
        data = request.get_json(silent=True) or {}
        content = data.get('message', '').strip()
        recipient_id = data.get('recipient_id')
        if not content:
            return jsonify({'success': False, 'error': 'Message content cannot be empty.'}), 400

        is_admin = current_user.is_admin()
        if is_admin and not recipient_id:
            return jsonify({'success': False, 'error': 'Recipient ID required for admin responses.'}), 400

        target_recipient_id = int(recipient_id) if (is_admin and recipient_id) else None

        msg = ChatMessage(
            sender_id=current_user.id,
            recipient_id=target_recipient_id,
            message=content,
            is_admin_message=is_admin,
            is_from_admin=is_admin
        )
        db.session.add(msg)
        db.session.commit()
        return jsonify({
            'success': True,
            'message': {
                'id': msg.id,
                'content': msg.message,
                'message': msg.message,
                'created_at': msg.created_at.strftime('%Y-%m-%d %H:%M'),
                'timestamp': msg.timestamp.isoformat(),
                'is_admin': msg.is_admin_message,
                'is_from_admin': msg.is_admin_message,
                'sender_id': msg.sender_id,
                'recipient_id': msg.recipient_id
            }
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/chat/history', methods=['GET'])
def get_chat_history():
    try:
        if not current_user.is_authenticated:
            return jsonify({'success': True, 'messages': []})

        messages = ChatMessage.query.filter(
            db.or_(
                ChatMessage.sender_id == current_user.id,
                ChatMessage.recipient_id == current_user.id
            )
        ).order_by(ChatMessage.timestamp.asc()).all()

        serialized = []
        for m in messages:
            ts = m.timestamp
            ts_iso = ts.isoformat() if hasattr(ts, 'isoformat') else str(ts or '')
            ts_formatted = ts.strftime('%Y-%m-%d %H:%M') if hasattr(ts, 'strftime') else str(ts or '')
            serialized.append({
                'id': m.id,
                'message': m.message,
                'content': m.message,
                'is_admin': bool(m.is_from_admin),
                'is_from_admin': bool(m.is_from_admin),
                'created_at': ts_formatted,
                'timestamp': ts_iso,
                'is_read': bool(m.is_read)
            })

        return jsonify({
            'success': True,
            'messages': serialized
        })
    except Exception as e:
        return jsonify({'success': True, 'messages': []})

@app.route('/api/chat/mark-read', methods=['POST'])
@app.route('/api/admin/chat/mark-read', methods=['POST'])
def mark_messages_read():
    try:
        if not current_user.is_authenticated:
            return jsonify({'success': True})
        data = request.get_json(silent=True) or {}
        user_id = data.get('user_id')
        if current_user.is_admin() and user_id:
            ChatMessage.query.filter_by(sender_id=int(user_id), is_read=False).update({'is_read': True})
        else:
            ChatMessage.query.filter_by(recipient_id=current_user.id, is_read=False).update({'is_read': True})
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/chat/unread-count', methods=['GET'])
def get_chat_unread_count():
    try:
        if not current_user.is_authenticated:
            return jsonify({'success': True, 'unread_count': 0})
        if current_user.is_admin():
            row = db.session.execute(sa_text(
                """
                SELECT
                    (SELECT COUNT(*) FROM chat_message WHERE is_from_admin = 0 AND is_read = 0)
                  + (SELECT COUNT(*) FROM sadhana_query WHERE is_read_by_admin = 0)
                """
            )).fetchone()
        else:
            row = db.session.execute(
                sa_text(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM chat_message WHERE recipient_id = :uid AND is_from_admin = 1 AND is_read = 0)
                      + (SELECT COUNT(*) FROM sadhana_query WHERE user_id = :uid AND is_read_by_user = 0)
                    """
                ),
                {'uid': current_user.id}
            ).fetchone()
        count = int(row[0] or 0) if row else 0
        return jsonify({'success': True, 'unread_count': count})
    except Exception:
        return jsonify({'success': True, 'unread_count': 0})

@app.route('/chat')
@login_required
def user_chat():
    """Seeker Spiritual Guidance Chat Chamber"""
    if current_user.is_admin():
        return redirect(url_for('admin_chat'))
    try:
        ChatMessage.query.filter_by(recipient_id=current_user.id, is_read=False).update({'is_read': True})
        db.session.commit()
    except Exception:
        db.session.rollback()
    return render_template('chat.html', active_page='chat', page_title='Spiritual Guidance Chat · Bhairava Anugraha')

@app.route('/admin/chat')
@login_required
def admin_chat():
    if not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('home'))
    return render_template('admin/chat.html', page_title='Spiritual Guidance Chat - Admin Desk')

@app.route('/api/admin/chat/users')
@login_required
def get_chat_users():
    if not current_user.is_admin():
        return jsonify({'error': 'Access denied'}), 403

    seekers = User.query.filter(User.role != 'admin').all()

    user_list = []
    for u in seekers:
        unread = ChatMessage.query.filter_by(sender_id=u.id, is_read=False).count()
        last_msg = ChatMessage.query.filter(
            db.or_(ChatMessage.sender_id == u.id, ChatMessage.recipient_id == u.id)
        ).order_by(ChatMessage.created_at.desc()).first()

        user_list.append({
            'id': u.id,
            'name': u.full_name or u.username,
            'full_name': u.full_name or u.username,
            'username': u.username,
            'email': u.email,
            'unread': unread,
            'unread_count': unread,
            'last_message': last_msg.message[:50] if last_msg else '',
            'last_message_time': last_msg.created_at.strftime('%Y-%m-%d %H:%M') if last_msg else '',
            'last_active': u.last_active.strftime('%Y-%m-%d %H:%M') if u.last_active else '',
            'profile_picture': f'/auth/profile-picture/{u.id}' if u.profile_picture else None,
            'has_messages': bool(last_msg),
            '_last_epoch': last_msg.created_at.timestamp() if (last_msg and last_msg.created_at) else 0.0
        })

    # Sort priorities:
    # 1. Unread messages first (most unread first)
    # 2. Existing message conversations (newest timestamp first)
    # 3. Registered sadhaks without messages (by ID desc)
    user_list.sort(key=lambda x: (
        0 if x['unread'] > 0 else (1 if x['has_messages'] else 2),
        -x['unread'],
        -x['_last_epoch'],
        -x['id']
    ))

    # Remove temporary sorting key before output
    for item in user_list:
        item.pop('_last_epoch', None)

    return jsonify({'success': True, 'users': user_list})

@app.route('/api/admin/chat/<int:user_id>')
@login_required
def get_admin_user_chat(user_id):
    if not current_user.is_admin():
        return jsonify({'error': 'Access denied'}), 403
    target_user = User.query.get_or_404(user_id)
    messages = ChatMessage.query.filter(
        db.or_(
            db.and_(ChatMessage.sender_id == user_id, ChatMessage.is_admin_message == False),
            db.and_(ChatMessage.recipient_id == user_id, ChatMessage.is_admin_message == True),
            db.and_(ChatMessage.sender_id == current_user.id, ChatMessage.recipient_id == user_id)
        )
    ).order_by(ChatMessage.created_at.asc()).all()

    # Mark seeker messages as read
    ChatMessage.query.filter_by(sender_id=user_id, is_read=False).update({'is_read': True})
    db.session.commit()

    serialized = [{
        'id': m.id,
        'message': m.message,
        'content': m.message,
        'is_admin': m.is_admin_message,
        'is_from_admin': m.is_admin_message,
        'created_at': m.created_at.strftime('%Y-%m-%d %H:%M'),
        'timestamp': m.timestamp.isoformat(),
        'is_read': m.is_read
    } for m in messages]

    return jsonify({
        'success': True,
        'user': {
            'id': target_user.id,
            'name': target_user.full_name or target_user.username,
            'full_name': target_user.full_name or target_user.username,
            'username': target_user.username,
            'email': target_user.email,
            'profile_picture': f'/auth/profile-picture/{target_user.id}' if target_user.profile_picture else None,
            'last_active': target_user.last_active.strftime('%Y-%m-%d %H:%M') if target_user.last_active else '',
            'is_approved': target_user.is_approved
        },
        'messages': serialized
    })

# ==============================================================================
# CODEX APIS & HEALTH DIAGNOSTICS
# ==============================================================================
@app.route('/api/qna')
def api_qna():
    """Serves QnA entries to Bhairva frontend"""
    active_db = request.headers.get('x-active-db') or request.headers.get('X-Active-DB')
    if db_helper:
        try:
            entries = db_helper.get_all_qna(active_db=active_db)
            return jsonify(entries)
        except Exception as e:
            print(f"[-] db_helper error: {e}, falling back to CSV")
    csv_path = os.path.join(BHAIRVA_DIR, 'qna.csv')
    if os.path.exists(csv_path):
        entries = []
        with open(csv_path, 'r', encoding='utf-8', errors='ignore') as f:
            reader = csv.DictReader(f)
            for row in reader:
                entries.append(row)
        return jsonify(entries)
    return jsonify([])

@app.route('/api/posts')
def api_posts():
    return jsonify({"status": "success", "count": len(CACHED_POSTS), "posts": CACHED_POSTS})

@app.route('/api/posts/<post_id>')
def api_post_detail(post_id):
    found = next((p for p in CACHED_POSTS if p['id'] == post_id), None)
    if not found:
        return jsonify({"status": "error", "message": "Post not found"}), 404
    return jsonify({"status": "success", "post": found})

@app.route('/api/stats')
def api_stats():
    return jsonify({"status": "success", "stats": get_summary_stats()})

@app.route('/api/next-ashtami')
def next_ashtami():
    if request.args.get('all') == 'true':
        return jsonify({
            'status': 'success',
            'ashtamis': ASHTAMI_DATES,
            'source_timezone': 'Asia/Kolkata',
            'source_offset': '+05:30'
        })
    res = get_next_kalashtami()
    res['source_timezone'] = 'Asia/Kolkata'
    res['source_offset'] = '+05:30'
    return jsonify(res)

@app.route('/api/geo-timezone')
def geo_timezone():
    """Client IP & country header detection endpoint for timezone alignment"""
    client_ip = (
        request.headers.get('CF-Connecting-IP') or
        request.headers.get('X-Forwarded-For') or
        request.remote_addr or ''
    )
    if ',' in client_ip:
        client_ip = client_ip.split(',')[0].strip()
    country_code = request.headers.get('CF-IPCountry') or request.headers.get('X-Country-Code') or ''
    return jsonify({
        'status': 'success',
        'ip': client_ip,
        'country_code': country_code,
        'server_timezone': 'Asia/Kolkata',
        'server_utc_offset': '+05:30',
        'server_time': datetime.now().isoformat()
    })

@app.route('/api/countdown')
def countdown():
    date_str = request.args.get('next_ashtami') or get_next_kalashtami().get('date', '')
    return jsonify({'date': date_str, 'status': 'active'})

@app.route('/health')
def health():
    return jsonify({'status': 'healthy', 'service': 'Bhairava Anugraha Super App', 'timestamp': datetime.utcnow().isoformat()}), 200

@app.route('/api/network-info')
def api_network_info():
    """Return local server network information for network diagnostics page."""
    try:
        local_ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        local_ip = '127.0.0.1'
    port = os.getenv('PORT', '5080')
    return jsonify({
        'status': 'running',
        'local_ip': local_ip,
        'port': port,
        'url': request.host_url.rstrip('/')
    })

# ==============================================================================
# STATIC PROXIES FOR COMPATIBILITY
# ==============================================================================
@app.route('/index.css')
def serve_bhairva_css():
    return send_from_directory(BHAIRVA_DIR, 'index.css', mimetype='text/css')

@app.route('/index.js')
def serve_bhairva_js():
    return send_from_directory(BHAIRVA_DIR, 'index.js', mimetype='application/javascript')

@app.route('/qna.csv')
def serve_bhairva_csv():
    return send_from_directory(BHAIRVA_DIR, 'qna.csv', mimetype='text/csv')

@app.route('/analytics.js')
def serve_bhairva_analytics():
    if os.path.exists(os.path.join(BHAIRVA_DIR, 'analytics.js')):
        return send_from_directory(BHAIRVA_DIR, 'analytics.js', mimetype='application/javascript')
    return Response("", mimetype='application/javascript')

@app.route('/images/<path:filename>')
def serve_bhairva_images(filename):
    img_dir = os.path.join(BHAIRVA_DIR, 'images')
    if os.path.exists(img_dir) and os.path.exists(os.path.join(img_dir, filename)):
        return send_from_directory(img_dir, filename)
    fallback_dir = os.path.join(BASE_DIR, 'static', 'images')
    if os.path.exists(os.path.join(fallback_dir, filename)):
        return send_from_directory(fallback_dir, filename)
    abort(404)

@app.route('/static/css/style.css')
def serve_loka_css():
    return send_from_directory(os.path.join(INSTA_DIR, 'static', 'css'), 'style.css', mimetype='text/css')

@app.route('/static/js/app.js')
def serve_loka_js():
    return send_from_directory(os.path.join(INSTA_DIR, 'static', 'js'), 'app.js', mimetype='application/javascript')

@app.route('/media/<path:filename>')
def serve_media(filename):
    if os.path.exists(IMAGES_DIR) and os.path.exists(os.path.join(IMAGES_DIR, filename)):
        return send_from_directory(IMAGES_DIR, filename)
    fallback_dir = os.path.join(BASE_DIR, 'static', 'images')
    if os.path.exists(os.path.join(fallback_dir, filename)):
        return send_from_directory(fallback_dir, filename)
    abort(404)

# ==============================================================================
# JINJA TEMPLATE FILTERS & ERROR HANDLERS
# ==============================================================================
@app.template_filter('format_date')
def format_date_filter(val, fmt='%B %d, %Y'):
    """Safe date and datetime formatting filter for Jinja templates"""
    if not val:
        return '—'
    if hasattr(val, 'strftime'):
        try:
            return val.strftime(fmt)
        except Exception:
            return str(val)
    if isinstance(val, str):
        for pattern in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
            try:
                dt = datetime.strptime(val, pattern)
                return dt.strftime(fmt)
            except Exception:
                pass
        return val[:10]
    return str(val)

@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    """Gracefully handle expired or invalid CSRF tokens without raw Bad Request crash"""
    if _wants_json_response():
        return jsonify({
            'success': False,
            'message': 'Security token expired. Please refresh the page and try again.'
        }), 400

    flash('Your security session timed out. Please sign in again.', 'warning')
    # Redirect back to the referrer or login page so a fresh token is generated
    target = request.referrer or url_for('auth.login')
    return redirect(target)

@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html', page_title='Page Not Found - Bhairava Anugraha'), 404

@app.errorhandler(403)
def forbidden_error(error):
    return render_template('404.html', page_title='Access Denied - Bhairava Anugraha'), 403

@app.errorhandler(500)
def internal_error(error):
    try:
        db.session.rollback()
    except Exception:
        pass
    import traceback
    orig = getattr(error, 'original_exception', error)
    err_msg = "".join(traceback.format_exception(type(orig), orig, orig.__traceback__)) if hasattr(orig, '__traceback__') else str(orig)
    try:
        with open('scratch/error.log', 'w', encoding='utf-8') as f:
            f.write(err_msg)
    except Exception:
        pass
    print("500 ERROR CAUGHT:\n", err_msg, file=sys.stderr)
    if _wants_json_response():
        return jsonify({
            'success': False,
            'message': 'A server error occurred while processing the request. Please try again.'
        }), 500
    return render_template('500.html', page_title='Internal Server Error - Bhairava Anugraha'), 500
@app.after_request
def apply_security_headers(response):
    """Enforce production security headers on all responses"""
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    return response

# ==============================================================================
# SERVERLESS WSGI ENTRYPOINTS & PRODUCTION RUNNER
# ==============================================================================
application = app
handler = app

if __name__ == '__main__':
    HOST = os.getenv('HOST', '0.0.0.0')
    PORT = int(os.getenv('PORT', 5080))
    DEBUG = os.getenv('FLASK_DEBUG', 'false').lower() in ('true', '1')
    display_host = HOST if HOST != '0.0.0.0' else '127.0.0.1'
    
    print(f"==================================================================")
    print(f"✦ SUPER APPLICATION BHAIRAVA ANUGRAHA - PRODUCTION READY")
    print(f"✦ Mode:                {'DEVELOPMENT' if DEBUG else 'PRODUCTION'}")
    print(f"✦ Bound Address:       {HOST}:{PORT}")
    print(f"✦ Direct Route:        http://{display_host}:{PORT}/")
    print(f"✦ Sādhana Paddhati:    http://{display_host}:{PORT}/sadhana-paddhati")
    print(f"✦ Admin Portal:        http://{display_host}:{PORT}/auth/admin/users")
    print(f"✦ Jnāna Samvāda Codex: http://{display_host}:{PORT}/jnana-samvada")
    print(f"==================================================================")
    app.run(host=HOST, port=PORT, debug=DEBUG)
