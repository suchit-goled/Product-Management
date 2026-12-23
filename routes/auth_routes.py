"""
Authentication Routes: Sign In, Create Account, Forgot Password, Reset Password, Logout, Account.
Public registration strictly creates USER accounts and never allows ADMIN elevation.
"""
from flask import Blueprint, g, jsonify, make_response, request
from config import Config
import database
from services import cache_service, security_service
from routes.helpers import (
    clear_session_cookie,
    get_client_ip,
    get_client_user_agent,
    json_body,
    login_required,
    rate_limit_guard,
    set_session_cookie,
)

auth_bp = Blueprint("auth_bp", __name__, url_prefix="/api/auth")


@auth_bp.route("/me", methods=["GET"])
def auth_me():
    if g.current_user:
        return jsonify({
            "authenticated": True,
            "user": g.current_user,
            "csrf_token": g.session_record["csrf_token"],
        })
    return jsonify({
        "authenticated": False,
        "user": None,
        "csrf_token": security_service.generate_guest_csrf_token(),
    })


@auth_bp.route("/register", methods=["POST"])
@rate_limit_guard("register", max_requests=10, window_seconds=300)
def register():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    # Public registration NEVER permits admin role
    res = database.create_user(
        username=data.get("username", ""),
        email=data.get("email", ""),
        password=data.get("password", ""),
        role="user",
    )
    if not res.get("success"):
        return jsonify(res), 400

    user = res["user"]
    raw_token, csrf_token = cache_service.create_server_session(
        user["id"], user["role"], get_client_ip(), get_client_user_agent()
    )
    resp = make_response(jsonify({
        "success": True,
        "user": user,
        "csrf_token": csrf_token,
        "redirect": "/",
        "message": "Account created successfully.",
    }), 201)
    set_session_cookie(resp, raw_token)
    return resp


@auth_bp.route("/login", methods=["POST"])
@rate_limit_guard("login", max_requests=15, window_seconds=300)
def login():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    res = database.authenticate_user(data.get("identifier", ""), data.get("password", ""))
    if not res.get("success"):
        return jsonify(res), 423 if res.get("locked") else 401

    if g.raw_session_token:
        cache_service.revoke_server_session(g.raw_session_token)

    user = res["user"]
    raw_token, csrf_token = cache_service.create_server_session(
        user["id"], user["role"], get_client_ip(), get_client_user_agent()
    )
    redirect_target = "/admin" if user["role"] == "admin" and data.get("prefer_admin") else "/"
    resp = make_response(jsonify({
        "success": True,
        "user": user,
        "csrf_token": csrf_token,
        "redirect": redirect_target,
        "message": "Signed in successfully.",
    }), 200)
    set_session_cookie(resp, raw_token)
    return resp


@auth_bp.route("/logout", methods=["POST"])
def logout():
    if g.raw_session_token:
        cache_service.revoke_server_session(g.raw_session_token)
    resp = make_response(jsonify({
        "success": True,
        "csrf_token": security_service.generate_guest_csrf_token(),
        "message": "Signed out.",
    }))
    clear_session_cookie(resp)
    return resp


@auth_bp.route("/forgot-password", methods=["POST"])
@rate_limit_guard("forgot_pw", max_requests=8, window_seconds=300)
def forgot_password():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    res = database.create_password_reset_token(data.get("email", ""))
    if not res.get("success"):
        return jsonify(res), 400

    payload = {"success": True, "message": res["message"]}
    # Only expose reset link directly when running locally without external mail delivery
    if res.get("token") and not Config.IS_SERVERLESS:
        payload["reset_url"] = f"/reset-password?email={res['email']}&token={res['token']}"
    return jsonify(payload), 200


@auth_bp.route("/reset-password", methods=["POST"])
@rate_limit_guard("reset_pw", max_requests=10, window_seconds=300)
def reset_password():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    res = database.reset_password_with_token(
        email=data.get("email", ""),
        raw_token=data.get("token", ""),
        new_password=data.get("new_password", ""),
    )
    return jsonify(res), 200 if res.get("success") else 400


@auth_bp.route("/change-password", methods=["POST"])
@login_required
def change_password():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    res = database.change_user_password(
        user_id=g.current_user["id"],
        current_password=data.get("current_password", ""),
        new_password=data.get("new_password", ""),
    )
    return jsonify(res), 200 if res.get("success") else 400
