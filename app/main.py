"""My GPT 백엔드. 화면(app/static)까지 여기서 내준다."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import auth, changes, chat, db, memory, persona, uploads
from app.brain import make_brain
from app.brain.base import BrainError
from app.chat import ChatError, ChatService
from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("mygpt")

STATIC = Path(__file__).parent / "static"
PING_SECONDS = 15.0  # 답을 기다리는 동안 연결이 끊기지 않게 보내는 빈 신호 간격
# 비밀번호 확인(scrypt)은 무겁다. 서버가 멈추지 않게 다른 스레드에서, 한 번에 두 개까지만 한다.
PASSWORD_WORK = asyncio.Semaphore(2)


async def password_work(function, *args, **kwargs):
    async with PASSWORD_WORK:
        return await asyncio.to_thread(function, *args, **kwargs)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    db.init(settings.db_path)
    brain = make_brain(settings)
    app.state.brain = brain
    app.state.brain_flag = None
    app.state.memories = memory.MemoryService(brain)
    app.state.chat = ChatService(brain, app.state.memories)
    # 두뇌를 미리 띄워 둔다. 못 띄워도 앱은 켜진다(화면에서 이유를 보여 준다).
    warm = asyncio.create_task(_warm(brain))
    try:
        yield
    finally:
        warm.cancel()
        await app.state.chat.shutdown()
        await app.state.memories.shutdown()
        await brain.stop()


async def _warm(brain) -> None:
    try:
        await brain.start()
    except Exception as exc:  # noqa: BLE001
        logger.warning("두뇌를 미리 띄우지 못했어요: %s", exc)


app = FastAPI(title="My GPT", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class BodyLimit:
    """요청 몸통 크기를 읽으면서 센다. 넘으면 다 읽기 전에 413으로 끊는다(메모리를 지키려고).
    사진을 올리는 주소만 사진 한도까지, 나머지는 글(JSON) 한도까지 받는다."""

    TEXT_BYTES = 256 * 1024
    IMAGE_BYTES = uploads.MAX_BYTES + 64 * 1024

    class TooBig(HTTPException):
        # FastAPI가 몸통을 읽다 난 다른 오류는 400으로 바꿔 버리므로, HTTPException으로 올려 413을 지킨다
        def __init__(self):
            super().__init__(413, "너무 커요. 사진은 6MB까지 올릴 수 있어요.")

    def __init__(self, inner):
        self.inner = inner

    def limit(self, path: str) -> int:
        return self.IMAGE_BYTES if path == "/api/uploads" or path.startswith("/api/personal/") else self.TEXT_BYTES

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.inner(scope, receive, send)
        limit = self.limit(scope["path"])
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > limit):
            return await self.refuse(send, 413 if length.isdigit() else 400)
        seen = 0
        started = False

        async def counted_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise self.TooBig
            return message

        async def watched_send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.inner(scope, counted_receive, watched_send)
        except self.TooBig:
            if not started:
                await self.refuse(send, 413)

    @staticmethod
    async def refuse(send, status: int) -> None:
        text = "너무 커요. 사진은 6MB까지 올릴 수 있어요." if status == 413 else "요청이 이상해요."
        body = json.dumps({"message": text}, ensure_ascii=False).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


app.add_middleware(BodyLimit)


@app.exception_handler(BodyLimit.TooBig)
async def too_big(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"message": exc.detail}, status_code=413)


@app.exception_handler(ChatError)
@app.exception_handler(auth.AuthError)
@app.exception_handler(memory.MemoryProblem)
@app.exception_handler(uploads.UploadError)
async def friendly_error(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"message": str(exc)}, status_code=exc.status)  # type: ignore[attr-defined]


@app.middleware("http")
async def guard(request: Request, call_next):
    """바꾸는 요청은 우리 화면에서 온 것만 받는다. 화면 파일은 늘 새것을 확인하게 한다."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and not auth.same_site(request):
        return JSONResponse({"message": "다른 곳에서 온 요청은 받지 않아요."}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


def service(request: Request) -> ChatService:
    return request.app.state.chat


def sse(events: AsyncIterator[dict]) -> StreamingResponse:
    """사건을 SSE 형식으로 흘려보낸다. 조용할 때는 빈 신호를 보내 연결을 지킨다."""

    async def body() -> AsyncIterator[bytes]:
        iterator = events.__aiter__()
        pending: asyncio.Future | None = None
        try:
            while True:
                if pending is None:
                    pending = asyncio.ensure_future(iterator.__anext__())
                done, _ = await asyncio.wait({pending}, timeout=PING_SECONDS)
                if not done:
                    yield b": ping\n\n"
                    continue
                try:
                    event = pending.result()
                except StopAsyncIteration:
                    return
                finally:
                    pending = None
                yield ("data: " + json.dumps(event, ensure_ascii=False) + "\n\n").encode("utf-8")
        finally:
            if pending is not None:
                pending.cancel()
                # 취소가 실제로 끝난 뒤에 닫아야 "aclose(): already running"이 나지 않는다.
                try:
                    await pending
                except (asyncio.CancelledError, StopAsyncIteration, Exception):
                    pass
            await iterator.aclose()

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)


# ---------------------------------------------------------------- 상태


@app.get("/health")
async def health() -> dict:
    """감시용. 앱이 켜져 있으면 200. 두뇌 상태는 /api/status에서 본다."""
    return {"ok": True}


BRAIN_FLAG_SECONDS = 60.0  # 감시용 코덱스 로그인 값을 다시 묻는 간격


@app.get("/health/brain.txt")
async def health_brain(request: Request) -> Response:
    """노트북 감시용. 첫 줄: 1 코덱스 로그인됨, 0 풀림, -1 모름. 로그인 없이 읽지만 Cloudflare를 거친 요청은 숨긴다.
    60초 캐시하고, 두뇌를 새로 켜지 않는다(떠 있지 않으면 -1)."""
    if "cf-connecting-ip" in request.headers or "cf-ray" in request.headers:
        raise HTTPException(404)
    cached = getattr(request.app.state, "brain_flag", None)
    now = time.monotonic()
    if cached and now - cached[0] < BRAIN_FLAG_SECONDS:
        value = cached[1]
    else:
        value = -1
        brain = request.app.state.brain
        running = getattr(brain, "is_running", None)
        if running is None or running():
            try:
                info = await brain.status()
                if info.get("logged_in"):
                    value = 1
                elif info.get("problem"):
                    value = -1  # 두뇌에 묻다 실패했으면 풀린 게 아니라 모르는 것
                else:
                    value = 0
            except Exception:  # noqa: BLE001
                value = -1
        request.app.state.brain_flag = (now, value)
    body = f"{value}\n# 1 코덱스 로그인됨, 0 풀림, -1 모름\n"
    return Response(body, media_type="text/plain", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- 로그인


@app.post("/api/login")
async def login(request: Request, response: Response, username: str = Body(), password: str = Body()) -> dict:
    user, token = await password_work(
        auth.login, username, password, device=request.headers.get("user-agent", ""), place=auth.client_place(request)
    )
    auth.set_cookie(response, token)
    return {"user": auth.public(user)}


@app.post("/api/logout")
async def logout(request: Request, response: Response) -> dict:
    auth.logout(request, response)
    return {"ok": True}


@app.get("/api/me")
async def me(user: dict = Depends(auth.current_user)) -> dict:
    return {"user": auth.public(user), "personal": uploads.personal_versions(user["id"]), "web_search": get_settings().web_search}


@app.get("/api/changes")
async def unseen_changes(user: dict = Depends(auth.current_user)) -> dict:
    """아직 못 본 업데이트 소식."""
    return {"changes": changes.unseen_for(user["id"])}


@app.post("/api/changes/seen")
async def saw_changes(user: dict = Depends(auth.current_user)) -> dict:
    changes.mark_seen(user["id"])
    return {"ok": True}


@app.post("/api/password")
async def change_password(
    request: Request, current: str = Body(), new: str = Body(), user: dict = Depends(auth.current_user)
) -> dict:
    stored = db.row("SELECT password_hash FROM users WHERE id=?", (user["id"],))
    if not stored or not await password_work(auth.verify_password, current, stored["password_hash"]):
        raise auth.AuthError("지금 비밀번호가 맞지 않아요.", 400)
    await password_work(auth.set_password, user["id"], new, keep_token_hash=auth.current_token_hash(request))
    return {"ok": True}


@app.get("/api/status")
async def status(request: Request, user: dict = Depends(auth.current_user)) -> dict:
    brain = request.app.state.brain
    info = await brain.status()
    if not user["is_admin"]:
        info.pop("account", None)
    limits = await brain.rate_limits() if info.get("logged_in") else None
    return {"brain": info, "limits": _limits(limits)}


def _limits(raw: dict | None) -> dict | None:
    if not raw:
        return None

    def window(item: dict | None) -> dict | None:
        if not item:
            return None
        return {"used_percent": item.get("usedPercent"), "minutes": item.get("windowDurationMins"), "resets_at": item.get("resetsAt")}

    return {"five_hours": window(raw.get("primary")), "week": window(raw.get("secondary")), "plan": raw.get("planType")}


# ---------------------------------------------------------------- 모델 고르기


@app.get("/api/models")
async def models(request: Request, user: dict = Depends(auth.current_user)) -> dict:
    settings = get_settings()
    found = await request.app.state.brain.models()
    default = settings.model or next((item["id"] for item in found if item["default"]), None)
    return {"models": found, "default_model": default, "default_effort": settings.effort or "medium"}


# ---------------------------------------------------------------- 대화


@app.get("/api/conversations")
async def conversations(user: dict = Depends(auth.current_user)) -> dict:
    return {"conversations": chat.list_conversations(user["id"])}


@app.post("/api/conversations")
async def new_conversation(user: dict = Depends(auth.current_user)) -> dict:
    return {"id": chat.create_conversation(user["id"])}


@app.get("/api/conversations/{conversation_id}")
async def conversation(conversation_id: int, request: Request, user: dict = Depends(auth.current_user)) -> dict:
    found = chat.conversation_of(user["id"], conversation_id)
    return {
        "id": found["id"],
        "title": found["title"],
        "model": found["model"],
        "effort": found["effort"],
        "messages": chat.messages_of(conversation_id),
        "live": conversation_id in service(request).live,
    }


@app.patch("/api/conversations/{conversation_id}")
async def rename_conversation(conversation_id: int, title: str = Body(embed=True), user: dict = Depends(auth.current_user)) -> dict:
    chat.conversation_of(user["id"], conversation_id)
    title = title.strip()[:60]
    if not title:
        raise ChatError("제목을 적어 주세요.")
    db.run("UPDATE conversations SET title=? WHERE id=?", (title, conversation_id))
    return {"ok": True}


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: int, request: Request, user: dict = Depends(auth.current_user)) -> dict:
    await service(request).delete(user, conversation_id)
    return {"ok": True}


@app.post("/api/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: int,
    request: Request,
    text: str = Body(""),
    images: list[str] = Body(default_factory=list),
    model: str | None = Body(None),
    effort: str | None = Body(None),
    user: dict = Depends(auth.current_user),
) -> StreamingResponse:
    chats = service(request)
    live = await chats.send(user, conversation_id, text, images, model, effort)
    return sse(chats.watch(live, with_start=True))


@app.get("/api/conversations/{conversation_id}/stream")
async def follow(conversation_id: int, request: Request, user: dict = Depends(auth.current_user)):
    """답하는 중인 대화를 다시 열었을 때 이어서 본다."""
    chat.conversation_of(user["id"], conversation_id)
    chats = service(request)
    live = chats.live.get(conversation_id)
    if live is None:
        return JSONResponse({"message": "답하는 중이 아니에요."}, status_code=404)
    return sse(chats.watch(live))


@app.post("/api/conversations/{conversation_id}/stop")
async def stop(conversation_id: int, request: Request, user: dict = Depends(auth.current_user)) -> dict:
    await service(request).stop(user, conversation_id)
    return {"ok": True}


# ---------------------------------------------------------------- 사진


@app.post("/api/uploads")
async def upload_image(request: Request, user: dict = Depends(auth.current_user)) -> dict:
    """사진 한 장을 올린다. 요청 몸통이 그대로 사진 파일이다."""
    return {"id": uploads.save(user["id"], await request.body())}  # 크기는 BodyLimit이 읽으면서 막는다


@app.get("/api/uploads/{upload_id}")
async def get_image(upload_id: str, user: dict = Depends(auth.current_user)) -> FileResponse:
    found = uploads.find(user["id"], upload_id)
    if not found["path"].is_file():
        raise uploads.UploadError("사진을 찾지 못했어요.", 404)
    return FileResponse(found["path"], media_type=found["mime"], headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- 내 그림(배경·프로필)


@app.get("/api/personal/{kind}")
async def get_personal(kind: str, user: dict = Depends(auth.current_user)) -> FileResponse:
    found = uploads.personal_find(user["id"], kind)
    return FileResponse(found["path"], media_type=found["mime"], headers={"Cache-Control": "private, max-age=31536000"})


@app.put("/api/personal/{kind}")
async def put_personal(kind: str, request: Request, user: dict = Depends(auth.current_user)) -> dict:
    """내 그림을 올린다. 요청 몸통이 그대로 그림 파일이다."""
    uploads.personal_save(user["id"], kind, await request.body())  # 크기는 BodyLimit이 읽으면서 막는다
    return {"personal": uploads.personal_versions(user["id"])}


@app.delete("/api/personal/{kind}")
async def delete_personal(kind: str, user: dict = Depends(auth.current_user)) -> dict:
    uploads.personal_delete(user["id"], kind)
    return {"personal": uploads.personal_versions(user["id"])}


# ---------------------------------------------------------------- 기억


@app.get("/api/memories")
async def memories(user: dict = Depends(auth.current_user)) -> dict:
    return {"memories": memory.list_memories(user["id"])}


@app.post("/api/memories")
async def add_memory(content: str = Body(embed=True), user: dict = Depends(auth.current_user)) -> dict:
    return {"id": memory.add_memory(user["id"], content)}


@app.patch("/api/memories/{memory_id}")
async def update_memory(memory_id: int, content: str = Body(embed=True), user: dict = Depends(auth.current_user)) -> dict:
    memory.update_memory(user["id"], memory_id, content)
    return {"ok": True}


@app.delete("/api/memories/{memory_id}")
async def delete_memory(memory_id: int, user: dict = Depends(auth.current_user)) -> dict:
    memory.delete_memory(user["id"], memory_id)
    return {"ok": True}


@app.post("/api/memories/tidy")
async def tidy_memories(request: Request, user: dict = Depends(auth.current_user)) -> dict:
    """지금 바로 기억을 정리한다(보통은 대화가 멈추면 알아서 한다)."""
    changed = await request.app.state.memories.start_tidy(user["id"])
    return {"changed": changed}


# ---------------------------------------------------------------- 설정


@app.get("/api/settings")
async def settings(user: dict = Depends(auth.current_admin)) -> dict:
    return {"personality": persona.personality(), "default_personality": persona.DEFAULT_PERSONALITY}


@app.put("/api/settings/personality")
async def set_personality(text: str = Body(embed=True), user: dict = Depends(auth.current_admin)) -> dict:
    text = text.strip()
    if not text:
        raise ChatError("성격 글을 적어 주세요.")
    if len(text) > persona.MAX_PERSONALITY_CHARS:
        raise ChatError(f"성격 글은 {persona.MAX_PERSONALITY_CHARS}자까지 쓸 수 있어요.")
    db.set_setting("personality", text)
    return {"ok": True}


# ---------------------------------------------------------------- 코덱스 로그인(관리자)


@app.get("/api/codex/login")
async def codex_login_state(request: Request, user: dict = Depends(auth.current_admin)) -> dict:
    return request.app.state.brain.login_state()


@app.post("/api/codex/login")
async def codex_login_start(request: Request, user: dict = Depends(auth.current_admin)) -> dict:
    try:
        return await request.app.state.brain.login_start()
    except BrainError as exc:
        raise ChatError(str(exc), 502) from exc


@app.delete("/api/codex/login")
async def codex_login_cancel(request: Request, user: dict = Depends(auth.current_admin)) -> dict:
    await request.app.state.brain.login_cancel()
    return {"ok": True}


@app.post("/api/codex/logout")
async def codex_logout(request: Request, user: dict = Depends(auth.current_admin)) -> dict:
    try:
        await request.app.state.brain.logout()
    except BrainError as exc:
        raise ChatError(str(exc), 502) from exc
    return {"ok": True}


# 화면. 맨 뒤에 둬서 위의 주소들이 먼저 잡히게 한다.
# 휴대폰 브라우저·Cloudflare가 옛 화면 파일을 들고 있지 않게, 화면 파일 주소에 내용으로 만든 버전을 붙인다.
# 파일이 바뀌면 주소가 바뀌니 새로 받는다(index.html과 app.js 안의 주소만 바꿔서 내준다).
ASSET_VERSION = hashlib.sha256(b"".join(path.read_bytes() for path in sorted(STATIC.iterdir()) if path.is_file())).hexdigest()[:10]
VERSIONED = {
    "index.html": (('href="/style.css"', f'href="/style.css?v={ASSET_VERSION}"'), ('src="/app.js"', f'src="/app.js?v={ASSET_VERSION}"')),
    "app.js": (('from "/draw.js"', f'from "/draw.js?v={ASSET_VERSION}"'),),
}


def versioned(name: str, media_type: str) -> Response:
    text = (STATIC / name).read_text(encoding="utf-8")
    for old, new in VERSIONED[name]:
        text = text.replace(old, new)
    return Response(text, media_type=media_type, headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
async def index_page() -> Response:
    return versioned("index.html", "text/html; charset=utf-8")


@app.get("/app.js", include_in_schema=False)
async def app_script() -> Response:
    return versioned("app.js", "text/javascript; charset=utf-8")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
