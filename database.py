"""
Product Catalog - Database Management Module ("Database: Source of truth")
SQLite WAL-mode data layer with non-destructive auto-migration, connection safety,
strict input validation, product history auditing, duplicate detection, bulk actions,
company branding config, numeric price indexing, cryptographic OTP verification,
brute-force lockout, authoritative checkout pricing, L1/L2 Cache, and Message Queue.
"""
import sqlite3
import json
import time
import logging
import secrets
import string
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from werkzeug.security import generate_password_hash, check_password_hash

from config import Config
from services import cache_service, queue_service, security_service

logger = logging.getLogger("product_catalog.database")


def get_db_connection():
    """Returns a new WAL-enabled SQLite connection with foreign keys and Row factory."""
    conn = sqlite3.connect(Config.DATABASE, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def _db_session():
    """Context manager guaranteeing SQLite connection closure even when exceptions occur."""
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()


def _safe_add_columns(cursor, table_name: str, columns: list) -> set:
    """Adds columns non-destructively if missing; returns set of newly added column names."""
    cursor.execute(f"PRAGMA table_info({table_name});")
    existing = {row["name"] for row in cursor.fetchall()}
    added = set()
    for col_name, col_type in columns:
        if col_name not in existing:
            logger.info(f"Migrating {table_name}: adding column {col_name}")
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type};")
            added.add(col_name)
    return added


def _compute_price_numeric(price_str: str):
    """Extracts sortable numeric value from price string, returning None when unpriced."""
    _, dec = security_service.parse_authoritative_price(price_str)
    return float(dec) if dec is not None else None


def init_db():
    """
    Initializes all authoritative tables, Cache & Message Queue tables,
    performs safe column migrations, backfills indexes/numeric prices,
    and seeds verified initial accounts & default branding settings.
    """
    with _db_session() as conn:
        cursor = conn.cursor()

        # 1. Products Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_name TEXT NOT NULL,
            brand TEXT,
            price TEXT,
            features TEXT,
            dimensions TEXT
        )
        """)
        added_prod_cols = _safe_add_columns(cursor, "products", [
            ("category", "TEXT"),
            ("description", "TEXT"),
            ("short_description", "TEXT"),
            ("model", "TEXT"),
            ("specifications", "TEXT"),
            ("selling_points", "TEXT"),
            ("tags", "TEXT"),
            ("seo_title", "TEXT"),
            ("seo_description", "TEXT"),
            ("image_path", "TEXT"),
            ("extraction_source", "TEXT"),
            ("status", "TEXT"),
            ("created_at", "TEXT"),
            ("updated_at", "TEXT"),
            ("price_numeric", "REAL"),
            ("image_hash", "TEXT"),
            ("ocr_text", "TEXT"),
            ("ocr_source", "TEXT"),
            ("confidence_score", "REAL DEFAULT 0.0"),
            ("field_confidence", "TEXT"),
            ("verified_fields", "TEXT"),
            ("suggested_fields", "TEXT"),
            ("is_verified", "INTEGER DEFAULT 0"),
            ("verified_by", "TEXT"),
            ("verified_at", "TEXT"),
            ("quality_score", "REAL DEFAULT 0.0"),
            ("quality_notes", "TEXT"),
        ])

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_id ON products(id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_brand ON products(brand);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_status ON products(status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_name ON products(product_name);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_price_num ON products(price_numeric);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_products_image_hash ON products(image_hash);")

        # Backfill numeric prices safely on existing rows
        rows_missing_num = cursor.execute(
            "SELECT id, price FROM products WHERE price_numeric IS NULL AND price IS NOT NULL AND price != ''"
        ).fetchall()
        for r in rows_missing_num:
            num_val = _compute_price_numeric(r["price"])
            if num_val is not None:
                cursor.execute("UPDATE products SET price_numeric = ? WHERE id = ?", (num_val, r["id"]))

        # One-time migration: pre-existing active curated products before verification column existed
        if "is_verified" in added_prod_cols:
            now_mig = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("""
            UPDATE products
            SET is_verified = 1,
                verified_by = 'catalog_curated',
                verified_at = COALESCE(updated_at, ?),
                confidence_score = CASE WHEN confidence_score IS NULL OR confidence_score = 0 THEN 0.92 ELSE confidence_score END
            WHERE COALESCE(status, 'active') = 'active' AND verified_by IS NULL
            """, (now_mig,))

        # 2. Product History / Audit Log Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS product_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            actor TEXT NOT NULL,
            summary TEXT,
            changes_json TEXT,
            created_at TEXT NOT NULL
        )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_history_product ON product_history(product_id, id DESC);")

        # 3. Catalog Branding & Template Settings Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS catalog_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT,
            updated_by TEXT,
            updated_at TEXT
        )
        """)

        # 4. Users Table (Authentication, RBAC & Lockout)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            is_verified INTEGER DEFAULT 0,
            verification_token TEXT,
            verification_code TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """)
        _safe_add_columns(cursor, "users", [
            ("verification_expires_at", "REAL DEFAULT 0"),
            ("verification_attempts", "INTEGER DEFAULT 0"),
            ("failed_login_attempts", "INTEGER DEFAULT 0"),
            ("locked_until", "REAL DEFAULT 0"),
            ("is_active", "INTEGER DEFAULT 1"),
        ])
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);")

        # 5. Contact Inquiries Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS inquiries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            company TEXT,
            subject TEXT NOT NULL,
            category TEXT,
            message TEXT NOT NULL,
            status TEXT DEFAULT 'new',
            created_at TEXT
        )
        """)

        # 6. Orders / Commercial Checkout Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_number TEXT UNIQUE NOT NULL,
            product_id INTEGER,
            product_name TEXT,
            customer_name TEXT NOT NULL,
            customer_email TEXT NOT NULL,
            amount TEXT NOT NULL,
            currency TEXT DEFAULT '₹',
            payment_method TEXT NOT NULL,
            status TEXT DEFAULT 'completed',
            billing_address TEXT,
            created_at TEXT
        )
        """)
        _safe_add_columns(cursor, "orders", [
            ("user_id", "INTEGER"),
            ("quantity", "INTEGER DEFAULT 1"),
            ("unit_price", "TEXT"),
            ("tax_amount", "TEXT"),
            ("card_last4", "TEXT"),
        ])

        conn.commit()

    cache_service.init_cache_tables()
    queue_service.init_queue_tables()
    seed_default_users()
    logger.info("Database initialized (WAL mode), Cache & Message Queue verified.")


def seed_default_users():
    """Seeds initial admin and editor accounts if missing (never overwriting existing)."""
    with _db_session() as conn:
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("SELECT id FROM users WHERE username = 'admin' OR email = 'admin@product-catalog.com'")
        if not cursor.fetchone():
            admin_hash = generate_password_hash("Admin@12345")
            cursor.execute("""
            INSERT INTO users (
                username, email, password_hash, role, is_verified, is_active, created_at, updated_at
            ) VALUES ('admin', 'admin@product-catalog.com', ?, 'admin', 1, 1, ?, ?)
            """, (admin_hash, now_str, now_str))
            logger.info("Seeded Admin account: admin@product-catalog.com")

        cursor.execute("SELECT id FROM users WHERE username = 'editor' OR email = 'editor@product-catalog.com'")
        if not cursor.fetchone():
            editor_hash = generate_password_hash("Editor@12345")
            cursor.execute("""
            INSERT INTO users (
                username, email, password_hash, role, is_verified, is_active, created_at, updated_at
            ) VALUES ('editor', 'editor@product-catalog.com', ?, 'editor', 1, 1, ?, ?)
            """, (editor_hash, now_str, now_str))
            logger.info("Seeded Editor account: editor@product-catalog.com")

        conn.commit()


# ==============================================================================
# AUTHENTICATION & USER MANAGEMENT
# ==============================================================================

def create_user(username: str, email: str, password: str, allow_elevated_role: str = None, is_verified: int = 0) -> dict:
    """
    Creates a new user account with CSPRNG HMAC-hashed email OTP.
    Public signups ALWAYS enforce role='viewer' (role tampering from payload ignored).
    """
    clean_username = security_service.sanitize_text_field(username, 32).lower()
    clean_email = security_service.sanitize_text_field(email, 254).lower()

    if not security_service.validate_username(clean_username):
        return {"success": False, "message": "Username must be 3-32 characters (letters, numbers, _, ., -)"}
    if not security_service.validate_email_address(clean_email):
        return {"success": False, "message": "Please provide a valid email address"}

    ok_pw, msg_pw = security_service.validate_password_strength(password)
    if not ok_pw:
        return {"success": False, "message": msg_pw}

    role = allow_elevated_role if allow_elevated_role in ("admin", "editor", "viewer") else "viewer"

    with _db_session() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE username = ? OR email = ?", (clean_username, clean_email))
        if cursor.fetchone():
            return {"success": False, "conflict": True, "message": "Unable to register with the provided account details"}

        password_hash = generate_password_hash(password)
        raw_code = "".join(secrets.choice(string.digits) for _ in range(6))
        code_digest = security_service.hash_verification_code(clean_email, raw_code)
        expires_at = time.time() + 900
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("""
        INSERT INTO users (
            username, email, password_hash, role, is_verified, is_active,
            verification_token, verification_code, verification_expires_at,
            verification_attempts, failed_login_attempts, locked_until,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 1, NULL, ?, ?, 0, 0, 0, ?, ?)
        """, (
            clean_username, clean_email, password_hash, role, is_verified,
            code_digest, expires_at, now_str, now_str
        ))

        user_id = cursor.lastrowid
        conn.commit()

    if not is_verified:
        queue_service.enqueue_job("email.verification", {
            "user_id": user_id,
            "username": clean_username,
            "email": clean_email,
            "code": raw_code,
        })

    return {
        "success": True,
        "user_id": user_id,
        "username": clean_username,
        "email": clean_email,
        "role": role,
        "is_verified": bool(is_verified),
        "message": "Account created. A 6-digit verification code has been queued for email delivery.",
    }


def regenerate_verification_code(user_id: int) -> dict:
    """Issues a fresh 6-digit HMAC OTP for an existing unverified account."""
    with _db_session() as conn:
        cursor = conn.cursor()
        row = cursor.execute("SELECT id, username, email, is_verified FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return {"success": False, "message": "User not found"}
        if row["is_verified"]:
            return {"success": True, "message": "Account email is already verified"}

        raw_code = "".join(secrets.choice(string.digits) for _ in range(6))
        code_digest = security_service.hash_verification_code(row["email"], raw_code)
        expires_at = time.time() + 900

        cursor.execute("""
        UPDATE users
        SET verification_code = ?, verification_expires_at = ?, verification_attempts = 0, updated_at = ?
        WHERE id = ?
        """, (code_digest, expires_at, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), user_id))
        conn.commit()

    queue_service.enqueue_job("email.verification", {
        "user_id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "code": raw_code,
    })
    return {"success": True, "message": "A new verification code has been queued for delivery."}


def authenticate_user(identifier: str, password: str) -> dict:
    """Verifies credentials with timing consistency and progressive account lockout."""
    clean_id = (identifier or "").strip().lower()
    if not clean_id or not password:
        return {"success": False, "message": "Username/email and password are required."}

    with _db_session() as conn:
        cursor = conn.cursor()
        row = cursor.execute("SELECT * FROM users WHERE username = ? OR email = ?", (clean_id, clean_id)).fetchone()

        now_epoch = time.time()
        if not row:
            check_password_hash("scrypt:32768:8:1$dummySaltValue12$00000000000000000000000000000000", password)
            return {"success": False, "message": "Invalid credentials."}

        user = dict(row)
        if not user.get("is_active", 1):
            return {"success": False, "message": "Account has been deactivated. Contact administrator."}

        locked_until = float(user.get("locked_until") or 0)
        if locked_until > now_epoch:
            wait_secs = int(locked_until - now_epoch)
            return {
                "success": False,
                "locked": True,
                "message": f"Account temporarily locked due to repeated failed logins. Try again in {wait_secs}s.",
            }

        if not check_password_hash(user["password_hash"], password):
            attempts = int(user.get("failed_login_attempts") or 0) + 1
            new_lock = now_epoch + 300 if attempts >= 5 else 0
            cursor.execute(
                "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE id = ?",
                (attempts, new_lock, user["id"]),
            )
            conn.commit()
            return {"success": False, "message": "Invalid credentials."}

        cursor.execute(
            "UPDATE users SET failed_login_attempts = 0, locked_until = 0, updated_at = ? WHERE id = ?",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), user["id"]),
        )
        conn.commit()

    return {
        "success": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "email": user["email"],
            "role": user["role"],
            "is_verified": bool(user["is_verified"]),
        },
    }


def get_user_by_id(user_id: int):
    """Retrieves safe user projection (never returning password_hash or verification_code)."""
    with _db_session() as conn:
        row = conn.execute("""
        SELECT id, username, email, role, is_verified, is_active, created_at
        FROM users WHERE id = ? AND is_active = 1
        """, (user_id,)).fetchone()
    if row:
        u = dict(row)
        u["is_verified"] = bool(u["is_verified"])
        return u
    return None


def list_users_safe() -> list:
    """Admin-only user directory projection masking emails and stripping hashes/OTPs."""
    with _db_session() as conn:
        rows = conn.execute("""
        SELECT id, username, email, role, is_verified, is_active, created_at
        FROM users ORDER BY id ASC
        """).fetchall()
    result = []
    for r in rows:
        email = r["email"] or ""
        if "@" in email:
            local, dom = email.split("@", 1)
            masked_email = f"{local[:1]}***@{dom}"
        else:
            masked_email = "***"
        result.append({
            "id": r["id"],
            "username": r["username"],
            "email_masked": masked_email,
            "role": r["role"],
            "is_verified": bool(r["is_verified"]),
            "is_active": bool(r["is_active"]),
            "created_at": r["created_at"] or "",
        })
    return result


def update_user_admin(target_user_id: int, role: str = None, is_active: bool = None, actor_id: int = None) -> dict:
    """Allows Admin to update user role or active status safely without self-lockout."""
    if actor_id is not None and int(target_user_id) == int(actor_id):
        if role is not None and role != "admin":
            return {"success": False, "message": "Cannot demote your own active admin session."}
        if is_active is False:
            return {"success": False, "message": "Cannot deactivate your own active admin account."}

    with _db_session() as conn:
        row = conn.execute("SELECT id, username, role, is_active FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if not row:
            return {"success": False, "message": "User not found."}

        new_role = role if role in ("admin", "editor", "viewer") else row["role"]
        new_active = (1 if is_active else 0) if is_active is not None else row["is_active"]

        conn.execute(
            "UPDATE users SET role = ?, is_active = ?, updated_at = ? WHERE id = ?",
            (new_role, new_active, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), target_user_id),
        )
        conn.commit()

    cache_service.revoke_all_user_sessions(int(target_user_id))
    return {
        "success": True,
        "message": f"Updated account '{row['username']}' (role={new_role}, active={bool(new_active)}).",
    }


def verify_user_code(user_id: int, code: str) -> tuple:
    """
    Verifies a user's 6-digit OTP via HMAC-SHA256 with TTL (15m) & max 5 attempt enforcement.
    """
    clean_code = (code or "").strip()
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return False, "Invalid or expired verification code."
    if not clean_code or len(clean_code) != 6 or not clean_code.isdigit():
        return False, "Verification code must be a 6-digit number"

    with _db_session() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT id, email, verification_code, verification_expires_at, verification_attempts, is_verified FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()

        if not row:
            return False, "Invalid or expired verification code."
        if row["is_verified"]:
            return True, "Email is already verified"

        attempts = int(row["verification_attempts"] or 0)
        if attempts >= 5:
            return False, "Invalid or expired verification code."

        expires_at = float(row["verification_expires_at"] or 0)
        if time.time() > expires_at:
            return False, "Invalid or expired verification code."

        stored_digest = row["verification_code"] or ""
        if security_service.verify_hashed_code(row["email"], clean_code, stored_digest):
            cursor.execute("""
            UPDATE users
            SET is_verified = 1, verification_code = NULL, verification_expires_at = 0,
                verification_attempts = 0, updated_at = ?
            WHERE id = ?
            """, (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), row["id"]))
            conn.commit()
            return True, "Email verified successfully!"

        cursor.execute(
            "UPDATE users SET verification_attempts = verification_attempts + 1 WHERE id = ?",
            (row["id"],),
        )
        conn.commit()
        return False, "Invalid or expired verification code."


# ==============================================================================
# CONTACT INQUIRIES & SERVER-AUTHORITATIVE ORDERS
# ==============================================================================

def save_inquiry(data: dict) -> dict:
    """Validates, sanitizes, persists customer inquiry, and queues confirmation email."""
    name = security_service.sanitize_text_field(data.get("name"), 120)
    email = security_service.sanitize_text_field(data.get("email"), 254).lower()
    company = security_service.sanitize_text_field(data.get("company"), 120)
    subject = security_service.sanitize_text_field(data.get("subject") or "General Inquiry", 200)
    category = security_service.sanitize_text_field(data.get("category") or "General", 80)
    message = security_service.sanitize_text_field(data.get("message"), 3000)

    if not name or not email or not message or not subject:
        return {"success": False, "message": "Name, email, subject, and message are required fields"}

    if not security_service.validate_email_address(email):
        return {"success": False, "message": "Please provide a valid email address"}

    with _db_session() as conn:
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
        INSERT INTO inquiries (name, email, company, subject, category, message, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'new', ?)
        """, (name, email, company, subject, category, message, now_str))
        inq_id = cursor.lastrowid
        conn.commit()

    cache_service.cache_invalidate_prefix("catalog:stats")
    ref_code = f"INQ-{inq_id:04d}"

    queue_service.enqueue_job("email.contact_ack", {
        "email": email,
        "name": name,
        "reference_code": ref_code,
    })

    return {
        "success": True,
        "inquiry_id": inq_id,
        "reference_code": ref_code,
        "message": f"Thank you, {name}! Your inquiry ({ref_code}) has been received.",
    }


def get_inquiries_summary(limit: int = 50) -> list:
    """Returns redacted inquiry ticket metadata without exposing customer PII to frontend."""
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT id, category, status, created_at FROM inquiries ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        {
            "reference_code": f"INQ-{r['id']:04d}",
            "category": r["category"] or "General",
            "status": r["status"] or "new",
            "created_at": r["created_at"] or "",
        }
        for r in rows
    ]


def create_verified_order(data: dict, authenticated_user: dict) -> tuple:
    """Authoritative server-side order creation algorithm."""
    raw_pid = data.get("product_id")
    try:
        product_id = int(raw_pid)
    except (TypeError, ValueError):
        return {"success": False, "message": "Valid product selection (product_id) is required"}, 400

    product = get_product_by_id(product_id)
    if not product:
        return {"success": False, "message": "Selected product does not exist in catalog"}, 404

    currency, unit_price = security_service.parse_authoritative_price(product.get("price"))
    if unit_price is None:
        return {
            "success": False,
            "message": f"'{product['product_name']}' is priced by custom quote. Please use Contact Support.",
        }, 400

    try:
        qty = int(data.get("quantity", 1))
    except (TypeError, ValueError):
        qty = 1
    if qty < 1 or qty > 50:
        return {"success": False, "message": "Quantity must be between 1 and 50"}, 400

    customer_name = security_service.sanitize_text_field(
        data.get("customer_name") or data.get("name"), 120
    )
    customer_email = security_service.sanitize_text_field(
        data.get("customer_email") or data.get("email") or (authenticated_user or {}).get("email"), 254
    ).lower()
    billing_address = security_service.sanitize_text_field(
        data.get("billing_address") or data.get("address"), 300
    )

    if not customer_name or not security_service.validate_email_address(customer_email):
        return {"success": False, "message": "Customer name and a valid email address are required"}, 400
    if not billing_address or len(billing_address) < 5:
        return {"success": False, "message": "Valid billing/shipping address is required"}, 400

    allowed_methods = {"Credit Card", "UPI", "Net Banking", "Corporate Invoice"}
    raw_method = security_service.sanitize_text_field(data.get("payment_method") or "Credit Card", 40)
    payment_method = "Credit Card" if raw_method.lower() == "card" else raw_method
    if payment_method not in allowed_methods:
        return {"success": False, "message": "Unsupported payment method"}, 400

    card_last4 = ""
    if payment_method == "Credit Card":
        card_number = data.get("card_number") or ""
        card_expiry = data.get("card_expiry") or data.get("card_exp") or ""
        card_cvv = data.get("card_cvv") or data.get("card_cvc") or ""

        if not security_service.validate_luhn_card(card_number):
            return {"success": False, "message": "Card validation failed (invalid number or checksum)"}, 400
        if not security_service.validate_card_expiry(card_expiry):
            return {"success": False, "message": "Invalid or expired card expiration date (MM/YY)"}, 400
        if not security_service.validate_card_cvv(card_cvv):
            return {"success": False, "message": "Invalid card security code (CVV)"}, 400

        digits = "".join(c for c in card_number if c.isdigit())
        card_last4 = digits[-4:]

    totals = security_service.compute_order_totals(unit_price, quantity=qty)
    formatted_unit = f"{currency}{totals['unit_price']:,.2f}"
    formatted_tax = f"{currency}{totals['tax']:,.2f}"
    formatted_total = f"{currency}{totals['total']:,.2f}"

    order_number = f"PC-ORD-{secrets.randbelow(900000) + 100000}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    user_id = authenticated_user["id"] if authenticated_user else None

    with _db_session() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO orders (
            order_number, product_id, product_name, user_id, quantity, unit_price, tax_amount,
            customer_name, customer_email, amount, currency, payment_method, card_last4,
            status, billing_address, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
        """, (
            order_number, product_id, product["product_name"], user_id, totals["quantity"],
            formatted_unit, formatted_tax, customer_name, customer_email, formatted_total,
            currency, payment_method, card_last4, billing_address, now_str,
        ))
        order_id = cursor.lastrowid
        conn.commit()

    cache_service.cache_invalidate_prefix("catalog:stats")
    queue_service.enqueue_job("email.order_receipt", {
        "order_number": order_number,
        "product_name": product["product_name"],
        "amount": formatted_total,
        "customer_email": customer_email,
    })

    return {
        "success": True,
        "order_id": order_id,
        "order_number": order_number,
        "product_id": product_id,
        "product_name": product["product_name"],
        "quantity": totals["quantity"],
        "unit_price": formatted_unit,
        "tax_amount": formatted_tax,
        "amount": formatted_total,
        "payment_method": payment_method,
        "card_last4": f"•••• {card_last4}" if card_last4 else "",
        "status": "completed",
        "created_at": now_str,
        "message": f"Order {order_number} confirmed successfully!",
    }, 200


def get_orders(limit: int = 50, user_id: int = None) -> list:
    """Retrieves privacy-safe order summaries (never returning email, name, or billing_address)."""
    base_cols = (
        "order_number, product_id, product_name, quantity, unit_price, "
        "tax_amount, amount, currency, payment_method, card_last4, status, created_at"
    )
    with _db_session() as conn:
        if user_id is not None:
            rows = conn.execute(
                f"SELECT {base_cols} FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(f"SELECT {base_cols} FROM orders ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    results = []
    for r in rows:
        item = dict(r)
        if item.get("card_last4"):
            item["card_last4"] = f"•••• {item['card_last4'][-4:]}"
        results.append(item)
    return results


# ==============================================================================
# BRANDING & CATALOG CONFIGURATION
# ==============================================================================

DEFAULT_BRANDING = {
    "company_name": "Product Catalog",
    "company_tagline": "Enterprise Product Directory",
    "brand_color": "#1e3a8a",
    "secondary_color": "#2563eb",
    "footer_text": "Product Catalog • All specifications subject to verification",
    "contact_line": "",
    "logo_path": "",
    "default_pdf_template": "executive",
}


def get_catalog_branding() -> dict:
    """Loads persisted company branding config merged with safe defaults."""
    cached = cache_service.cache_get("catalog:branding")
    if cached is not None:
        return cached

    cfg = dict(DEFAULT_BRANDING)
    with _db_session() as conn:
        rows = conn.execute("SELECT setting_key, setting_value FROM catalog_settings").fetchall()
        for r in rows:
            if r["setting_key"] in cfg and r["setting_value"] is not None:
                cfg[r["setting_key"]] = r["setting_value"]
    cache_service.cache_set("catalog:branding", cfg)
    return cfg


def update_catalog_branding(data: dict, actor: str = "admin") -> dict:
    """Safely updates company branding/logo settings used across UI & PDF/Excel exports."""
    curr = get_catalog_branding()
    updates = {
        "company_name": security_service.sanitize_text_field(data.get("company_name", curr["company_name"]), 80) or "Product Catalog",
        "company_tagline": security_service.sanitize_text_field(data.get("company_tagline", curr["company_tagline"]), 120),
        "brand_color": security_service.sanitize_hex_color(data.get("brand_color", curr["brand_color"]), "#1e3a8a"),
        "secondary_color": security_service.sanitize_hex_color(data.get("secondary_color", curr["secondary_color"]), "#2563eb"),
        "footer_text": security_service.sanitize_text_field(data.get("footer_text", curr["footer_text"]), 140),
        "contact_line": security_service.sanitize_text_field(data.get("contact_line", curr["contact_line"]), 120),
        "default_pdf_template": (
            data.get("default_pdf_template")
            if data.get("default_pdf_template") in ("executive", "technical", "compact")
            else curr.get("default_pdf_template", "executive")
        ),
    }

    if "logo_path" in data:
        safe_logo, logo_err = security_service.sanitize_catalog_image_path(data.get("logo_path") or "")
        if logo_err:
            raise ValueError(logo_err)
        updates["logo_path"] = safe_logo
    else:
        updates["logo_path"] = curr.get("logo_path", "")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db_session() as conn:
        for k, v in updates.items():
            conn.execute(
                """
                INSERT INTO catalog_settings (setting_key, setting_value, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(setting_key) DO UPDATE SET
                    setting_value = excluded.setting_value,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (k, str(v), actor, now_str),
            )
        conn.commit()

    cache_service.cache_invalidate_prefix("catalog:branding")
    return updates


# ==============================================================================
# PRODUCT CATALOG HELPERS, HISTORY & DUPLICATE DETECTION
# ==============================================================================

def normalize_list(val) -> list:
    if not val:
        return []
    if isinstance(val, list):
        return [security_service.sanitize_text_field(item, 240) for item in val if str(item).strip()]
    if isinstance(val, str):
        val = val.strip()
        if val.startswith("[") and val.endswith("]"):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, list):
                    return [security_service.sanitize_text_field(p, 240) for p in parsed if str(p).strip()]
            except Exception:
                pass
        return [security_service.sanitize_text_field(p, 240) for p in val.replace("\n", ",").split(",") if p.strip()]
    return [security_service.sanitize_text_field(val, 240)]


def normalize_dict(val) -> dict:
    if not val:
        return {}
    if isinstance(val, dict):
        return {
            security_service.sanitize_text_field(k, 80): security_service.sanitize_text_field(v, 240)
            for k, v in val.items() if str(k).strip()
        }
    if isinstance(val, str):
        val = val.strip()
        if val.startswith("{") and val.endswith("}"):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    return {
                        security_service.sanitize_text_field(k, 80): security_service.sanitize_text_field(v, 240)
                        for k, v in parsed.items() if str(k).strip()
                    }
            except Exception:
                pass
    return {}


def _normalize_float_dict(val) -> dict:
    raw = normalize_dict(val)
    res = {}
    for k, v in raw.items():
        try:
            res[k] = round(max(0.0, min(1.0, float(v))), 2)
        except (TypeError, ValueError):
            continue
    return res


def format_product_row(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["features"] = normalize_list(d.get("features"))
    d["specifications"] = normalize_dict(d.get("specifications"))
    d["selling_points"] = normalize_list(d.get("selling_points"))
    d["tags"] = normalize_list(d.get("tags"))
    d["verified_fields"] = normalize_list(d.get("verified_fields"))
    d["suggested_fields"] = normalize_list(d.get("suggested_fields"))
    d["field_confidence"] = _normalize_float_dict(d.get("field_confidence"))
    d["quality_notes"] = normalize_list(d.get("quality_notes"))
    d["is_verified"] = bool(d.get("is_verified"))
    d["confidence_score"] = round(float(d.get("confidence_score") or 0.0), 2)
    d["quality_score"] = round(float(d.get("quality_score") or 0.0), 1)
    d["status"] = security_service.normalize_product_status(d.get("status"), "active")

    if not d.get("category"):
        d["category"] = "General"
    if not d.get("short_description"):
        d["short_description"] = f"{d.get('product_name', '')} by {d.get('brand', '')}."
    if not d.get("description"):
        d["description"] = d["short_description"]
    return d


def record_product_history(product_id: int, action: str, actor: str, summary: str, changes: dict = None):
    """Appends an immutable audit entry to product_history."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    changes_str = json.dumps(changes or {}, ensure_ascii=False)
    with _db_session() as conn:
        conn.execute("""
        INSERT INTO product_history (product_id, action, actor, summary, changes_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (
            int(product_id),
            security_service.sanitize_text_field(action, 40),
            security_service.sanitize_text_field(actor or "system", 64),
            security_service.sanitize_text_field(summary, 300),
            changes_str[:4000],
            now_str,
        ))
        conn.commit()


def get_product_history(product_id: int, limit: int = 40) -> list:
    with _db_session() as conn:
        rows = conn.execute(
            "SELECT id, product_id, action, actor, summary, changes_json, created_at FROM product_history WHERE product_id = ? ORDER BY id DESC LIMIT ?",
            (int(product_id), limit),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["changes"] = json.loads(item.pop("changes_json") or "{}")
        except Exception:
            item["changes"] = {}
        out.append(item)
    return out


def get_recent_catalog_activity(limit: int = 20) -> list:
    with _db_session() as conn:
        rows = conn.execute("""
        SELECT h.id, h.product_id, h.action, h.actor, h.summary, h.created_at, p.product_name
        FROM product_history h
        LEFT JOIN products p ON p.id = h.product_id
        ORDER BY h.id DESC LIMIT ?
        """, (limit,)).fetchall()
    return [dict(r) for r in rows]


def find_duplicate_products(
    product_name: str = "",
    brand: str = "",
    model: str = "",
    image_hash: str = "",
    exclude_id: int = None,
) -> list:
    """
    Detects potential duplicate SKUs by exact indexed image SHA-256 hash, exact normalized
    model number, or high-similarity product_name (+ optional matching brand).
    """
    clean_name = (product_name or "").strip().lower()
    clean_brand = (brand or "").strip().lower()
    clean_model = (model or "").strip().lower()
    clean_hash = (image_hash or "").strip().lower()

    if not clean_name and not clean_model and not clean_hash:
        return []

    matches = {}
    with _db_session() as conn:
        if clean_hash:
            hash_rows = conn.execute(
                "SELECT id, product_name, brand, model, category, price, status, image_path, image_hash FROM products WHERE LOWER(image_hash) = ?",
                (clean_hash,),
            ).fetchall()
            for r in hash_rows:
                if exclude_id and r["id"] == int(exclude_id):
                    continue
                matches[r["id"]] = {
                    "id": r["id"],
                    "product_name": r["product_name"],
                    "brand": r["brand"],
                    "model": r["model"],
                    "category": r["category"],
                    "price": r["price"],
                    "status": r["status"] or "active",
                    "image_path": r["image_path"] or "",
                    "reasons": ["identical_image"],
                    "similarity": 1.0,
                }

        if clean_model and len(clean_model) >= 3:
            model_rows = conn.execute(
                "SELECT id, product_name, brand, model, category, price, status, image_path FROM products WHERE LOWER(model) = ?",
                (clean_model,),
            ).fetchall()
            for r in model_rows:
                if exclude_id and r["id"] == int(exclude_id):
                    continue
                entry = matches.setdefault(r["id"], {
                    "id": r["id"],
                    "product_name": r["product_name"],
                    "brand": r["brand"],
                    "model": r["model"],
                    "category": r["category"],
                    "price": r["price"],
                    "status": r["status"] or "active",
                    "image_path": r["image_path"] or "",
                    "reasons": [],
                    "similarity": 0.0,
                })
                if "matching_model" not in entry["reasons"]:
                    entry["reasons"].append("matching_model")
                entry["similarity"] = max(entry["similarity"], 0.95)

        if clean_name:
            rows = conn.execute(
                "SELECT id, product_name, brand, model, category, price, status, image_path FROM products ORDER BY id DESC LIMIT 500"
            ).fetchall()
            for r in rows:
                pid = r["id"]
                if exclude_id and pid == int(exclude_id):
                    continue
                r_name = (r["product_name"] or "").strip().lower()
                r_brand = (r["brand"] or "").strip().lower()
                if not r_name:
                    continue
                ratio = SequenceMatcher(None, clean_name, r_name).ratio()
                same_brand = bool(clean_brand and r_brand and clean_brand == r_brand and clean_brand not in ("unspecified", "unspecified brand"))
                if ratio >= 0.86 or (same_brand and ratio >= 0.72):
                    entry = matches.setdefault(pid, {
                        "id": pid,
                        "product_name": r["product_name"],
                        "brand": r["brand"],
                        "model": r["model"],
                        "category": r["category"],
                        "price": r["price"],
                        "status": r["status"] or "active",
                        "image_path": r["image_path"] or "",
                        "reasons": [],
                        "similarity": 0.0,
                    })
                    if "similar_title" not in entry["reasons"]:
                        entry["reasons"].append("similar_title")
                    entry["similarity"] = max(entry["similarity"], round(ratio, 2))

    result = list(matches.values())
    result.sort(key=lambda m: m["similarity"], reverse=True)
    return result[:5]


def get_catalog_dropdown_summary(include_non_active: bool = False) -> list:
    """Lightweight cached summary list for checkout & quick-select dropdowns."""
    cache_key = f"catalog:summary:{'staff' if include_non_active else 'pub'}"
    cached = cache_service.cache_get(cache_key)
    if cached is not None:
        return cached

    where_sql = "1=1" if include_non_active else "COALESCE(status, 'active') = 'active'"
    with _db_session() as conn:
        rows = conn.execute(
            f"SELECT id, product_name, brand, price, image_path, status FROM products WHERE {where_sql} ORDER BY id DESC LIMIT 200"
        ).fetchall()
    summary = [dict(r) for r in rows]
    cache_service.cache_set(cache_key, summary)
    return summary


def _build_products_filter_sql(
    search: str = None,
    category: str = None,
    brand: str = None,
    status: str = None,
    verified: str = None,
    include_non_active: bool = False,
):
    where = ["1=1"]
    params = []

    if not include_non_active:
        where.append("COALESCE(status, 'active') = 'active'")
    elif status and status != "all":
        clean_status = security_service.normalize_product_status(status, "active")
        where.append("COALESCE(status, 'active') = ?")
        params.append(clean_status)

    if verified == "verified":
        where.append("COALESCE(is_verified, 0) = 1")
    elif verified == "needs_review":
        where.append("COALESCE(is_verified, 0) = 0")

    if search:
        search_pattern = f"%{search.strip()}%"
        where.append(
            "(product_name LIKE ? OR brand LIKE ? OR model LIKE ? OR category LIKE ? OR description LIKE ? OR tags LIKE ? OR ocr_text LIKE ?)"
        )
        params.extend([search_pattern] * 7)

    if category and category != "all":
        where.append("category = ?")
        params.append(category)

    if brand and brand != "all":
        where.append("brand = ?")
        params.append(brand)

    return " AND ".join(where), params


def _order_clause(sort: str = None) -> str:
    if sort == "name_asc":
        return "ORDER BY LOWER(product_name) ASC, id DESC"
    if sort == "name_desc":
        return "ORDER BY LOWER(product_name) DESC, id DESC"
    if sort == "price_asc":
        return "ORDER BY CASE WHEN price_numeric IS NULL THEN 1 ELSE 0 END ASC, price_numeric ASC, id DESC"
    if sort == "price_desc":
        return "ORDER BY CASE WHEN price_numeric IS NULL THEN 1 ELSE 0 END ASC, price_numeric DESC, id DESC"
    if sort == "confidence_desc":
        return "ORDER BY COALESCE(confidence_score, 0) DESC, id DESC"
    if sort == "oldest":
        return "ORDER BY id ASC"
    return "ORDER BY id DESC"


def get_products(
    search: str = None,
    category: str = None,
    brand: str = None,
    sort: str = None,
    status: str = None,
    verified: str = None,
    include_non_active: bool = False,
) -> list:
    """Fetches filtered products list, leveraging hot-read Cache for standard unfiltered views."""
    cache_key = None
    if (
        not search
        and (not category or category == "all")
        and (not brand or brand == "all")
        and (not status or status == "all")
        and not verified
        and not include_non_active
    ):
        sort_key = sort or "default"
        cache_key = f"catalog:list:{sort_key}"
        cached = cache_service.cache_get(cache_key)
        if cached is not None:
            return cached

    where_sql, params = _build_products_filter_sql(
        search=search,
        category=category,
        brand=brand,
        status=status,
        verified=verified,
        include_non_active=include_non_active,
    )
    order_sql = _order_clause(sort)
    query = f"SELECT * FROM products WHERE {where_sql} {order_sql}"

    with _db_session() as conn:
        rows = conn.execute(query, params).fetchall()

    products = [format_product_row(r) for r in rows]
    if cache_key:
        cache_service.cache_set(cache_key, products)
    return products


def get_products_paginated(
    search: str = None,
    category: str = None,
    brand: str = None,
    sort: str = None,
    status: str = None,
    verified: str = None,
    include_non_active: bool = False,
    page: int = 1,
    per_page: int = 12,
) -> dict:
    """Server-side paginated product query returning items + pagination metadata."""
    safe_page = max(1, int(page or 1))
    safe_per_page = max(1, min(100, int(per_page or 12)))
    offset = (safe_page - 1) * safe_per_page

    where_sql, params = _build_products_filter_sql(
        search=search,
        category=category,
        brand=brand,
        status=status,
        verified=verified,
        include_non_active=include_non_active,
    )
    order_sql = _order_clause(sort)

    with _db_session() as conn:
        total = conn.execute(f"SELECT count(*) FROM products WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM products WHERE {where_sql} {order_sql} LIMIT ? OFFSET ?",
            [*params, safe_per_page, offset],
        ).fetchall()

    total_pages = max(1, (total + safe_per_page - 1) // safe_per_page)
    return {
        "items": [format_product_row(r) for r in rows],
        "total": total,
        "page": min(safe_page, total_pages),
        "per_page": safe_per_page,
        "total_pages": total_pages,
    }


def get_products_by_ids(product_ids: list, include_non_active: bool = False) -> list:
    clean_ids = []
    for pid in product_ids or []:
        try:
            clean_ids.append(int(pid))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return []

    placeholders = ",".join("?" for _ in clean_ids)
    status_clause = "" if include_non_active else "AND COALESCE(status, 'active') = 'active'"
    with _db_session() as conn:
        rows = conn.execute(
            f"SELECT * FROM products WHERE id IN ({placeholders}) {status_clause} ORDER BY id DESC",
            clean_ids,
        ).fetchall()
    return [format_product_row(r) for r in rows]


def get_product_by_id(product_id: int):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    return format_product_row(row) if row else None


def insert_product(data: dict, actor: str = "system") -> int:
    """Validates allowlisted fields, inserts product, records audit history, and invalidates Cache."""
    product_name = security_service.sanitize_text_field(data.get("product_name"), 200) or "Unnamed Product"
    brand = security_service.sanitize_text_field(data.get("brand"), 120) or "Unspecified"
    price = security_service.sanitize_text_field(data.get("price"), 60) or "Not Available"
    price_numeric = _compute_price_numeric(price)
    dimensions = security_service.sanitize_text_field(data.get("dimensions"), 120) or "Not Available"
    category = security_service.sanitize_text_field(data.get("category"), 100) or "General"
    model = security_service.sanitize_text_field(data.get("model"), 100) or None
    short_desc = security_service.sanitize_text_field(data.get("short_description"), 500)
    desc = security_service.sanitize_text_field(data.get("description"), 5000) or short_desc
    extraction_source = security_service.sanitize_text_field(data.get("extraction_source") or "manual", 60)
    status = security_service.normalize_product_status(data.get("status"), "active")

    safe_img_path, img_err = security_service.sanitize_catalog_image_path(data.get("image_path") or "")
    if img_err:
        raise ValueError(img_err)

    features_json = json.dumps(normalize_list(data.get("features")), ensure_ascii=False)
    specs_json = json.dumps(normalize_dict(data.get("specifications")), ensure_ascii=False)
    usp_json = json.dumps(normalize_list(data.get("selling_points")), ensure_ascii=False)
    tags_json = json.dumps(normalize_list(data.get("tags")), ensure_ascii=False)
    seo_title = security_service.sanitize_text_field(data.get("seo_title"), 120) or f"{product_name} - {brand}"
    seo_desc = security_service.sanitize_text_field(data.get("seo_description"), 300) or short_desc

    image_hash = security_service.sanitize_text_field(data.get("image_hash"), 64) or None
    ocr_text = security_service.sanitize_text_field(data.get("ocr_text"), 4000)
    ocr_source = security_service.sanitize_text_field(data.get("ocr_source"), 60)
    try:
        confidence_score = round(max(0.0, min(1.0, float(data.get("confidence_score") or 0.0))), 2)
    except (TypeError, ValueError):
        confidence_score = 0.0
    field_confidence_json = json.dumps(_normalize_float_dict(data.get("field_confidence")), ensure_ascii=False)
    verified_fields_json = json.dumps(normalize_list(data.get("verified_fields")), ensure_ascii=False)
    suggested_fields_json = json.dumps(normalize_list(data.get("suggested_fields")), ensure_ascii=False)

    is_verified = 1 if data.get("is_verified") else 0
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    verified_by = security_service.sanitize_text_field(actor, 64) if is_verified else None
    verified_at = now_str if is_verified else None

    try:
        quality_score = round(max(0.0, min(100.0, float(data.get("quality_score") or 0.0))), 1)
    except (TypeError, ValueError):
        quality_score = 0.0
    quality_notes_json = json.dumps(normalize_list(data.get("quality_notes")), ensure_ascii=False)

    with _db_session() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO products (
            product_name, brand, model, category, price, price_numeric, dimensions,
            short_description, description, features, specifications,
            selling_points, tags, seo_title, seo_description,
            image_path, image_hash, extraction_source, ocr_text, ocr_source,
            confidence_score, field_confidence, verified_fields, suggested_fields,
            is_verified, verified_by, verified_at, quality_score, quality_notes,
            status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            product_name, brand, model, category, price, price_numeric, dimensions,
            short_desc, desc, features_json, specs_json,
            usp_json, tags_json, seo_title, seo_desc,
            safe_img_path, image_hash, extraction_source, ocr_text, ocr_source,
            confidence_score, field_confidence_json, verified_fields_json, suggested_fields_json,
            is_verified, verified_by, verified_at, quality_score, quality_notes_json,
            status, now_str, now_str,
        ))
        product_id = cursor.lastrowid
        conn.commit()

    record_product_history(
        product_id,
        "created",
        actor,
        f"Created '{product_name}' ({status}) via {extraction_source}",
        {"status": status, "is_verified": bool(is_verified), "extraction_source": extraction_source},
    )
    cache_service.cache_invalidate_prefix("catalog:")
    return product_id


def update_product(product_id: int, data: dict, actor: str = "system") -> bool:
    """Updates allowlisted product attributes, records field diffs in history, and invalidates Cache."""
    existing = get_product_by_id(product_id)
    if not existing:
        return False

    product_name = security_service.sanitize_text_field(data.get("product_name", existing["product_name"]), 200) or existing["product_name"]
    brand = security_service.sanitize_text_field(data.get("brand", existing["brand"]), 120)
    price = security_service.sanitize_text_field(data.get("price", existing["price"]), 60)
    price_numeric = _compute_price_numeric(price)
    dimensions = security_service.sanitize_text_field(data.get("dimensions", existing["dimensions"]), 120)
    category = security_service.sanitize_text_field(data.get("category", existing.get("category", "General")), 100)
    model_val = data.get("model", existing.get("model"))
    model = security_service.sanitize_text_field(model_val, 100) if model_val else None
    short_desc = security_service.sanitize_text_field(data.get("short_description", existing.get("short_description", "")), 500)
    desc = security_service.sanitize_text_field(data.get("description", existing.get("description", "")), 5000)

    if "image_path" in data:
        safe_img_path, img_err = security_service.sanitize_catalog_image_path(data.get("image_path") or "")
        if img_err:
            raise ValueError(img_err)
    else:
        safe_img_path = existing.get("image_path", "")

    image_hash = (
        security_service.sanitize_text_field(data.get("image_hash"), 64) or None
        if "image_hash" in data
        else existing.get("image_hash")
    )
    if "quality_score" in data:
        try:
            quality_score = round(max(0.0, min(100.0, float(data.get("quality_score") or 0.0))), 1)
        except (TypeError, ValueError):
            quality_score = existing.get("quality_score", 0.0)
    else:
        quality_score = existing.get("quality_score", 0.0)
    quality_notes_list = (
        normalize_list(data.get("quality_notes"))
        if "quality_notes" in data
        else existing.get("quality_notes", [])
    )
    quality_notes_json = json.dumps(quality_notes_list, ensure_ascii=False)

    status = security_service.normalize_product_status(data.get("status", existing.get("status", "active")), "active")

    features = data.get("features")
    features_list = normalize_list(features) if features is not None else existing["features"]
    features_json = json.dumps(features_list, ensure_ascii=False)

    specs = data.get("specifications")
    specs_dict = normalize_dict(specs) if specs is not None else existing["specifications"]
    specs_json = json.dumps(specs_dict, ensure_ascii=False)

    usp = data.get("selling_points")
    usp_list = normalize_list(usp) if usp is not None else existing["selling_points"]
    usp_json = json.dumps(usp_list, ensure_ascii=False)

    tags = data.get("tags")
    tags_list = normalize_list(tags) if tags is not None else existing["tags"]
    tags_json = json.dumps(tags_list, ensure_ascii=False)

    seo_title = security_service.sanitize_text_field(data.get("seo_title", existing.get("seo_title", "")), 120)
    seo_desc = security_service.sanitize_text_field(data.get("seo_description", existing.get("seo_description", "")), 300)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if "is_verified" in data:
        is_verified = 1 if data.get("is_verified") else 0
        verified_by = security_service.sanitize_text_field(actor, 64) if is_verified else None
        verified_at = now_str if is_verified else None
    else:
        is_verified = 1 if existing.get("is_verified") else 0
        verified_by = existing.get("verified_by")
        verified_at = existing.get("verified_at")

    changes = {}
    for field, new_v in (
        ("product_name", product_name),
        ("brand", brand),
        ("model", model),
        ("category", category),
        ("price", price),
        ("dimensions", dimensions),
        ("short_description", short_desc),
        ("description", desc),
        ("features", features_list),
        ("specifications", specs_dict),
        ("selling_points", usp_list),
        ("tags", tags_list),
        ("seo_title", seo_title),
        ("seo_description", seo_desc),
        ("image_path", safe_img_path),
        ("status", status),
        ("is_verified", bool(is_verified)),
    ):
        if existing.get(field) != new_v:
            if isinstance(new_v, (list, dict)) or field in ("description", "short_description"):
                changes[field] = {"changed": True}
            else:
                changes[field] = {"from": existing.get(field), "to": new_v}

    with _db_session() as conn:
        conn.execute("""
        UPDATE products SET
            product_name = ?, brand = ?, model = ?, category = ?, price = ?, price_numeric = ?,
            dimensions = ?, short_description = ?, description = ?, features = ?, specifications = ?,
            selling_points = ?, tags = ?, seo_title = ?, seo_description = ?,
            image_path = ?, image_hash = ?, quality_score = ?, quality_notes = ?,
            status = ?, is_verified = ?, verified_by = ?, verified_at = ?, updated_at = ?
        WHERE id = ?
        """, (
            product_name, brand, model, category, price, price_numeric,
            dimensions, short_desc, desc, features_json, specs_json,
            usp_json, tags_json, seo_title, seo_desc,
            safe_img_path, image_hash, quality_score, quality_notes_json,
            status, is_verified, verified_by, verified_at, now_str, product_id,
        ))
        conn.commit()

    action = "verified" if ("is_verified" in changes and is_verified) else ("status_changed" if "status" in changes else "updated")
    summary = f"Updated fields: {', '.join(changes.keys())}" if changes else "Saved product details"
    record_product_history(product_id, action, actor, summary, changes)
    cache_service.cache_invalidate_prefix("catalog:")
    return True


def delete_product(product_id: int, actor: str = "system") -> bool:
    existing = get_product_by_id(product_id)
    if not existing:
        return False

    with _db_session() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM products WHERE id = ?", (product_id,))
        rows_affected = cursor.rowcount
        conn.commit()

    if rows_affected > 0:
        record_product_history(
            product_id,
            "deleted",
            actor,
            f"Deleted '{existing.get('product_name')}' (SKU #{product_id})",
            {"brand": existing.get("brand"), "category": existing.get("category"), "price": existing.get("price")},
        )
        cache_service.cache_invalidate_prefix("catalog:")
        return True
    return False


def bulk_update_products(product_ids: list, action: str, value: str = None, actor: str = "system") -> dict:
    """Executes atomic bulk operations (set_status, verify, unverify, set_category, set_brand, delete)."""
    clean_ids = []
    for pid in product_ids or []:
        try:
            clean_ids.append(int(pid))
        except (TypeError, ValueError):
            continue
    clean_ids = list(dict.fromkeys(clean_ids))
    if not clean_ids:
        return {"success": False, "updated": 0, "message": "No valid product IDs provided."}

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    affected = 0
    history_rows = []

    with _db_session() as conn:
        cur = conn.cursor()
        placeholders = ",".join("?" for _ in clean_ids)
        existing_rows = cur.execute(
            f"SELECT id, product_name FROM products WHERE id IN ({placeholders})",
            clean_ids,
        ).fetchall()
        found_ids = [r["id"] for r in existing_rows]
        if not found_ids:
            return {"success": False, "updated": 0, "message": "No matching products found."}

        found_ph = ",".join("?" for _ in found_ids)
        if action == "set_status":
            target_status = security_service.normalize_product_status(value, "active")
            cur.execute(
                f"UPDATE products SET status = ?, updated_at = ? WHERE id IN ({found_ph})",
                [target_status, now_str, *found_ids],
            )
            affected = cur.rowcount
            for pid in found_ids:
                history_rows.append((pid, "status_changed", actor, f"Bulk status set to {target_status}", json.dumps({"status": target_status}), now_str))
        elif action == "verify":
            cur.execute(
                f"UPDATE products SET is_verified = 1, verified_by = ?, verified_at = ?, updated_at = ? WHERE id IN ({found_ph})",
                [actor, now_str, now_str, *found_ids],
            )
            affected = cur.rowcount
            for pid in found_ids:
                history_rows.append((pid, "verified", actor, "Bulk marked as verified", json.dumps({"is_verified": True}), now_str))
        elif action == "unverify":
            cur.execute(
                f"UPDATE products SET is_verified = 0, verified_by = NULL, verified_at = NULL, updated_at = ? WHERE id IN ({found_ph})",
                [now_str, *found_ids],
            )
            affected = cur.rowcount
            for pid in found_ids:
                history_rows.append((pid, "updated", actor, "Bulk marked as needs review", json.dumps({"is_verified": False}), now_str))
        elif action == "set_category":
            new_cat = security_service.sanitize_text_field(value, 100)
            if not new_cat:
                return {"success": False, "updated": 0, "message": "Category name is required."}
            cur.execute(
                f"UPDATE products SET category = ?, updated_at = ? WHERE id IN ({found_ph})",
                [new_cat, now_str, *found_ids],
            )
            affected = cur.rowcount
            for pid in found_ids:
                history_rows.append((pid, "bulk_updated", actor, f"Bulk category set to '{new_cat}'", json.dumps({"category": new_cat}), now_str))
        elif action == "set_brand":
            new_brand = security_service.sanitize_text_field(value, 120)
            if not new_brand:
                return {"success": False, "updated": 0, "message": "Brand name is required."}
            cur.execute(
                f"UPDATE products SET brand = ?, updated_at = ? WHERE id IN ({found_ph})",
                [new_brand, now_str, *found_ids],
            )
            affected = cur.rowcount
            for pid in found_ids:
                history_rows.append((pid, "bulk_updated", actor, f"Bulk brand set to '{new_brand}'", json.dumps({"brand": new_brand}), now_str))
        elif action == "delete":
            for r in existing_rows:
                history_rows.append((r["id"], "deleted", actor, f"Bulk deleted '{r['product_name']}'", "{}", now_str))
            cur.execute(f"DELETE FROM products WHERE id IN ({found_ph})", found_ids)
            affected = cur.rowcount
        else:
            return {"success": False, "updated": 0, "message": f"Unsupported bulk action: {action}"}

        if history_rows:
            cur.executemany(
                "INSERT INTO product_history (product_id, action, actor, summary, changes_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                history_rows,
            )
        conn.commit()

    cache_service.cache_invalidate_prefix("catalog:")
    return {"success": True, "updated": affected, "message": f"Bulk action '{action}' applied to {affected} product(s)."}


def get_taxonomy_summary() -> dict:
    """Returns active/total counts for every category and brand."""
    with _db_session() as conn:
        cat_rows = conn.execute("""
        SELECT COALESCE(NULLIF(category, ''), 'General') AS name,
               count(*) AS total,
               sum(CASE WHEN COALESCE(status, 'active') = 'active' THEN 1 ELSE 0 END) AS active_count
        FROM products GROUP BY name ORDER BY total DESC, name ASC
        """).fetchall()
        brand_rows = conn.execute("""
        SELECT COALESCE(NULLIF(brand, ''), 'Unspecified') AS name,
               count(*) AS total,
               sum(CASE WHEN COALESCE(status, 'active') = 'active' THEN 1 ELSE 0 END) AS active_count
        FROM products GROUP BY name ORDER BY total DESC, name ASC
        """).fetchall()
    return {
        "categories": [dict(r) for r in cat_rows],
        "brands": [dict(r) for r in brand_rows],
    }


def rename_taxonomy(kind: str, old_name: str, new_name: str, actor: str = "system") -> dict:
    """Safely renames/merges a category or brand across all matching products."""
    col = "category" if kind == "category" else ("brand" if kind == "brand" else None)
    if not col:
        return {"success": False, "message": "Invalid taxonomy kind"}
    old_clean = security_service.sanitize_text_field(old_name, 120)
    new_clean = security_service.sanitize_text_field(new_name, 120)
    if not old_clean or not new_clean:
        return {"success": False, "message": "Both current and new names are required"}

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db_session() as conn:
        cur = conn.cursor()
        ids = [r[0] for r in cur.execute(f"SELECT id FROM products WHERE {col} = ?", (old_clean,)).fetchall()]
        if not ids:
            return {"success": False, "message": f"No products found with {col} '{old_clean}'"}
        cur.execute(f"UPDATE products SET {col} = ?, updated_at = ? WHERE {col} = ?", (new_clean, now_str, old_clean))
        affected = cur.rowcount
        cur.executemany(
            "INSERT INTO product_history (product_id, action, actor, summary, changes_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [(pid, "updated", actor, f"Renamed {col} '{old_clean}' -> '{new_clean}'", json.dumps({col: {"from": old_clean, "to": new_clean}}), now_str) for pid in ids],
        )
        conn.commit()

    cache_service.cache_invalidate_prefix("catalog:")
    return {"success": True, "updated": affected, "message": f"Renamed {col} '{old_clean}' to '{new_clean}' across {affected} product(s)."}


def get_catalog_stats() -> dict:
    """Computes real catalog statistics via Cache + Database."""
    cached = cache_service.cache_get("catalog:stats")
    if cached is not None:
        return cached

    with _db_session() as conn:
        cursor = conn.cursor()
        total_products = cursor.execute("SELECT count(*) FROM products WHERE COALESCE(status, 'active') = 'active'").fetchone()[0]
        all_products_count = cursor.execute("SELECT count(*) FROM products").fetchone()[0]
        draft_count = cursor.execute("SELECT count(*) FROM products WHERE status = 'draft'").fetchone()[0]
        archived_count = cursor.execute("SELECT count(*) FROM products WHERE status = 'archived'").fetchone()[0]
        verified_count = cursor.execute("SELECT count(*) FROM products WHERE COALESCE(status, 'active') = 'active' AND COALESCE(is_verified, 0) = 1").fetchone()[0]
        needs_review_count = cursor.execute("SELECT count(*) FROM products WHERE COALESCE(status, 'active') != 'archived' AND COALESCE(is_verified, 0) = 0").fetchone()[0]

        total_brands = cursor.execute(
            "SELECT count(DISTINCT brand) FROM products WHERE COALESCE(status, 'active') = 'active' AND brand IS NOT NULL AND brand != '' AND brand != 'Unspecified' AND brand != 'Unspecified Brand'"
        ).fetchone()[0]
        total_categories = cursor.execute(
            "SELECT count(DISTINCT category) FROM products WHERE COALESCE(status, 'active') = 'active' AND category IS NOT NULL AND category != ''"
        ).fetchone()[0]
        categories = [
            r[0] for r in cursor.execute(
                "SELECT DISTINCT category FROM products WHERE COALESCE(status, 'active') = 'active' AND category IS NOT NULL ORDER BY category ASC"
            ).fetchall() if r[0]
        ]
        brands = [
            r[0] for r in cursor.execute(
                "SELECT DISTINCT brand FROM products WHERE COALESCE(status, 'active') = 'active' AND brand IS NOT NULL AND brand NOT IN ('Unspecified', 'Unspecified Brand') ORDER BY brand ASC"
            ).fetchall() if r[0]
        ]
        cat_breakdown = [
            {"category": r[0] or "General", "count": r[1]}
            for r in cursor.execute(
                "SELECT COALESCE(NULLIF(category, ''), 'General') AS cat, count(*) AS cnt FROM products WHERE COALESCE(status, 'active') = 'active' GROUP BY cat ORDER BY cnt DESC LIMIT 8"
            ).fetchall()
        ]
        avg_conf_row = cursor.execute(
            "SELECT AVG(confidence_score) FROM products WHERE confidence_score > 0"
        ).fetchone()
        avg_conf = round(float(avg_conf_row[0] or 0.0), 2)

        ai_enriched = cursor.execute(
            "SELECT count(*) FROM products WHERE extraction_source LIKE 'gemini%' OR extraction_source LIKE 'groq%' OR extraction_source = 'ai'"
        ).fetchone()[0]
        total_inquiries = cursor.execute("SELECT count(*) FROM inquiries").fetchone()[0]
        total_orders = cursor.execute("SELECT count(*) FROM orders").fetchone()[0]

    stats = {
        "total_products": total_products,
        "all_products_count": all_products_count,
        "draft_count": draft_count,
        "archived_count": archived_count,
        "verified_count": verified_count,
        "needs_review_count": needs_review_count,
        "total_brands": total_brands,
        "total_categories": total_categories,
        "categories": categories,
        "brands": brands,
        "category_breakdown": cat_breakdown,
        "avg_confidence": avg_conf,
        "ai_enriched_count": ai_enriched,
        "export_ready_count": total_products,
        "total_inquiries": total_inquiries,
        "total_orders": total_orders,
    }
    cache_service.cache_set("catalog:stats", stats)
    return stats
