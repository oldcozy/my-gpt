"""계정과 로그인.

- 비밀번호는 scrypt 해시로만 저장한다.
- 로그인하면 기기마다 세션을 하나씩 만든다. 그래서 한 계정으로 여러 기기에 로그인해도 서로 로그아웃되지 않는다.
- 세션 토큰은 쿠키(HttpOnly)에만 있고, DB에는 토큰의 해시만 둔다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response

from app import db
from app.config import get_settings

COOKIE = "mygpt_session"
SESSION_DAYS = 180  # 이만큼 안 쓰면 그 기기는 로그아웃된다
MIN_PASSWORD = 1  # 빈 비밀번호만 막는다(사용자가 길이 제한을 없애 달라고 함)
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
LOCK_SECONDS = 600  # 이 시간 안에
# 이만큼 틀리면 잠근다. 같은 곳(IP)에서 같은 아이디로 틀린 것을 기본으로 세서, 남이 내 아이디를 잠가 버릴 수 없게 한다.
# 한 곳에서 여러 아이디를 찔러 보거나, 여러 곳에서 한 아이디를 찔러 보는 것은 넉넉한 한도로 막는다.
MAX_FAILS = 5  # 같은 곳 + 같은 아이디
MAX_FAILS_PLACE = 20  # 같은 곳(아이디 상관없이)
MAX_FAILS_NAME = 50  # 같은 아이디(곳 상관없이)
MAX_FAIL_KEYS = 2000  # 틀린 기록을 이만큼만 들고 있는다(메모리)

_fails: dict[str, list[float]] = {}


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- 비밀번호


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    encode = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encode(salt)}${encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # 없는 아이디일 때도 같은 시간이 걸리게


def check_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError("비밀번호를 적어 주세요.", 400)


# ---------------------------------------------------------------- 계정


def public(user: dict) -> dict:
    """화면에 줘도 되는 것만."""
    return {"id": user["id"], "username": user["username"], "name": user["name"], "is_admin": bool(user["is_admin"])}


def add_user(username: str, name: str, password: str, is_admin: bool = False) -> int:
    username = username.strip().lower()
    if not username or not username.replace("_", "").replace("-", "").isalnum():
        raise AuthError("아이디는 영문·숫자·-·_ 만 쓸 수 있어요.", 400)
    check_new_password(password)
    if db.row("SELECT 1 FROM users WHERE username=?", (username,)):
        raise AuthError("이미 있는 아이디예요.", 400)
    return db.run(
        "INSERT INTO users(username, name, password_hash, is_admin, created_at) VALUES(?, ?, ?, ?, ?)",
        (username, name.strip() or username, hash_password(password), int(is_admin), db.now()),
    )


def set_password(user_id: int, password: str, keep_token_hash: str | None = None) -> None:
    """비밀번호를 바꾸고 다른 기기를 로그아웃시킨다(keep_token_hash의 기기는 남긴다)."""
    check_new_password(password)
    db.run("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_id))
    db.run("DELETE FROM sessions WHERE user_id=? AND token_hash IS NOT ?", (user_id, keep_token_hash))


# ---------------------------------------------------------------- 로그인·세션


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _recent(key: str) -> int:
    now = time.monotonic()
    recent = [stamp for stamp in _fails.get(key, []) if now - stamp < LOCK_SECONDS]
    if recent:
        _fails[key] = recent
    else:
        _fails.pop(key, None)
    return len(recent)


def _fail_limits(name: str, place: str) -> dict[str, int]:
    return {f"both:{place}|{name}": MAX_FAILS, f"place:{place}": MAX_FAILS_PLACE, f"name:{name}": MAX_FAILS_NAME}


def _note_fail(keys: list[str]) -> None:
    if len(_fails) >= MAX_FAIL_KEYS:  # 지난 것부터 치우고, 그래도 많으면 오래된 것부터 버린다
        for key in list(_fails):
            _recent(key)
        while len(_fails) >= MAX_FAIL_KEYS:
            _fails.pop(next(iter(_fails)))
    now = time.monotonic()
    for key in keys:
        _fails.setdefault(key, []).append(now)


def client_place(request: Request) -> str:
    """요청을 보낸 곳. Cloudflare 터널 뒤에서는 모든 요청이 cloudflared에서 오므로 Cloudflare가 붙인 진짜 주소를 쓴다.
    앱 포트는 이 컴퓨터(127.0.0.1)와 터널에만 열려 있어서 바깥에서 이 헤더를 꾸며 넣을 수 없다."""
    return (request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?")[:64]


def login(username: str, password: str, device: str = "", place: str = "?") -> tuple[dict, str]:
    """맞으면 (사용자, 새 세션 토큰)을 돌려준다. 비밀번호 계산이 무거우니 다른 스레드에서 부른다."""
    key = username.strip().lower()[:64]
    limits = _fail_limits(key, place)
    if any(_recent(name) >= limit for name, limit in limits.items()):
        raise AuthError("여러 번 틀려서 잠시 잠겼어요. 10분 뒤에 다시 해 주세요.", 429)
    user = db.row("SELECT * FROM users WHERE username=?", (key,))
    ok = verify_password(password, user["password_hash"] if user else _DUMMY_HASH)
    if not user or not ok:
        _note_fail(list(limits))
        raise AuthError("아이디나 비밀번호가 맞지 않아요.")
    _fails.pop(f"both:{place}|{key}", None)
    token = secrets.token_urlsafe(32)
    stamp = db.now()
    db.run(
        "INSERT INTO sessions(token_hash, user_id, device, created_at, last_seen) VALUES(?, ?, ?, ?, ?)",
        (_token_hash(token), user["id"], device[:200], stamp, stamp),
    )
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
    db.run("DELETE FROM sessions WHERE last_seen < ?", (cutoff,))
    return user, token


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=get_settings().cookie_secure, path="/"
    )


def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        db.run("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
    response.delete_cookie(COOKIE, path="/")


def current_token_hash(request: Request) -> str | None:
    token = request.cookies.get(COOKIE)
    return _token_hash(token) if token else None


def current_user(request: Request) -> dict:
    """로그인한 사람. 아니면 401."""
    token_hash = current_token_hash(request)
    found = None
    if token_hash:
        found = db.row(
            "SELECT u.*, s.last_seen AS session_seen FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (token_hash,)
        )
    if not found:
        raise AuthError("로그인이 필요해요.")
    seen = datetime.fromisoformat(found.pop("session_seen"))
    now = datetime.now(timezone.utc)
    if now - seen > timedelta(days=SESSION_DAYS):
        db.run("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
        raise AuthError("로그인이 필요해요.")
    if now - seen > timedelta(minutes=5):  # 너무 자주 쓰지 않게
        db.run("UPDATE sessions SET last_seen=? WHERE token_hash=?", (db.now(), token_hash))
    found.pop("password_hash", None)
    return found


def current_admin(request: Request) -> dict:
    user = current_user(request)
    if not user["is_admin"]:
        raise AuthError("관리자만 할 수 있어요.", 403)
    return user


def same_site(request: Request) -> bool:
    """다른 사이트가 우리 주소로 몰래 보내는 요청을 막는다(바꾸는 요청에만 쓴다)."""
    site = request.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"):
        return False
    origin = request.headers.get("origin")
    if origin:
        host = origin.split("://", 1)[-1]
        if host != request.headers.get("host"):
            return False
    return True
