"""
Catalog Studio - Main Application Entry Point
Clean, modular Flask application focused exclusively on AI-powered product catalog generation.
"""
import logging
import os
import secrets
import time
from logging.handlers import RotatingFileHandler
from flask import Flask, g, jsonify, redirect, render_template, request, send_from_directory, url_for
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
import database
from services import security_service
from routes.helpers import load_session_context, verify_mutation_csrf
from routes.auth_routes import auth_bp
from routes.ai_routes import ai_bp
from routes.product_routes import products_bp
from routes.export_routes import export_bp
from routes.admin_routes import admin_bp

os.makedirs(Config.UPLOAD_FOLDER, exist_ok=True)
os.makedirs(Config.LOG_DIR, exist_ok=True)

log_handlers = [logging.StreamHandler()]
if not Config.IS_SERVERLESS:
    log_handlers.append(
        RotatingFileHandler(
            os.path.join(Config.LOG_DIR, "catalog_app.log"),
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
    )

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=log_handlers,
)
logger = logging.getLogger("product_catalog.app")

app = Flask(__name__)
app.config.from_object(Config)
app.url_map.strict_slashes = False

if Config.TRUST_PROXY:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

CORS(
    app,
    resources={r"/api/*": {"origins": Config.ALLOWED_ORIGINS}},
    supports_credentials=True,
    allow_headers=["Content-Type", "X-CSRF-Token"],
    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
)

app.register_blueprint(auth_bp)
app.register_blueprint(ai_bp)
app.register_blueprint(products_bp)
app.register_blueprint(export_bp)
app.register_blueprint(admin_bp)

database.init_db()


# ==============================================================================
# REQUEST LIFECYCLE, SECURITY HEADERS & CENTRALIZED ERRORS
# ==============================================================================

@app.before_request
def before_request_security():
    g.request_started_at = time.monotonic()
    g.request_id = secrets.token_hex(6)
    load_session_context()

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        csrf_err = verify_mutation_csrf()
        if csrf_err is not None:
            return csrf_err


@app.after_request
def apply_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; "
        "base-uri 'self';"
    )
    if Config.SESSION_COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    if request.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", f"public, max-age={Config.CDN_STATIC_MAX_AGE}")
    else:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"

    if hasattr(g, "request_id"):
        response.headers["X-Request-ID"] = g.request_id
    if hasattr(g, "request_started_at"):
        elapsed_ms = round((time.monotonic() - g.request_started_at) * 1000, 2)
        response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
    return response


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.is_json or (
        request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html
    )


@app.errorhandler(400)
def bad_request(error):
    if _wants_json():
        return jsonify({"success": False, "message": "Bad request payload."}), 400
    return render_template("404.html"), 400


@app.errorhandler(404)
def not_found(error):
    if _wants_json():
        return jsonify({"success": False, "message": "Endpoint or resource not found."}), 404
    return render_template("404.html"), 404


@app.errorhandler(405)
def method_not_allowed(error):
    return jsonify({"success": False, "message": "Method not allowed."}), 405


@app.errorhandler(413)
def payload_too_large(error):
    return jsonify({"success": False, "message": "Uploaded file exceeds the 16 MB maximum limit."}), 413


@app.errorhandler(500)
def internal_error(error):
    logger.error(f"Unhandled error: {error}", exc_info=True)
    if _wants_json():
        return jsonify({"success": False, "message": "Internal server error."}), 500
    return render_template("500.html"), 500


@app.errorhandler(HTTPException)
def handle_http_exception(error):
    if _wants_json():
        return jsonify({"success": False, "message": error.description or "Request error."}), error.code
    return render_template("404.html"), error.code


# ==============================================================================
# HEALTH CHECKS & STATIC ASSETS
# ==============================================================================

@app.route("/healthz", methods=["GET"])
def healthz():
    return jsonify({"status": "ok"}), 200


@app.route("/readyz", methods=["GET"])
def readyz():
    try:
        with database._db_session() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ready"}), 200
    except Exception:
        return jsonify({"status": "unavailable"}), 503


@app.route("/favicon.ico", methods=["GET"])
def favicon():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="7" fill="#18181b"/>'
        '<path d="M9 10h14M9 16h10M9 22h7" stroke="#ffffff" stroke-width="2.5" stroke-linecap="round"/>'
        '</svg>'
    )
    return svg, 200, {"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400"}


@app.route("/static/uploads/<path:filename>")
def serve_uploaded_asset(filename):
    ok_runtime, _ = security_service.is_safe_contained_path(Config.UPLOAD_FOLDER, filename)
    if ok_runtime:
        runtime_path = os.path.join(Config.UPLOAD_FOLDER, os.path.basename(filename))
        if os.path.isfile(runtime_path):
            return send_from_directory(Config.UPLOAD_FOLDER, os.path.basename(filename), max_age=Config.CDN_STATIC_MAX_AGE)
    ok_bundled, _ = security_service.is_safe_contained_path(Config.BUNDLED_UPLOAD_FOLDER, filename)
    if ok_bundled:
        bundled_path = os.path.join(Config.BUNDLED_UPLOAD_FOLDER, os.path.basename(filename))
        if os.path.isfile(bundled_path):
            return send_from_directory(Config.BUNDLED_UPLOAD_FOLDER, os.path.basename(filename), max_age=Config.CDN_STATIC_MAX_AGE)
    return jsonify({"success": False, "message": "Image not found."}), 404


@app.route("/static/js/admin.js")
def serve_admin_js():
    if not g.current_user or g.current_user.get("role") != "admin":
        return jsonify({"success": False, "message": "Administrator privileges required."}), 403
    return send_from_directory(os.path.join(Config.BASE_DIR, "static", "js"), "admin.js", max_age=0)


# ==============================================================================
# FRONTEND PAGE ROUTES (STRICTLY ROLE-GATED)
# ==============================================================================

def _page_context(active_page: str) -> dict:
    csrf = g.session_record["csrf_token"] if g.session_record else security_service.generate_guest_csrf_token()
    settings = database.get_system_settings()
    return {
        "current_user": g.current_user,
        "csrf_token": csrf,
        "settings": settings,
        "active_page": active_page,
        "app_version": Config.APP_VERSION,
    }


@app.route("/login", methods=["GET"])
def login_page():
    if g.current_user:
        return redirect(url_for("workspace_page"))
    return render_template("auth.html", auth_mode="login", **_page_context("login"))


@app.route("/register", methods=["GET"])
def register_page():
    if g.current_user:
        return redirect(url_for("workspace_page"))
    return render_template("auth.html", auth_mode="register", **_page_context("register"))


@app.route("/forgot-password", methods=["GET"])
def forgot_password_page():
    if g.current_user:
        return redirect(url_for("workspace_page"))
    return render_template("auth.html", auth_mode="forgot", **_page_context("forgot"))


@app.route("/reset-password", methods=["GET"])
def reset_password_page():
    if g.current_user:
        return redirect(url_for("workspace_page"))
    return render_template(
        "auth.html",
        auth_mode="reset",
        reset_email=request.args.get("email", ""),
        reset_token=request.args.get("token", ""),
        **_page_context("reset"),
    )


@app.route("/", methods=["GET"])
def workspace_page():
    if not g.current_user:
        return redirect(url_for("login_page"))
    edit_id = request.args.get("product_id", "")
    return render_template("workspace.html", edit_product_id=edit_id, **_page_context("generate"))


@app.route("/catalog", methods=["GET"])
def catalog_page():
    if not g.current_user:
        return redirect(url_for("login_page"))
    return render_template("catalog.html", **_page_context("catalog"))


@app.route("/account", methods=["GET"])
def account_page():
    if not g.current_user:
        return redirect(url_for("login_page"))
    return render_template("account.html", **_page_context("account"))


@app.route("/admin", methods=["GET"])
def admin_page():
    if not g.current_user:
        return redirect(url_for("login_page"))
    if g.current_user.get("role") != "admin":
        return redirect(url_for("workspace_page"))
    return render_template("admin.html", **_page_context("admin"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "127.0.0.1")
    debug_mode = os.environ.get("FLASK_DEBUG", "False").lower() in ("true", "1")
    print(f"Starting Catalog Studio on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug_mode)
