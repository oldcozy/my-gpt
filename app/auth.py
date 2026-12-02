"""계정과 로그인. (2단계까지는 로그인 없이 '나' 한 사람으로 돈다. 3단계에서 진짜 로그인으로 바꾼다.)"""

from __future__ import annotations

from app import db


def public(user: dict) -> dict:
    """화면에 줘도 되는 것만."""
    return {"id": user["id"], "username": user["username"], "name": user["name"], "is_admin": bool(user["is_admin"])}


def current_user() -> dict:
    user = db.row("SELECT * FROM users ORDER BY id LIMIT 1")
    if user is None:
        db.run(
            "INSERT INTO users(username, name, password_hash, is_admin, created_at) VALUES('me', '나', '', 1, ?)",
            (db.now(),),
        )
        user = db.row("SELECT * FROM users ORDER BY id LIMIT 1")
    return user  # type: ignore[return-value]
