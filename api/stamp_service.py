import os
from flask import Flask, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash
from stamp_upload import upload_bp
from stamp_queries import query_bp

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "stamp-lakehouse-secret-key-2027-prod")

USERS = {
    os.getenv("ADMIN_USER", "admin"): {
        "password_hash": generate_password_hash(os.getenv("ADMIN_PASSWORD", "Admin@123")),
        "role": "admin",
        "display_name": "Administrator",
    },
    os.getenv("VIEWER_USER", "viewer"): {
        "password_hash": generate_password_hash(os.getenv("VIEWER_PASSWORD", "Viewer@123")),
        "role": "viewer",
        "display_name": "Catalog Viewer",
    },
}

ADMIN_ONLY_PREFIXES = ("/upload", "/upload-batch", "/update/", "/delete/", "/rotate/", "/bulk-update")

@app.before_request
def enforce_rbac():
    path = request.path or ""
    if path in ("/login", "/logout", "/me"):
        return None
    user = session.get("user")
    if not user:
        return jsonify({"error": "Authentication required"}), 401
    if any(path.startswith(p) for p in ADMIN_ONLY_PREFIXES) and user.get("role") != "admin":
        return jsonify({"error": "Admin privileges required for this action"}), 403
    return None

@app.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    acct = USERS.get(username)
    if not acct or not check_password_hash(acct["password_hash"], password):
        return jsonify({"error": "Invalid username or password"}), 401
    session["user"] = {
        "username": username,
        "role": acct["role"],
        "display_name": acct["display_name"],
    }
    return jsonify({"status": "ok", "user": session["user"]})

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"status": "ok"})

@app.route("/me", methods=["GET"])
def current_user():
    user = session.get("user")
    if not user:
        return jsonify({"authenticated": False}), 401
    return jsonify({"authenticated": True, "user": user})

app.register_blueprint(upload_bp)
app.register_blueprint(query_bp)
