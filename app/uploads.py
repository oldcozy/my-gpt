"""대화에 붙이는 사진. 자료 폴더의 uploads/ 아래에 두고, 올린 사람만 볼 수 있다.

- 코덱스 작업 폴더(workdir)에는 두지 않는다. 그 폴더는 늘 비어 있어야 한다.
- 파일 이름은 우리가 만든 무작위 글자다. 사용자가 준 이름은 쓰지 않는다.
- 사진인지는 파일 머리글자로 확인한다(JPEG·PNG·WebP만).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import db
from app.config import get_settings

MAX_BYTES = 6 * 1024 * 1024
MAX_WAITING = 20  # 한 사람이 올려만 두고 아직 보내지 않은 사진(24시간 뒤 지워진다)
MAX_PER_MESSAGE = 4
ORPHAN_HOURS = 24  # 올리고 보내지 않은 사진은 이만큼 지나면 지운다


class UploadError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def folder() -> Path:
    path = get_settings().data_dir / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _kind(data: bytes) -> tuple[str, str] | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def save(user_id: int, data: bytes) -> str:
    if not data:
        raise UploadError("사진이 비어 있어요.")
    if len(data) > MAX_BYTES:
        raise UploadError("사진이 너무 커요. 6MB까지 올릴 수 있어요.", 413)
    kind = _kind(data)
    if kind is None:
        raise UploadError("사진(JPEG·PNG·WebP)만 올릴 수 있어요.")
    _clean_orphans()
    waiting = db.row("SELECT COUNT(*) AS n FROM uploads WHERE user_id=? AND message_id IS NULL", (user_id,))["n"]
    if waiting >= MAX_WAITING:
        raise UploadError("보내지 않은 사진이 너무 많아요. 먼저 보내거나 빼 주세요.", 429)
    upload_id = secrets.token_hex(16)
    (folder() / f"{upload_id}.{kind[0]}").write_bytes(data)
    db.run(
        "INSERT INTO uploads(id, user_id, ext, mime, created_at) VALUES(?, ?, ?, ?, ?)",
        (upload_id, user_id, kind[0], kind[1], db.now()),
    )
    return upload_id


def find(user_id: int, upload_id: str) -> dict:
    """그 사람이 올린 사진만 돌려준다. 남의 것은 없는 것으로 본다."""
    found = db.row("SELECT * FROM uploads WHERE id=? AND user_id=?", (str(upload_id), user_id))
    if not found:
        raise UploadError("사진을 찾지 못했어요.", 404)
    found["path"] = folder() / f"{found['id']}.{found['ext']}"
    return found


def claim(user_id: int, upload_ids: list[str]) -> list[dict]:
    """메시지에 붙일 사진들을 확인한다. 자기 것이고 아직 어디에도 안 붙은 것만 된다."""
    if len(upload_ids) > MAX_PER_MESSAGE:
        raise UploadError(f"사진은 한 번에 {MAX_PER_MESSAGE}장까지 보낼 수 있어요.")
    found = []
    for upload_id in dict.fromkeys(upload_ids):
        upload = find(user_id, upload_id)
        if upload["message_id"] is not None or not upload["path"].is_file():
            raise UploadError("사진을 찾지 못했어요.", 404)
        found.append(upload)
    return found


def attach(upload_ids: list[str], message_id: int) -> None:
    for upload_id in upload_ids:
        db.run("UPDATE uploads SET message_id=? WHERE id=?", (message_id, upload_id))


def by_message(conversation_id: int) -> dict[int, list[str]]:
    """대화의 메시지별 사진 id들."""
    rows = db.rows(
        "SELECT u.id, u.message_id FROM uploads u JOIN messages m ON m.id=u.message_id WHERE m.conversation_id=? ORDER BY u.rowid",
        (conversation_id,),
    )
    found: dict[int, list[str]] = {}
    for row in rows:
        found.setdefault(row["message_id"], []).append(row["id"])
    return found


def _remove(rows: list[dict]) -> None:
    for row in rows:
        try:
            (folder() / f"{row['id']}.{row['ext']}").unlink(missing_ok=True)
        except OSError:
            pass
        db.run("DELETE FROM uploads WHERE id=?", (row["id"],))


def delete_for_conversation(conversation_id: int) -> None:
    """대화를 지우기 전에 부른다. 그 대화에 붙은 사진 파일을 지운다."""
    _remove(
        db.rows(
            "SELECT u.id, u.ext FROM uploads u JOIN messages m ON m.id=u.message_id WHERE m.conversation_id=?",
            (conversation_id,),
        )
    )


def _clean_orphans() -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=ORPHAN_HOURS)).isoformat(timespec="seconds")
    _remove(db.rows("SELECT id, ext FROM uploads WHERE message_id IS NULL AND created_at < ?", (cutoff,)))


# ---------------------------------------------------------------- 내 그림(배경·프로필)
# 사용자가 직접 가진 그림을 올려 화면을 꾸민다. 사람마다 따로이고, 그 사람의 기기 모두에 보인다.

PERSONAL_KINDS = ("background", "avatar")


def _personal_kind(kind: str) -> str:
    if kind not in PERSONAL_KINDS:
        raise UploadError("그런 그림 자리는 없어요.", 404)
    return kind


def personal_versions(user_id: int) -> dict:
    """화면이 그림 주소 뒤에 붙일 값. 그림이 바뀌면 값도 바뀌어 새로 받아 간다. 없으면 None."""
    found = {row["kind"]: row["file"].split(".")[0][-8:] for row in db.rows("SELECT kind, file FROM personal_images WHERE user_id=?", (user_id,))}
    return {kind: found.get(kind) for kind in PERSONAL_KINDS}


def personal_find(user_id: int, kind: str) -> dict:
    found = db.row("SELECT * FROM personal_images WHERE user_id=? AND kind=?", (user_id, _personal_kind(kind)))
    if not found or not (folder() / found["file"]).is_file():
        raise UploadError("그림이 없어요.", 404)
    found["path"] = folder() / found["file"]
    return found


def personal_delete(user_id: int, kind: str) -> None:
    found = db.row("SELECT file FROM personal_images WHERE user_id=? AND kind=?", (user_id, _personal_kind(kind)))
    if not found:
        return
    try:
        (folder() / found["file"]).unlink(missing_ok=True)
    except OSError:
        pass
    db.run("DELETE FROM personal_images WHERE user_id=? AND kind=?", (user_id, kind))


def personal_save(user_id: int, kind: str, data: bytes) -> None:
    _personal_kind(kind)
    if not data:
        raise UploadError("그림이 비어 있어요.")
    if len(data) > MAX_BYTES:
        raise UploadError("그림이 너무 커요. 6MB까지 올릴 수 있어요.", 413)
    image = _kind(data)
    if image is None:
        raise UploadError("그림(JPEG·PNG·WebP)만 올릴 수 있어요.")
    personal_delete(user_id, kind)
    name = f"personal-{user_id}-{kind}-{secrets.token_hex(8)}.{image[0]}"
    (folder() / name).write_bytes(data)
    db.run(
        "INSERT INTO personal_images(user_id, kind, file, mime, updated_at) VALUES(?, ?, ?, ?, ?)",
        (user_id, kind, name, image[1], db.now()),
    )
