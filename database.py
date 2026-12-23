"""
Product Catalog - Database Management Layer (SQLite WAL)
Manages Users, Products, Generation Logs, and System Settings with non-destructive
schema migrations, ownership enforcement, server-side pagination, and indexing.
"""
import json
import logging
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from services import cache_service, security_service

logger = logging.getLogger("product_catalog.database")


def get_db_connection():
    """Returns a WAL-enabled SQLite connection with foreign keys and Row factory."""
    conn = sqlite3.connect(Config.DATABASE, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def _db_session():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()


def _safe_add_columns(cursor, table_name: str, columns: list) -> set:
    cursor.execute(f"PRAGMA table_info({table_name});")
    existing = {row["name"] for row in cursor.fetchall()}
    added = set()
    for col_name, col_type in columns:
        if col_name not in existing:
            logger.info(f"Migrating {table_name}: adding column {col_name}")
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type};")
            added.add(col_name)
    return added


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    """Initializes core tables, performs safe migrations, and seeds defaults."""
    with _db_session() as conn:
        cursor = conn.cursor()

        # 1. Users Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            is_verified INTEGER DEFAULT 1,
            is_active INTEGER DEFAULT 1,
            generation_limit INTEGER DEFAULT 100,
            generations_used INTEGER DEFAULT 0,
            reset_token_hash TEXT,
            reset_token_expires_at REAL,
            failed_login_attempts INTEGER DEFAULT 0,
            locked_until REAL DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        )
        """)
        _safe_add_columns(cursor, "users", [
            ("is_active", "INTEGER DEFAULT 1"),
            ("generation_limit", f"INTEGER DEFAULT {Config.DEFAULT_USER_GENERATION_LIMIT}"),
            ("generations_used", "INTEGER DEFAULT 0"),
            ("reset_token_hash", "TEXT"),
            ("reset_token_expires_at", "REAL"),
            ("failed_login_attempts", "INTEGER DEFAULT 0"),
            ("locked_until", "REAL DEFAULT 0"),
            ("created_at", "TEXT"),
            ("updated_at", "TEXT"),
        ])

        # Normalize legacy roles ('editor', 'viewer') -> 'user'
        cursor.execute("UPDATE users SET role = 'user' WHERE LOWER(role) IN ('editor', 'viewer')")
        cursor.execute("UPDATE users SET role = 'admin' WHERE LOWER(role) = 'admin'")
        cursor.execute(
            "UPDATE users SET generation_limit = ? WHERE generation_limit IS NULL",
            (Config.DEFAULT_USER_GENERATION_LIMIT,),
        )
        cursor.execute("UPDATE users SET generations_used = 0 WHERE generations_used IS NULL")

        # 2. Products Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 2,
            product_name TEXT NOT NULL,
            product_title TEXT,
            brand TEXT,
            price TEXT,
            features TEXT,
            dimensions TEXT
        )
        """)
        _safe_add_columns(cursor, "products", [
            ("user_id", "INTEGER DEFAULT 2"),
            ("product_title", "TEXT"),
            ("category", "TEXT"),
            ("subcategory", "TEXT"),
            ("product_type", "TEXT"),
            ("description", "TEXT"),
            ("short_description", "TEXT"),
            ("model", "TEXT"),
            ("specifications", "TEXT"),
            ("selling_points", "TEXT"),
            ("benefits", "TEXT"),
            ("use_cases", "TEXT"),
            ("color", "TEXT"),
            ("material", "TEXT"),
            ("pattern", "TEXT"),
            ("style", "TEXT"),
            ("shape", "TEXT"),
            ("finish", "TEXT"),
            ("tags", "TEXT"),
            ("search_keywords", "TEXT"),
            ("seo_title", "TEXT"),
            ("seo_description", "TEXT"),
            ("image_alt_text", "TEXT"),
            ("url_slug", "TEXT"),
            ("image_path", "TEXT"),
            ("image_hash", "TEXT"),
            ("extraction_source", "TEXT"),
            ("ai_model", "TEXT"),
            ("user_instructions", "TEXT"),
            ("status", "TEXT DEFAULT 'completed'"),
            ("confidence_score", "REAL DEFAULT 0.0"),
            ("verified_fields", "TEXT"),
            ("suggested_fields", "TEXT"),
            ("ocr_text", "TEXT"),
            ("ocr_source", "TEXT"),
            ("quality_score", "REAL DEFAULT 0.0"),
            ("quality_notes", "TEXT"),
            ("manufacturer", "TEXT"),
            ("model_name", "TEXT"),
            ("product_series", "TEXT"),
            ("product_variant", "TEXT"),
            ("storage_capacity", "TEXT"),
            ("color_variant", "TEXT"),
            ("sku", "TEXT"),
            ("gtin", "TEXT"),
            ("country_of_origin", "TEXT"),
            ("mrp", "TEXT"),
            ("selling_price", "TEXT"),
            ("discount_pct", "TEXT"),
            ("currency", "TEXT DEFAULT 'INR'"),
            ("lowest_verified_price", "TEXT"),
            ("seller_name", "TEXT"),
            ("availability", "TEXT"),
            ("pricing_source", "TEXT"),
            ("price_last_updated", "TEXT"),
            ("user_selling_price", "TEXT"),
            ("brand_claimed_features", "TEXT"),
            ("package_contents", "TEXT"),
            ("warranty_info", "TEXT"),
            ("weight", "TEXT"),
            ("capacity", "TEXT"),
            ("power_requirements", "TEXT"),
            ("compatibility", "TEXT"),
            ("certifications", "TEXT"),
            ("price_comparison", "TEXT"),
            ("sources_references", "TEXT"),
            ("field_sources", "TEXT"),
            ("match_confidence", "TEXT"),
            ("is_verified_commercial", "INTEGER DEFAULT 0"),
            ("created_at", "TEXT"),
            ("updated_at", "TEXT"),
        ])

        # Migrate pre-existing rows safely
        cursor.execute("UPDATE products SET user_id = 2 WHERE user_id IS NULL")
        cursor.execute("UPDATE products SET product_title = product_name WHERE (product_title IS NULL OR product_title = '')")
        cursor.execute("UPDATE products SET status = 'completed' WHERE status = 'active' OR status IS NULL OR status = ''")
        cursor.execute("UPDATE products SET status = 'draft' WHERE status = 'archived'")

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_user ON products(user_id, id DESC);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_status ON products(status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_created ON products(created_at);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_hash ON products(image_hash);")

        # 3. AI Generation Logs Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS generation_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            product_id INTEGER,
            image_path TEXT,
            status TEXT NOT NULL,
            ai_model TEXT,
            duration_ms INTEGER DEFAULT 0,
            prompt_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            total_tokens INTEGER DEFAULT 0,
            estimated_cost_usd REAL DEFAULT 0.0,
            error_message TEXT,
            created_at TEXT NOT NULL
        )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_gen_logs_user ON generation_logs(user_id, id DESC);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_gen_logs_created ON generation_logs(created_at);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_gen_logs_status ON generation_logs(status);")

        # 4. System Settings Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS catalog_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT,
            updated_by TEXT,
            updated_at TEXT
        )
        """)

        default_settings = {
            "app_name": "Catalog Studio",
            "app_tagline": "AI Product Catalog Generator",
            "default_model": Config.GEMINI_DEFAULT_MODEL,
            "default_tone": "Editorial & Factual",
            "supported_formats": "PNG, JPG, JPEG, WEBP",
            "max_upload_mb": "16",
            "default_user_limit": str(Config.DEFAULT_USER_GENERATION_LIMIT),
            "brand_color": "#18181b",
        }
        now = _now_str()
        for k, v in default_settings.items():
            cursor.execute(
                "INSERT OR IGNORE INTO catalog_settings (setting_key, setting_value, updated_by, updated_at) VALUES (?, ?, 'system', ?)",
                (k, v, now),
            )

        # Ensure baseline admin account exists only if table is empty
        if cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            cursor.execute(
                """
                INSERT INTO users (username, email, password_hash, role, is_verified, is_active, generation_limit, created_at, updated_at)
                VALUES (?, ?, ?, 'admin', 1, 1, 1000, ?, ?)
                """,
                ("admin", "admin@catalogstudio.local", generate_password_hash("Admin@2026!"), now, now),
            )
            cursor.execute(
                """
                INSERT INTO users (username, email, password_hash, role, is_verified, is_active, generation_limit, created_at, updated_at)
                VALUES (?, ?, ?, 'user', 1, 1, ?, ?, ?)
                """,
                ("user", "user@catalogstudio.local", generate_password_hash("User@2026!"), Config.DEFAULT_USER_GENERATION_LIMIT, now, now),
            )

        conn.commit()

    cache_service.init_cache_tables()
    logger.info("Database initialized (WAL mode) and schema verified.")


# ==============================================================================
# AUTHENTICATION & USER MANAGEMENT
# ==============================================================================

def create_user(username: str, email: str, password: str, role: str = "user") -> dict:
    clean_username = (username or "").strip().lower()
    clean_email = (email or "").strip().lower()

    if not security_service.validate_username(clean_username):
        return {"success": False, "message": "Username must be 3-32 characters (letters, numbers, _, ., -)."}
    if not security_service.validate_email_address(clean_email):
        return {"success": False, "message": "Please enter a valid email address."}
    pw_ok, pw_msg = security_service.validate_password_strength(password)
    if not pw_ok:
        return {"success": False, "message": pw_msg}

    safe_role = "admin" if role == "admin" else "user"
    settings = get_system_settings()
    try:
        default_limit = max(1, int(settings.get("default_user_limit", Config.DEFAULT_USER_GENERATION_LIMIT)))
    except (TypeError, ValueError):
        default_limit = Config.DEFAULT_USER_GENERATION_LIMIT

    now = _now_str()
    pw_hash = generate_password_hash(password)

    with _db_session() as conn:
        cur = conn.cursor()
        dup = cur.execute("SELECT id FROM users WHERE username = ? OR email = ?", (clean_username, clean_email)).fetchone()
        if dup:
            return {"success": False, "message": "An account with that username or email already exists."}
        cur.execute(
            """
            INSERT INTO users (username, email, password_hash, role, is_verified, is_active, generation_limit, generations_used, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, 1, ?, 0, ?, ?)
            """,
            (clean_username, clean_email, pw_hash, safe_role, default_limit, now, now),
        )
        uid = cur.lastrowid
        conn.commit()

    return {
        "success": True,
        "user": get_user_by_id(uid),
        "message": "Account created successfully.",
    }


def authenticate_user(identifier: str, password: str) -> dict:
    clean_id = (identifier or "").strip().lower()
    if not clean_id or not password:
        return {"success": False, "message": "Username/email and password are required."}

    with _db_session() as conn:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM users WHERE username = ? OR email = ?", (clean_id, clean_id)).fetchone()
        now_epoch = time.time()
        if not row:
            check_password_hash("scrypt:32768:8:1$dummySaltValue12$00000000000000000000000000000000", password)
            return {"success": False, "message": "Invalid credentials."}

        user = dict(row)
        if not user.get("is_active", 1):
            return {"success": False, "message": "Your account has been deactivated by an administrator."}

        locked_until = float(user.get("locked_until") or 0)
        if locked_until > now_epoch:
            wait_secs = int(locked_until - now_epoch)
            return {"success": False, "locked": True, "message": f"Too many failed attempts. Try again in {wait_secs}s."}

        if not check_password_hash(user["password_hash"], password):
            attempts = int(user.get("failed_login_attempts") or 0) + 1
            new_lock = now_epoch + 300 if attempts >= 5 else 0
            cur.execute("UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE id = ?", (attempts, new_lock, user["id"]))
            conn.commit()
            return {"success": False, "message": "Invalid credentials."}

        cur.execute("UPDATE users SET failed_login_attempts = 0, locked_until = 0, updated_at = ? WHERE id = ?", (_now_str(), user["id"]))
        conn.commit()

    return {
        "success": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "email": user["email"],
            "role": "admin" if user["role"] == "admin" else "user",
            "is_active": bool(user.get("is_active", 1)),
            "generation_limit": int(user.get("generation_limit") or Config.DEFAULT_USER_GENERATION_LIMIT),
            "generations_used": int(user.get("generations_used") or 0),
            "created_at": user.get("created_at"),
        },
    }


def get_user_by_id(user_id: int):
    with _db_session() as conn:
        row = conn.execute(
            """
            SELECT id, username, email, role, is_active, generation_limit, generations_used, created_at, updated_at
            FROM users WHERE id = ? AND is_active = 1
            """,
            (int(user_id),),
        ).fetchone()
    if not row:
        return None
    u = dict(row)
    u["role"] = "admin" if u["role"] == "admin" else "user"
    u["is_active"] = bool(u["is_active"])
    return u


def change_user_password(user_id: int, current_password: str, new_password: str) -> dict:
    pw_ok, pw_msg = security_service.validate_password_strength(new_password)
    if not pw_ok:
        return {"success": False, "message": pw_msg}
    with _db_session() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (int(user_id),)).fetchone()
        if not row or not check_password_hash(row["password_hash"], current_password or ""):
            return {"success": False, "message": "Current password is incorrect."}
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (generate_password_hash(new_password), _now_str(), int(user_id)),
        )
        conn.commit()
    return {"success": True, "message": "Password updated successfully."}


def create_password_reset_token(email: str) -> dict:
    clean_email = (email or "").strip().lower()
    if not security_service.validate_email_address(clean_email):
        return {"success": False, "message": "Please enter a valid email address."}

    with _db_session() as conn:
        row = conn.execute("SELECT id, username, email, is_active FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not row or not row["is_active"]:
            # Always return neutral success message to avoid account enumeration
            return {"success": True, "token": None, "message": "If an account exists for that email, a reset link has been generated."}

        raw_token = secrets.token_urlsafe(32)
        token_hash = security_service.hash_verification_code(clean_email, raw_token)
        expires_at = time.time() + 1800  # 30 minutes
        conn.execute(
            "UPDATE users SET reset_token_hash = ?, reset_token_expires_at = ?, updated_at = ? WHERE id = ?",
            (token_hash, expires_at, _now_str(), row["id"]),
        )
        conn.commit()
    return {
        "success": True,
        "token": raw_token,
        "email": clean_email,
        "message": "If an account exists for that email, a reset link has been generated.",
    }


def reset_password_with_token(email: str, raw_token: str, new_password: str) -> dict:
    clean_email = (email or "").strip().lower()
    pw_ok, pw_msg = security_service.validate_password_strength(new_password)
    if not pw_ok:
        return {"success": False, "message": pw_msg}
    if not raw_token:
        return {"success": False, "message": "Reset token is required."}

    with _db_session() as conn:
        row = conn.execute(
            "SELECT id, reset_token_hash, reset_token_expires_at FROM users WHERE email = ? AND is_active = 1",
            (clean_email,),
        ).fetchone()
        if not row or not row["reset_token_hash"]:
            return {"success": False, "message": "Invalid or expired reset link."}
        if float(row["reset_token_expires_at"] or 0) < time.time():
            return {"success": False, "message": "Reset link has expired. Please request a new one."}
        if not security_service.verify_hashed_code(clean_email, raw_token, row["reset_token_hash"]):
            return {"success": False, "message": "Invalid or expired reset link."}

        conn.execute(
            """
            UPDATE users
            SET password_hash = ?, reset_token_hash = NULL, reset_token_expires_at = NULL,
                failed_login_attempts = 0, locked_until = 0, updated_at = ?
            WHERE id = ?
            """,
            (generate_password_hash(new_password), _now_str(), row["id"]),
        )
        conn.commit()
    cache_service.revoke_all_user_sessions(int(row["id"]))
    return {"success": True, "message": "Password has been reset. You may now sign in."}


def check_user_generation_quota(user_id: int) -> tuple:
    with _db_session() as conn:
        row = conn.execute(
            "SELECT role, is_active, generation_limit, generations_used FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
    if not row or not row["is_active"]:
        return False, "Account is inactive."
    if row["role"] == "admin":
        return True, None
    limit = int(row["generation_limit"] or Config.DEFAULT_USER_GENERATION_LIMIT)
    used = int(row["generations_used"] or 0)
    if used >= limit:
        return False, f"Monthly/account generation limit reached ({used}/{limit}). Contact an administrator to increase your limit."
    return True, None


def increment_user_generations(user_id: int):
    with _db_session() as conn:
        conn.execute(
            "UPDATE users SET generations_used = COALESCE(generations_used, 0) + 1, updated_at = ? WHERE id = ?",
            (_now_str(), int(user_id)),
        )
        conn.commit()


def list_users_admin(search: str = "") -> list:
    where = "1=1"
    params = []
    if search and search.strip():
        pat = f"%{search.strip().lower()}%"
        where = "(LOWER(username) LIKE ? OR LOWER(email) LIKE ?)"
        params = [pat, pat]

    with _db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT u.id, u.username, u.email, u.role, u.is_active, u.generation_limit, u.generations_used,
                   u.created_at, u.updated_at,
                   (SELECT COUNT(*) FROM products p WHERE p.user_id = u.id) AS product_count
            FROM users u
            WHERE {where}
            ORDER BY u.id ASC
            """,
            params,
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["role"] = "admin" if item["role"] == "admin" else "user"
        item["is_active"] = bool(item["is_active"])
        out.append(item)
    return out


def update_user_admin(target_user_id: int, updates: dict, acting_admin_id: int) -> dict:
    target_id = int(target_user_id)
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
        if not row:
            return {"success": False, "message": "User not found."}

        new_role = updates.get("role", row["role"])
        if new_role not in ("user", "admin"):
            return {"success": False, "message": "Role must be 'user' or 'admin'."}

        new_active = row["is_active"]
        if "is_active" in updates:
            new_active = 1 if bool(updates["is_active"]) else 0

        if target_id == int(acting_admin_id) and (new_role != "admin" or new_active == 0):
            return {"success": False, "message": "You cannot demote or deactivate your own administrator account."}

        new_limit = row["generation_limit"]
        if "generation_limit" in updates:
            try:
                new_limit = max(1, min(100000, int(updates["generation_limit"])))
            except (TypeError, ValueError):
                return {"success": False, "message": "Generation limit must be a valid integer."}

        conn.execute(
            "UPDATE users SET role = ?, is_active = ?, generation_limit = ?, updated_at = ? WHERE id = ?",
            (new_role, new_active, new_limit, _now_str(), target_id),
        )
        conn.commit()

    if new_active == 0:
        cache_service.revoke_all_user_sessions(target_id)
    return {"success": True, "message": "User updated successfully."}


# ==============================================================================
# PRODUCTS CRUD & OWNERSHIP QUERIES
# ==============================================================================

def _parse_json_field(raw_val, default):
    if raw_val is None or raw_val == "":
        return default
    if isinstance(raw_val, (list, dict)):
        return raw_val
    try:
        return json.loads(raw_val)
    except Exception:
        return default


def format_product_row(row) -> dict:
    if not row:
        return {}
    p = dict(row)
    p["features"] = _parse_json_field(p.get("features"), [])
    p["specifications"] = _parse_json_field(p.get("specifications"), {})
    p["selling_points"] = _parse_json_field(p.get("selling_points"), [])
    p["benefits"] = _parse_json_field(p.get("benefits"), [])
    p["use_cases"] = _parse_json_field(p.get("use_cases"), [])
    p["tags"] = _parse_json_field(p.get("tags"), [])
    p["search_keywords"] = _parse_json_field(p.get("search_keywords"), [])
    p["verified_fields"] = _parse_json_field(p.get("verified_fields"), [])
    p["suggested_fields"] = _parse_json_field(p.get("suggested_fields"), [])
    p["quality_notes"] = _parse_json_field(p.get("quality_notes"), [])
    p["brand_claimed_features"] = _parse_json_field(p.get("brand_claimed_features"), [])
    p["package_contents"] = _parse_json_field(p.get("package_contents"), [])
    p["certifications"] = _parse_json_field(p.get("certifications"), [])
    p["price_comparison"] = _parse_json_field(p.get("price_comparison"), [])
    p["sources_references"] = _parse_json_field(p.get("sources_references"), [])
    p["field_sources"] = _parse_json_field(p.get("field_sources"), {})
    p["is_verified_commercial"] = bool(p.get("is_verified_commercial"))
    p["product_title"] = p.get("product_title") or p.get("product_name") or ""
    p["status"] = security_service.normalize_product_status(p.get("status"), "completed")
    p["confidence_score"] = round(float(p.get("confidence_score") or 0.0), 2)
    return p


def _build_products_filter(
    user_id: int = None,
    search: str = None,
    category: str = None,
    status: str = None,
):
    where = ["1=1"]
    params = []
    if user_id is not None:
        where.append("p.user_id = ?")
        params.append(int(user_id))
    if status and status != "all":
        clean_st = security_service.normalize_product_status(status, "completed")
        where.append("COALESCE(p.status, 'completed') = ?")
        params.append(clean_st)
    if category and category != "all":
        where.append("p.category = ?")
        params.append(category.strip())
    if search and search.strip():
        pat = f"%{search.strip()}%"
        where.append(
            "(p.product_name LIKE ? OR p.product_title LIKE ? OR p.brand LIKE ? OR p.category LIKE ? OR p.tags LIKE ? OR p.model LIKE ?)"
        )
        params.extend([pat] * 6)
    return " AND ".join(where), params


def _order_sql(sort: str = None) -> str:
    mapping = {
        "newest": "ORDER BY p.id DESC",
        "oldest": "ORDER BY p.id ASC",
        "updated": "ORDER BY COALESCE(p.updated_at, p.created_at) DESC, p.id DESC",
        "name_asc": "ORDER BY LOWER(p.product_name) ASC, p.id DESC",
        "name_desc": "ORDER BY LOWER(p.product_name) DESC, p.id DESC",
    }
    return mapping.get((sort or "newest").strip().lower(), "ORDER BY p.id DESC")


def get_products_paginated(
    user_id: int = None,
    search: str = None,
    category: str = None,
    status: str = None,
    sort: str = "newest",
    page: int = 1,
    per_page: int = 12,
    include_owner: bool = False,
) -> dict:
    safe_page = max(1, int(page or 1))
    safe_per_page = max(1, min(100, int(per_page or 12)))
    offset = (safe_page - 1) * safe_per_page
    where_sql, params = _build_products_filter(user_id=user_id, search=search, category=category, status=status)
    order_sql = _order_sql(sort)

    join_sql = "LEFT JOIN users u ON u.id = p.user_id" if include_owner else ""
    owner_col = ", u.username AS owner_username" if include_owner else ""

    with _db_session() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM products p WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT p.*{owner_col} FROM products p {join_sql} WHERE {where_sql} {order_sql} LIMIT ? OFFSET ?",
            [*params, safe_per_page, offset],
        ).fetchall()

    total_pages = max(1, (total + safe_per_page - 1) // safe_per_page)
    return {
        "items": [format_product_row(r) for r in rows],
        "total": total,
        "page": safe_page,
        "per_page": safe_per_page,
        "total_pages": total_pages,
    }


def get_products_by_ids(product_ids: list, user_id: int = None) -> list:
    clean_ids = []
    for pid in product_ids or []:
        try:
            clean_ids.append(int(pid))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return []
    ph = ",".join("?" for _ in clean_ids)
    user_clause = "AND user_id = ?" if user_id is not None else ""
    params = list(clean_ids) + ([int(user_id)] if user_id is not None else [])
    with _db_session() as conn:
        rows = conn.execute(
            f"SELECT * FROM products WHERE id IN ({ph}) {user_clause} ORDER BY id DESC",
            params,
        ).fetchall()
    return [format_product_row(r) for r in rows]


def get_product_by_id(product_id: int):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (int(product_id),)).fetchone()
    return format_product_row(row) if row else None


def get_user_categories(user_id: int = None) -> list:
    with _db_session() as conn:
        if user_id is not None:
            rows = conn.execute(
                "SELECT DISTINCT category FROM products WHERE user_id = ? AND category IS NOT NULL AND category != '' ORDER BY category ASC",
                (int(user_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT category FROM products WHERE category IS NOT NULL AND category != '' ORDER BY category ASC"
            ).fetchall()
    return [r["category"] for r in rows]


def insert_product(data: dict, user_id: int) -> int:
    now = _now_str()
    product_name = security_service.sanitize_text_field(data.get("product_name") or data.get("product_title"), 200) or "Untitled Product"
    product_title = security_service.sanitize_text_field(data.get("product_title") or product_name, 220)
    category = security_service.sanitize_text_field(data.get("category"), 100) or "General"
    subcategory = security_service.sanitize_text_field(data.get("subcategory"), 100)
    brand = security_service.sanitize_text_field(data.get("brand"), 120) or "Unspecified"
    product_type = security_service.sanitize_text_field(data.get("product_type"), 120)
    model = security_service.sanitize_text_field(data.get("model"), 100) or None
    price = security_service.sanitize_text_field(data.get("price"), 60) or "Not Available"
    dimensions = security_service.sanitize_text_field(data.get("dimensions"), 120) or "Not Available"
    short_desc = security_service.sanitize_text_field(data.get("short_description"), 500)
    desc = security_service.sanitize_text_field(data.get("description"), 6000)

    def _jlist(key, max_items=20):
        val = data.get(key) or []
        if isinstance(val, str):
            val = [x.strip() for x in val.split(",") if x.strip()]
        return json.dumps([security_service.sanitize_text_field(x, 240) for x in val if str(x).strip()][:max_items], ensure_ascii=False)

    specs = data.get("specifications") or {}
    if not isinstance(specs, dict):
        specs = {}
    clean_specs = {
        security_service.sanitize_text_field(k, 100): security_service.sanitize_text_field(v, 300)
        for k, v in specs.items()
        if str(k).strip()
    }

    safe_img, img_err = security_service.sanitize_catalog_image_path(data.get("image_path") or "")
    if img_err:
        raise ValueError(img_err)

    status = security_service.normalize_product_status(data.get("status"), "completed")

    with _db_session() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO products (
                user_id, product_name, product_title, category, subcategory, brand, product_type, model,
                price, dimensions, short_description, description,
                features, specifications, selling_points, benefits, use_cases,
                color, material, pattern, style, shape, finish,
                tags, search_keywords, seo_title, seo_description, image_alt_text, url_slug,
                image_path, image_hash, extraction_source, ai_model, user_instructions,
                status, confidence_score, verified_fields, suggested_fields, ocr_text, ocr_source,
                quality_score, quality_notes,
                manufacturer, model_name, product_series, product_variant, storage_capacity, color_variant,
                sku, gtin, country_of_origin, mrp, selling_price, discount_pct, currency,
                lowest_verified_price, seller_name, availability, pricing_source, price_last_updated,
                user_selling_price, brand_claimed_features, package_contents, warranty_info,
                weight, capacity, power_requirements, compatibility, certifications,
                price_comparison, sources_references, field_sources, match_confidence, is_verified_commercial,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(user_id),
                product_name,
                product_title,
                category,
                subcategory,
                brand,
                product_type,
                model,
                price,
                dimensions,
                short_desc,
                desc,
                _jlist("features", 25),
                json.dumps(clean_specs, ensure_ascii=False),
                _jlist("selling_points", 15),
                _jlist("benefits", 15),
                _jlist("use_cases", 15),
                security_service.sanitize_text_field(data.get("color"), 80),
                security_service.sanitize_text_field(data.get("material"), 120),
                security_service.sanitize_text_field(data.get("pattern"), 80),
                security_service.sanitize_text_field(data.get("style"), 80),
                security_service.sanitize_text_field(data.get("shape"), 80),
                security_service.sanitize_text_field(data.get("finish"), 80),
                _jlist("tags", 20),
                _jlist("search_keywords", 20),
                security_service.sanitize_text_field(data.get("seo_title"), 120),
                security_service.sanitize_text_field(data.get("seo_description"), 320),
                security_service.sanitize_text_field(data.get("image_alt_text"), 220),
                security_service.sanitize_text_field(data.get("url_slug"), 120),
                safe_img,
                security_service.sanitize_text_field(data.get("image_hash"), 128),
                security_service.sanitize_text_field(data.get("extraction_source") or "ai", 60),
                security_service.sanitize_text_field(data.get("ai_model"), 80),
                security_service.sanitize_text_field(data.get("user_instructions"), 1000),
                status,
                float(data.get("confidence_score") or 0.0),
                _jlist("verified_fields", 25),
                _jlist("suggested_fields", 25),
                security_service.sanitize_text_field(data.get("ocr_text"), 3000),
                security_service.sanitize_text_field(data.get("ocr_source"), 60),
                float(data.get("quality_score") or 0.0),
                _jlist("quality_notes", 10),
                security_service.sanitize_text_field(data.get("manufacturer"), 140),
                security_service.sanitize_text_field(data.get("model_name"), 140),
                security_service.sanitize_text_field(data.get("product_series"), 120),
                security_service.sanitize_text_field(data.get("product_variant"), 140),
                security_service.sanitize_text_field(data.get("storage_capacity"), 80),
                security_service.sanitize_text_field(data.get("color_variant"), 80),
                security_service.sanitize_text_field(data.get("sku"), 100),
                security_service.sanitize_text_field(data.get("gtin"), 64),
                security_service.sanitize_text_field(data.get("country_of_origin"), 100),
                security_service.sanitize_text_field(data.get("mrp"), 60),
                security_service.sanitize_text_field(data.get("selling_price"), 60),
                security_service.sanitize_text_field(data.get("discount_pct"), 40),
                security_service.sanitize_text_field(data.get("currency") or "INR", 16),
                security_service.sanitize_text_field(data.get("lowest_verified_price"), 60),
                security_service.sanitize_text_field(data.get("seller_name"), 120),
                security_service.sanitize_text_field(data.get("availability"), 80),
                security_service.sanitize_text_field(data.get("pricing_source"), 240),
                security_service.sanitize_text_field(data.get("price_last_updated"), 40),
                security_service.sanitize_text_field(data.get("user_selling_price"), 60),
                _jlist("brand_claimed_features", 25),
                _jlist("package_contents", 20),
                security_service.sanitize_text_field(data.get("warranty_info"), 300),
                security_service.sanitize_text_field(data.get("weight"), 80),
                security_service.sanitize_text_field(data.get("capacity"), 80),
                security_service.sanitize_text_field(data.get("power_requirements"), 120),
                security_service.sanitize_text_field(data.get("compatibility"), 300),
                _jlist("certifications", 15),
                json.dumps(data.get("price_comparison") or [], ensure_ascii=False),
                json.dumps(data.get("sources_references") or [], ensure_ascii=False),
                json.dumps(data.get("field_sources") or {}, ensure_ascii=False),
                security_service.sanitize_text_field(data.get("match_confidence") or "LOW", 20),
                1 if data.get("is_verified_commercial") else 0,
                now,
                now,
            ),
        )
        new_id = cur.lastrowid
        conn.commit()
    return new_id


def update_product(product_id: int, data: dict) -> bool:
    existing = get_product_by_id(product_id)
    if not existing:
        return False

    now = _now_str()
    updates = {}

    text_limits = {
        "product_name": 200,
        "product_title": 220,
        "category": 100,
        "subcategory": 100,
        "brand": 120,
        "product_type": 120,
        "model": 100,
        "price": 60,
        "dimensions": 120,
        "short_description": 500,
        "description": 6000,
        "color": 80,
        "material": 120,
        "pattern": 80,
        "style": 80,
        "shape": 80,
        "finish": 80,
        "seo_title": 120,
        "seo_description": 320,
        "image_alt_text": 220,
        "url_slug": 120,
        "extraction_source": 60,
        "ai_model": 80,
        "user_instructions": 1000,
        "image_hash": 128,
        "manufacturer": 140,
        "model_name": 140,
        "product_series": 120,
        "product_variant": 140,
        "storage_capacity": 80,
        "color_variant": 80,
        "sku": 100,
        "gtin": 64,
        "country_of_origin": 100,
        "mrp": 60,
        "selling_price": 60,
        "discount_pct": 40,
        "currency": 16,
        "lowest_verified_price": 60,
        "seller_name": 120,
        "availability": 80,
        "pricing_source": 240,
        "price_last_updated": 40,
        "user_selling_price": 60,
        "warranty_info": 300,
        "weight": 80,
        "capacity": 80,
        "power_requirements": 120,
        "compatibility": 300,
        "match_confidence": 20,
    }
    for k, max_len in text_limits.items():
        if k in data:
            val = security_service.sanitize_text_field(data.get(k), max_len)
            updates[k] = val if val or k != "model" else None

    if "image_path" in data:
        safe_img, img_err = security_service.sanitize_catalog_image_path(data.get("image_path") or "")
        if img_err:
            raise ValueError(img_err)
        updates["image_path"] = safe_img

    if "status" in data:
        updates["status"] = security_service.normalize_product_status(data.get("status"), existing["status"])

    for list_key in (
        "features", "selling_points", "benefits", "use_cases", "tags", "search_keywords",
        "verified_fields", "suggested_fields", "brand_claimed_features", "package_contents", "certifications",
    ):
        if list_key in data:
            raw = data.get(list_key) or []
            if isinstance(raw, str):
                raw = [x.strip() for x in raw.split(",") if x.strip()]
            updates[list_key] = json.dumps(
                [security_service.sanitize_text_field(x, 240) for x in raw if str(x).strip()][:25],
                ensure_ascii=False,
            )

    for json_obj_key in ("price_comparison", "sources_references", "field_sources"):
        if json_obj_key in data and isinstance(data[json_obj_key], (list, dict)):
            updates[json_obj_key] = json.dumps(data[json_obj_key], ensure_ascii=False)

    if "is_verified_commercial" in data:
        updates["is_verified_commercial"] = 1 if data["is_verified_commercial"] else 0

    if "specifications" in data and isinstance(data["specifications"], dict):
        clean_specs = {
            security_service.sanitize_text_field(k, 100): security_service.sanitize_text_field(v, 300)
            for k, v in data["specifications"].items()
            if str(k).strip()
        }
        updates["specifications"] = json.dumps(clean_specs, ensure_ascii=False)

    if "confidence_score" in data:
        updates["confidence_score"] = float(data["confidence_score"] or 0.0)

    if not updates:
        return True

    updates["updated_at"] = now
    set_clause = ", ".join(f"{col} = ?" for col in updates.keys())
    with _db_session() as conn:
        conn.execute(f"UPDATE products SET {set_clause} WHERE id = ?", [*updates.values(), int(product_id)])
        conn.commit()
    return True


def duplicate_product(product_id: int, user_id: int) -> int:
    src = get_product_by_id(product_id)
    if not src:
        return 0
    copy_data = dict(src)
    copy_data["product_name"] = f"{src['product_name']} (Copy)"
    copy_data["product_title"] = f"{src.get('product_title') or src['product_name']} (Copy)"
    copy_data["status"] = "draft"
    return insert_product(copy_data, user_id=user_id)


def delete_product(product_id: int) -> bool:
    with _db_session() as conn:
        cur = conn.execute("DELETE FROM products WHERE id = ?", (int(product_id),))
        conn.commit()
        return cur.rowcount > 0


# ==============================================================================
# GENERATION LOGS & ADMIN ANALYTICS
# ==============================================================================

def record_generation_log(
    user_id: int,
    status: str,
    ai_model: str = "",
    duration_ms: int = 0,
    product_id: int = None,
    image_path: str = "",
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
    error_message: str = "",
) -> int:
    safe_err = security_service.sanitize_text_field(error_message, 500)
    with _db_session() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO generation_logs (
                user_id, product_id, image_path, status, ai_model, duration_ms,
                prompt_tokens, output_tokens, total_tokens, estimated_cost_usd, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(user_id) if user_id else None,
                int(product_id) if product_id else None,
                security_service.sanitize_text_field(image_path, 260),
                "success" if status == "success" else "failed",
                security_service.sanitize_text_field(ai_model, 80),
                max(0, int(duration_ms or 0)),
                max(0, int(prompt_tokens or 0)),
                max(0, int(output_tokens or 0)),
                max(0, int(total_tokens or 0)),
                float(estimated_cost_usd or 0.0),
                safe_err,
                _now_str(),
            ),
        )
        log_id = cur.lastrowid
        conn.commit()
    return log_id


def get_generation_logs_paginated(page: int = 1, per_page: int = 25, status: str = "all") -> dict:
    safe_page = max(1, int(page or 1))
    safe_per_page = max(1, min(100, int(per_page or 25)))
    offset = (safe_page - 1) * safe_per_page
    where = "1=1"
    params = []
    if status in ("success", "failed"):
        where = "g.status = ?"
        params.append(status)

    with _db_session() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM generation_logs g WHERE {where}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT g.*, u.username
            FROM generation_logs g
            LEFT JOIN users u ON u.id = g.user_id
            WHERE {where}
            ORDER BY g.id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, safe_per_page, offset],
        ).fetchall()

    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": safe_page,
        "per_page": safe_per_page,
        "total_pages": max(1, (total + safe_per_page - 1) // safe_per_page),
    }


def get_admin_overview_stats() -> dict:
    today_prefix = datetime.now().strftime("%Y-%m-%d")
    with _db_session() as conn:
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        successful_gens = conn.execute("SELECT COUNT(*) FROM generation_logs WHERE status = 'success'").fetchone()[0]
        failed_gens = conn.execute("SELECT COUNT(*) FROM generation_logs WHERE status = 'failed'").fetchone()[0]
        gens_today = conn.execute(
            "SELECT COUNT(*) FROM generation_logs WHERE created_at LIKE ?",
            (f"{today_prefix}%",),
        ).fetchone()[0]
        token_sum = conn.execute("SELECT COALESCE(SUM(total_tokens), 0) FROM generation_logs").fetchone()[0]
    return {
        "total_users": total_users,
        "total_products": total_products,
        "successful_generations": successful_gens,
        "failed_generations": failed_gens,
        "generations_today": gens_today,
        "total_tokens": token_sum,
    }


def get_generation_activity_series(days: int = 7, start_date: str = None, end_date: str = None) -> list:
    if start_date and end_date:
        try:
            d0 = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
            d1 = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
            if d1 < d0:
                d0, d1 = d1, d0
            span = min(90, (d1 - d0).days + 1)
            date_list = [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(span)]
        except ValueError:
            d1 = datetime.now().date()
            date_list = [(d1 - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
    else:
        safe_days = 30 if int(days or 7) >= 30 else 7
        d1 = datetime.now().date()
        date_list = [(d1 - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(safe_days - 1, -1, -1)]

    first_day = date_list[0]
    last_day = date_list[-1] + " 23:59:59"

    with _db_session() as conn:
        rows = conn.execute(
            """
            SELECT substr(created_at, 1, 10) AS day,
                   SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count
            FROM generation_logs
            WHERE created_at >= ? AND created_at <= ?
            GROUP BY substr(created_at, 1, 10)
            """,
            (first_day, last_day),
        ).fetchall()

    by_day = {r["day"]: {"success": int(r["success_count"] or 0), "failed": int(r["failed_count"] or 0)} for r in rows}
    return [
        {
            "date": d,
            "success": by_day.get(d, {}).get("success", 0),
            "failed": by_day.get(d, {}).get("failed", 0),
        }
        for d in date_list
    ]


# ==============================================================================
# SYSTEM SETTINGS
# ==============================================================================

def get_system_settings() -> dict:
    cached = cache_service.cache_get("system:settings")
    if cached is not None:
        return cached
    with _db_session() as conn:
        rows = conn.execute("SELECT setting_key, setting_value FROM catalog_settings").fetchall()
    data = {r["setting_key"]: r["setting_value"] for r in rows}
    cache_service.cache_set("system:settings", data, ttl_seconds=120)
    return data


def update_system_settings(updates: dict, actor: str = "admin") -> dict:
    allowed = {
        "app_name",
        "app_tagline",
        "default_model",
        "default_tone",
        "supported_formats",
        "max_upload_mb",
        "default_user_limit",
        "brand_color",
    }
    now = _now_str()
    with _db_session() as conn:
        for k, v in (updates or {}).items():
            if k not in allowed:
                continue
            val = security_service.sanitize_text_field(v, 240)
            if k == "brand_color":
                val = security_service.sanitize_hex_color(val, "#18181b")
            elif k == "default_model" and val not in Config.GEMINI_ALLOWED_MODELS:
                val = Config.GEMINI_DEFAULT_MODEL
            elif k == "max_upload_mb":
                try:
                    val = str(max(1, min(16, int(val))))
                except ValueError:
                    val = "16"
            elif k == "default_user_limit":
                try:
                    val = str(max(1, min(100000, int(val))))
                except ValueError:
                    val = str(Config.DEFAULT_USER_GENERATION_LIMIT)
            conn.execute(
                "INSERT OR REPLACE INTO catalog_settings (setting_key, setting_value, updated_by, updated_at) VALUES (?, ?, ?, ?)",
                (k, val, actor, now),
            )
        conn.commit()
    cache_service.cache_invalidate_prefix("system:")
    return get_system_settings()
