"""
Shared authentication, authorization, CSRF, rate-limit, and request validation helpers.
"""
import hashlib
import logging
from functools import wraps
from urllib.parse import urlparse
from flask import g, jsonify, request
from werkzeug.exceptions import HTTPException

from config import Config
import database
from services import cache_service, security_service

logger = logging.getLogger("product_catalog.auth")


def get_client_ip() -> str:
    if Config.TRUST_PROXY:
        fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if fwd:
            return fwd
    return request.remote_addr or "127.0.0.1"


def get_client_user_agent() -> str:
    return request.headers.get("User-Agent") or "unknown"


def is_allowed_origin() -> bool:
    origin = request.headers.get("Origin")
    if origin:
        if origin in Config.ALLOWED_ORIGINS:
            return True
        try:
            if urlparse(origin).netloc == request.host:
                return True
        except Exception:
            pass
        return False

    referer = request.headers.get("Referer")
    if referer:
        try:
            parsed = urlparse(referer)
            ref_origin = f"{parsed.scheme}://{parsed.netloc}"
            if ref_origin in Config.ALLOWED_ORIGINS or parsed.netloc == request.host:
                return True
        except Exception:
            pass
        return False
    return True


def json_body():
    """Safely parses JSON body, returning (dict, error_message_or_None)."""
    if not request.data:
        return {}, None
    data = request.get_json(silent=True)
    if data is None:
        return None, "Malformed JSON request payload."
    if not isinstance(data, dict):
        return None, "JSON payload must be an object."
    return data, None


def verify_mutation_csrf():
    if not is_allowed_origin():
        return jsonify({"success": False, "message": "Cross-origin mutation rejected."}), 403
    provided_csrf = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if g.session_record:
        if not security_service.verify_csrf_token(g.session_record["csrf_token"], provided_csrf):
            return jsonify({"success": False, "message": "Invalid or missing CSRF token."}), 403
    else:
        if not security_service.verify_guest_csrf_token(provided_csrf):
            return jsonify({"success": False, "message": "Invalid or missing security token. Please refresh."}), 403
    return None


def load_session_context():
    g.current_user = None
    g.session_record = None
    g.raw_session_token = None
    token = request.cookies.get(Config.SESSION_COOKIE_NAME)
    if not token:
        return
    sess = cache_service.get_server_session(token, get_client_user_agent())
    if not sess:
        return
    user = database.get_user_by_id(sess["user_id"])
    if not user:
        return
    g.current_user = user
    g.session_record = sess
    g.raw_session_token = token


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not g.current_user:
            return jsonify({"success": False, "message": "Authentication required."}), 401
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not g.current_user:
            return jsonify({"success": False, "message": "Authentication required."}), 401
        if g.current_user.get("role") != "admin":
            return jsonify({"success": False, "message": "Administrator privileges required."}), 403
        return fn(*args, **kwargs)
    return wrapper


def rate_limit_guard(bucket: str, max_requests: int = 30, window_seconds: int = 60):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ident = f"user:{g.current_user['id']}" if g.current_user else f"ip:{get_client_ip()}"
            allowed, _, retry_after = cache_service.check_rate_limit(
                f"{bucket}:{ident}", max_requests=max_requests, window_seconds=window_seconds
            )
            if not allowed:
                return jsonify({
                    "success": False,
                    "message": f"Rate limit exceeded. Try again in {retry_after}s.",
                    "retry_after": retry_after,
                }), 429
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def can_access_product(product: dict, user: dict) -> bool:
    if not product or not user:
        return False
    return user.get("role") == "admin" or int(product.get("user_id") or 0) == int(user["id"])


def set_session_cookie(response, raw_token: str):
    response.set_cookie(
        Config.SESSION_COOKIE_NAME,
        raw_token,
        max_age=Config.PERMANENT_SESSION_LIFETIME,
        httponly=True,
        samesite="Lax",
        secure=Config.SESSION_COOKIE_SECURE,
        path="/",
    )


def clear_session_cookie(response):
    response.delete_cookie(Config.SESSION_COOKIE_NAME, path="/")


def request_dedup_key(user_id: int, action: str, payload_str: str) -> str:
    digest = hashlib.sha256(f"{user_id}:{action}:{payload_str}".encode("utf-8")).hexdigest()[:24]
    return f"dedup:{digest}"
