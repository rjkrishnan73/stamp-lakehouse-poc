import os
from flask import Flask, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash
from stamp_helpers import get_db
from stamp_upload import upload_bp
from stamp_queries import query_bp

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "stamp-lakehouse-secret-key-2027-prod")

ADMIN_ONLY_PREFIXES = ("/upload", "/upload-batch", "/update/", "/delete/", "/rotate/", "/bulk-update", "/users")

def _ensure_users_table():
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS app_users (
            user_id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(64) NOT NULL UNIQUE,
            display_name VARCHAR(100) NOT NULL,
            role ENUM('admin', 'viewer') NOT NULL DEFAULT 'viewer',
            password_hash VARCHAR(255) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("SELECT COUNT(*) AS cnt FROM app_users")
    if cursor.fetchone()["cnt"] == 0:
        cursor.execute(
            "INSERT INTO app_users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
            ("admin", "Administrator", "admin", generate_password_hash(os.getenv("ADMIN_PASSWORD", "Admin@123"))),
        )
        cursor.execute(
            "INSERT INTO app_users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
            ("viewer", "Catalog Viewer", "viewer", generate_password_hash(os.getenv("VIEWER_PASSWORD", "Viewer@123"))),
        )
    conn.commit()
    cursor.close()
    conn.close()

try:
    _ensure_users_table()
except Exception as e:
    print(f"[Auth Init Warning] {e}", flush=True)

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
    _ensure_users_table()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT username, display_name, role, password_hash FROM app_users WHERE username = %s", (username,))
    acct = cursor.fetchone()
    cursor.close()
    conn.close()
    if not acct or not check_password_hash(acct["password_hash"], password):
        return jsonify({"error": "Invalid username or password"}), 401
    session["user"] = {
        "username": acct["username"],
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

@app.route("/change-password", methods=["POST"])
def change_own_password():
    user = session.get("user")
    data = request.get_json(silent=True) or {}
    old_pw = str(data.get("current_password", ""))
    new_pw = str(data.get("new_password", ""))
    if len(new_pw) < 6:
        return jsonify({"error": "New password must be at least 6 characters"}), 400

    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT password_hash FROM app_users WHERE username = %s", (user["username"],))
    row = cursor.fetchone()
    if not row or not check_password_hash(row["password_hash"], old_pw):
        cursor.close()
        conn.close()
        return jsonify({"error": "Current password is incorrect"}), 400

    cursor.execute(
        "UPDATE app_users SET password_hash = %s WHERE username = %s",
        (generate_password_hash(new_pw), user["username"]),
    )
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "ok", "message": "Password updated successfully"})

@app.route("/users", methods=["GET"])
def list_users():
    _ensure_users_table()
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id, username, display_name, role, created_at FROM app_users ORDER BY user_id ASC")
    users = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify(users)

@app.route("/users", methods=["POST"])
def create_user():
    _ensure_users_table()
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip().lower()
    display_name = str(data.get("display_name", "")).strip() or username.title()
    role = str(data.get("role", "viewer")).strip().lower()
    password = str(data.get("password", ""))

    if not username or len(username) < 3:
        return jsonify({"error": "Username must be at least 3 characters"}), 400
    if role not in ("admin", "viewer"):
        return jsonify({"error": "Role must be admin or viewer"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO app_users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
            (username, display_name, role, generate_password_hash(password)),
        )
        conn.commit()
    except Exception:
        cursor.close()
        conn.close()
        return jsonify({"error": f"Username '{username}' already exists"}), 409
    cursor.close()
    conn.close()
    return jsonify({"status": "created", "username": username, "role": role})

@app.route("/users/<username>/reset-password", methods=["POST"])
def admin_reset_password(username):
    data = request.get_json(silent=True) or {}
    new_pw = str(data.get("new_password", ""))
    if len(new_pw) < 6:
        return jsonify({"error": "New password must be at least 6 characters"}), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE app_users SET password_hash = %s WHERE username = %s",
        (generate_password_hash(new_pw), username),
    )
    updated = cursor.rowcount
    conn.commit()
    cursor.close()
    conn.close()
    if not updated:
        return jsonify({"error": "User not found"}), 404
    return jsonify({"status": "ok", "message": f"Password reset for '{username}'"})

@app.route("/users/<username>", methods=["DELETE"])
def delete_user(username):
    current = session.get("user", {}).get("username")
    if username == current or username == "admin":
        return jsonify({"error": "Cannot delete active session user or primary admin"}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM app_users WHERE username = %s", (username,))
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "deleted"})

app.register_blueprint(upload_bp)
app.register_blueprint(query_bp)
