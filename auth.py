"""Optional multi-user authentication, session tokens, and per-workspace authorization."""
import hashlib
import hmac
import os
import secrets
import time

from flask import Blueprint, abort, g, jsonify, request

SESSION_COOKIE = "folio_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600

auth_bp = Blueprint("auth_bp", __name__)


def _app():
    import app as app_mod

    return app_mod


def is_auth_enabled():
    flag = os.environ.get("FOLIO_AUTH_ENABLED", "").strip().lower()
    mode = os.environ.get("FOLIO_AUTH_MODE", "").strip().lower()
    return flag in ("1", "true", "yes", "on") or mode in ("multiuser", "auth", "shared")


def allowed_hosts():
    raw = os.environ.get("FOLIO_ALLOWED_HOSTS", "").strip()
    base = {"localhost", "127.0.0.1"}
    if not raw:
        return base
    for host in raw.split(","):
        cleaned = host.strip().lower()
        if cleaned:
            base.add(cleaned)
    return base


def hash_password(password, salt_bytes=None):
    salt = salt_bytes if salt_bytes is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return digest.hex(), salt.hex()


def verify_password(password, expected_hash, salt_hex):
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    digest, _ = hash_password(password, salt)
    return hmac.compare_digest(digest, expected_hash)


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_session_token(req):
    authz = req.headers.get("Authorization", "").strip()
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return (req.cookies.get(SESSION_COOKIE) or "").strip()


def get_authenticated_user(conn, req):
    token = extract_session_token(req)
    if not token:
        return None
    now = int(time.time())
    row = conn.execute(
        "select u.id, u.username, u.role, s.expires "
        "from user_session s join user u on u.id=s.user_id "
        "where s.token_hash=? and s.expires>? limit 1",
        (hash_token(token), now),
    ).fetchone()
    if not row:
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def create_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = now + SESSION_TTL_SECONDS
    conn.execute(
        "insert into user_session(user_id, token_hash, expires, created) values(?,?,?,?)",
        (user_id, hash_token(token), expires, now),
    )
    return token, expires


def user_has_workspace_access(conn, user_id, workspace_id):
    if user_id is None:
        return False
    row = conn.execute(
        "select 1 from work w where w.id=? and ("
        "w.owner_id=? or exists(select 1 from workspace_member m where m.w=w.id and m.user_id=?)"
        ") limit 1",
        (workspace_id, user_id, user_id),
    ).fetchone()
    return row is not None


def _session_cookie_args(expires):
    return dict(
        httponly=True,
        samesite="Lax",
        secure=(request.scheme == "https"),
        max_age=SESSION_TTL_SECONDS,
    )


@auth_bp.get("/api/auth/me")
def auth_me():
    enabled = is_auth_enabled()
    user = getattr(g, "current_user", None)
    if enabled and user is None:
        with _app().db() as c:
            user = get_authenticated_user(c, request)
    return jsonify(auth_enabled=enabled, authenticated=bool(user), user=user)


@auth_bp.post("/api/auth/register")
def auth_register():
    data = request.json or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if len(username) < 3 or len(username) > 64 or not username.replace("_", "").replace("-", "").replace(".", "").isalnum():
        abort(400, "Username must be 3 to 64 alphanumeric, '_', '-', or '.' characters.")
    if len(password) < 8 or len(password) > 256:
        abort(400, "Password must be 8 to 256 characters.")
    pwd_hash, salt_hex = hash_password(password)
    now = int(time.time())
    app_mod = _app()
    with app_mod.db() as c:
        existing = c.execute("select 1 from user where lower(username)=lower(?)", (username,)).fetchone()
        if existing:
            abort(409, "Username already registered.")
        uid = c.execute(
            "insert into user(username, password_hash, salt, role, created) values(?,?,?,'member',?)",
            (username, pwd_hash, salt_hex, now),
        ).lastrowid
        ws_id = c.execute(
            "insert into work(name, owner_id) values(?, ?)",
            (f"{username}'s workspace", uid),
        ).lastrowid
        c.execute(
            "insert into workspace_member(w, user_id, role, created) values(?,?, 'owner', ?)",
            (ws_id, uid, now),
        )
        token, expires = create_session(c, uid)
    resp = jsonify(
        ok=True,
        user={"id": uid, "username": username, "role": "member"},
        default_workspace_id=ws_id,
    )
    resp.set_cookie(SESSION_COOKIE, token, **_session_cookie_args(expires))
    return resp, 201


@auth_bp.post("/api/auth/login")
def auth_login():
    data = request.json or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not username or not password:
        abort(400, "Username and password are required.")
    app_mod = _app()
    with app_mod.db() as c:
        row = c.execute(
            "select id, username, password_hash, salt, role from user where lower(username)=lower(?)",
            (username,),
        ).fetchone()
        if not row or not verify_password(password, row["password_hash"], row["salt"]):
            abort(401, "Invalid username or password.")
        token, expires = create_session(c, row["id"])
        user = {"id": row["id"], "username": row["username"], "role": row["role"]}
    resp = jsonify(ok=True, user=user)
    resp.set_cookie(SESSION_COOKIE, token, **_session_cookie_args(expires))
    return resp


@auth_bp.post("/api/auth/logout")
def auth_logout():
    token = extract_session_token(request)
    if token:
        with _app().db() as c:
            c.execute("delete from user_session where token_hash=?", (hash_token(token),))
    resp = jsonify(ok=True)
    resp.delete_cookie(SESSION_COOKIE)
    return resp
