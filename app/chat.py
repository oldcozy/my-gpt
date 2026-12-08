"""대화 서비스. 메시지를 저장하고, 두뇌에게 묻고, 답 조각을 보는 사람들에게 나눠 준다.

답하기는 요청과 따로 도는 작업이다. 휴대폰 화면이 꺼져 연결이 끊겨도 답은 끝까지 받아 저장한다.
다시 열면 이어서 볼 수 있다.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import replace
from typing import AsyncIterator

from app import db, memory, persona, uploads
from app.brain.base import EFFORTS, Brain, Turn
from app.config import get_settings

logger = logging.getLogger("mygpt.chat")

TITLE_LENGTH = 30
# 한 번에 두뇌가 읽는 양(입력 토큰)이 이만큼을 넘으면, 최근 대화만 들고 새 스레드로 넘어간다.
# 코덱스는 메시지마다 그 스레드의 처음부터 다시 읽기 때문에, 이대로 두면 대화가 길수록 한도를 빨리 쓴다.
MAX_CONTEXT_TOKENS = 30000
CARRY_CHARS = 6000  # 넘어갈 때 들고 가는 최근 대화의 글자 수
SEARCH_CONTEXT_CHARS = 300  # 찾아볼 때 같이 알려 주는 바로 앞 질문의 글자 수
MAX_MESSAGE_CHARS = 8000
# 대화 두뇌가 웹에서 찾아봐야겠다고 할 때 답 맨 앞에 쓰는 표시(persona.RULES_WEB). 화면에는 보이지 않는다.
SEARCH_MARK = "[[찾아보기:"
MESSAGE_COLUMNS = "id, role, content, status, note, created_at"


class ChatError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class LiveTurn:
    """답하는 중인 차례 하나."""

    def __init__(self, conversation_id: int, assistant_id: int, user_message: dict, title: str):
        self.conversation_id = conversation_id
        self.assistant_id = assistant_id
        self.user_message = user_message
        self.title = title
        self.parts: list[str] = []
        self.watchers: set[asyncio.Queue] = set()
        self.thread_id: str | None = None
        self.task: asyncio.Task | None = None
        self.finished = False
        self.status = ""  # searching(웹에서 찾아보는 중) 등. 늦게 들어온 화면도 알 수 있게 들고 있는다.

    def publish(self, event: dict) -> None:
        if event["type"] == "status":
            self.status = event["status"]
        for queue in self.watchers:
            queue.put_nowait(event)


def conversation_of(user_id: int, conversation_id: int) -> dict:
    """그 사람의 대화만 돌려준다. 남의 대화는 없는 것으로 본다."""
    found = db.row("SELECT * FROM conversations WHERE id=? AND user_id=?", (conversation_id, user_id))
    if not found:
        raise ChatError("대화를 찾지 못했어요.", 404)
    return found


def list_conversations(user_id: int) -> list[dict]:
    return db.rows(
        "SELECT c.id, c.title, c.updated_at FROM conversations c WHERE c.user_id=? "
        "AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=c.id) ORDER BY c.updated_at DESC, c.id DESC",
        (user_id,),
    )


def create_conversation(user_id: int) -> int:
    stamp = db.now()
    return db.run("INSERT INTO conversations(user_id, created_at, updated_at) VALUES(?, ?, ?)", (user_id, stamp, stamp))


def messages_of(conversation_id: int) -> list[dict]:
    found = db.rows(f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE conversation_id=? ORDER BY id", (conversation_id,))
    images = uploads.by_message(conversation_id)
    for item in found:
        item["images"] = images.get(item["id"], [])
    return found


def message(message_id: int) -> dict | None:
    return db.row(f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE id=?", (message_id,))


def recent(history: list[dict], limit: int) -> list[dict]:
    """최근 대화를 글자 수 한도까지만 고른다."""
    picked: list[dict] = []
    used = 0
    for message in reversed(history):
        used += len(message["content"] or "") + 10
        if picked and used > limit:
            break
        picked.append(message)
    return list(reversed(picked))


def context_size(usage: dict) -> int:
    """이번에 두뇌가 읽은 양(입력 토큰). app-server와 exec의 이름이 다르다."""
    return int(usage.get("inputTokens") or usage.get("input_tokens") or 0)


class ChatService:
    def __init__(self, brain: Brain, memories: memory.MemoryService | None = None):
        self.brain = brain
        self.memories = memories
        self.live: dict[int, LiveTurn] = {}

    async def send(
        self,
        user: dict,
        conversation_id: int,
        text: str,
        image_ids: list[str] | None = None,
        web: bool = False,
        model: str | None = None,
        effort: str | None = None,
    ) -> LiveTurn:
        """사용자 말(과 사진)을 저장하고 답하기를 시작한다."""
        text = (text or "").strip()
        images = uploads.claim(user["id"], list(image_ids or []))
        if not text and not images:
            raise ChatError("보낼 말을 적어 주세요.")
        if web and not get_settings().web_search:
            raise ChatError("웹 검색이 꺼져 있어요.")
        if web and not text:
            raise ChatError("무엇을 찾아볼지 적어 주세요.")
        model, effort = await self._choice(model, effort)
        if len(text) > MAX_MESSAGE_CHARS:
            raise ChatError(f"한 번에 {MAX_MESSAGE_CHARS}자까지 보낼 수 있어요.")
        conversation = conversation_of(user["id"], conversation_id)
        if conversation_id in self.live:
            raise ChatError("아직 답하는 중이에요. 조금만 기다려 주세요.", 409)

        history = [m for m in messages_of(conversation_id) if m["status"] in ("done", "stopped") and (m["content"] or m["images"])]
        stamp = db.now()
        user_message_id = db.run(
            "INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?, 'user', ?, ?)", (conversation_id, text, stamp)
        )
        uploads.attach([image["id"] for image in images], user_message_id)
        assistant_id = db.run(
            "INSERT INTO messages(conversation_id, role, status, created_at) VALUES(?, 'assistant', 'streaming', ?)",
            (conversation_id, stamp),
        )
        title = conversation["title"] or text.replace("\n", " ")[:TITLE_LENGTH] or "사진"
        db.run("UPDATE conversations SET title=?, updated_at=?, model=?, effort=? WHERE id=?", (title, stamp, model, effort, conversation_id))
        conversation = {**conversation, "model": model, "effort": effort}

        user_message = {"id": user_message_id, "role": "user", "content": text, "status": "done", "note": "", "created_at": stamp,
                        "images": [image["id"] for image in images]}
        live = LiveTurn(conversation_id, assistant_id, user_message, title)
        self.live[conversation_id] = live
        paths = [str(image["path"]) for image in images]
        live.task = asyncio.create_task(self._run(live, user, conversation, text, history, paths, web))
        return live

    async def _choice(self, model: str | None, effort: str | None) -> tuple[str | None, str | None]:
        """화면에서 고른 모델·생각 깊이를 확인한다. 목록에 없는 것은 받지 않는다."""
        model = (model or "").strip() or None
        effort = (effort or "").strip() or None
        if effort and effort not in EFFORTS:
            raise ChatError("그런 생각 깊이는 없어요.")
        if model:
            found = next((item for item in await self.brain.models() if item["id"] == model), None)
            if found is None:
                raise ChatError("그 모델은 지금 쓸 수 없어요. 다른 모델을 골라 주세요.")
            if effort and effort not in found["efforts"]:
                effort = None
        return model, effort

    async def _search(self, live: LiveTurn, text: str, history: list[dict], query: str = "") -> str:
        """웹에서 찾아보기. 한 번짜리 스레드에서 찾아보고 요약만 돌려준다.

        대화 두뇌가 찾아봐야겠다고 표시했을 때(query) 부른다. (예전 화면이 보내는 web=True도 받는다.)
        찾은 페이지 내용은 그 한 번짜리 스레드에만 들어가고 남지 않는다. 대화 스레드에는 요약만 들어가서
        다음 메시지들이 무거워지지 않는다. 기억과 지난 대화는 넘기지 않는다(바로 앞 질문 한 줄만).
        """
        live.publish({"type": "status", "status": "searching"})
        before = next((m["content"] for m in reversed(history) if m["role"] == "user" and m["content"]), "")
        request = f"질문: {text}"
        if query:
            request += f"\n찾아볼 것: {query[:SEARCH_CONTEXT_CHARS]}"
        if before:
            request += f"\n(참고: 바로 앞에 물었던 것: {before[:SEARCH_CONTEXT_CHARS]})"
        found = ""
        async for event in self.brain.chat(Turn(text=request, base_instructions=persona.SEARCH_RULES, ephemeral=True, web=True, effort="low")):
            if event["type"] == "done":
                found = event["text"].strip()
            elif event["type"] == "error":
                logger.warning("웹에서 찾아보지 못했어요: %s", event["message"])
        live.publish({"type": "status", "status": "thinking"})
        if not found:
            return "[웹에서 찾은 내용]\n(찾아보지 못했어요. 찾지 못했다고 말하고 아는 만큼만 답해.)\n\n"
        return f"[웹에서 찾은 내용]\n{found}\n[웹에서 찾은 내용 끝]\n\n"

    @staticmethod
    async def _watch_search(events: AsyncIterator[dict], watch: bool) -> AsyncIterator[dict]:
        """답 맨 앞이 찾아보기 표시인지 본다. 표시면 답 대신 {"type": "search", "query": ...}를 낸다.

        답 첫 조각만 잠깐 들고 있다가, 표시가 아니면 바로 흘려보낸다(보통 첫 글자에서 갈린다).
        """
        if not watch:
            async for event in events:
                yield event
            return
        held, deciding = "", True
        async for event in events:
            kind = event["type"]
            if kind == "delta" and deciding:
                held += event["text"]
                head = held.lstrip()
                if head.startswith(SEARCH_MARK) or SEARCH_MARK.startswith(head):
                    continue  # 표시이거나 아직 모른다
                deciding = False
                yield {"type": "delta", "text": held}
            elif kind == "done":
                head = (event.get("text") or "").lstrip()
                if head.startswith(SEARCH_MARK):
                    if event.get("interrupted"):
                        yield {**event, "text": ""}
                        return
                    line = head[len(SEARCH_MARK):].split("\n", 1)[0]
                    yield {"type": "search", "query": line.split("]]", 1)[0].strip()}
                    return
                if deciding and held:
                    yield {"type": "delta", "text": held}
                yield event
                return
            else:
                yield event

    async def _run(self, live: LiveTurn, user: dict, conversation: dict, text: str, history: list[dict], images: list[str], web: bool = False) -> None:
        status, note = "error", "답하지 못했어요. 다시 해 주세요."
        stale_thread: str | None = None
        try:
            # 이름·기억은 새 스레드를 만들 때만 쓰인다(첫 메시지이거나, 지난 스레드를 못 살렸을 때)
            if self.memories and not conversation["thread_id"]:
                # 새 대화다. 지난 대화에서 아직 정리 못 한 기억을 마저 정리하고 시작한다.
                await self.memories.flush(user["id"], skip=live.conversation_id)
            memories = memory.contents(user["id"])
            base = persona.base_instructions(get_settings().web_search)
            rules_hash = hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]
            thread_id = conversation["thread_id"]
            if thread_id and conversation["rules_hash"] != rules_hash:
                # 성격 글이나 할 수 있는 일(웹 검색 등)이 바뀌었다. 옛 스레드는 옛 안내를 그대로 따르므로,
                # 지난 대화를 넣어 새 스레드로 갈아탄다. 그래야 하던 대화에도 바뀐 것이 바로 먹는다.
                stale_thread, thread_id = thread_id, None
            carry = history
            if thread_id and (conversation["context_tokens"] or 0) >= MAX_CONTEXT_TOKENS:
                # 대화가 길어졌다. 최근 대화만 들고 새 스레드로 넘어간다(오래된 세부와 지난 검색 결과는 두고 간다).
                stale_thread, thread_id = thread_id, None
                carry = recent(history, CARRY_CHARS)
                logger.info("대화 %s가 길어져(%s) 새 스레드로 넘어가요", live.conversation_id, conversation["context_tokens"])
            auto = get_settings().web_search and not web  # 두뇌가 찾아볼지 정한다(web=True는 단추가 있던 예전 화면)
            prompt = (await self._search(live, text, history)) + text if web else text
            turn = Turn(
                text=prompt,
                thread_id=thread_id,
                base_instructions=base,
                developer_instructions=persona.developer_instructions(user, memories),
                history=[{"role": m["role"], "content": m["content"]} for m in carry],
                images=images,
                model=conversation.get("model"),
                effort=conversation.get("effort"),
            )
            searched = web
            while True:
                query = None
                async for event in self._watch_search(self.brain.chat(turn), auto and not searched):
                    kind = event["type"]
                    if kind == "search":
                        query = event["query"]
                    elif kind == "thread":
                        live.thread_id = event["id"]
                        if event["id"] != conversation["thread_id"]:
                            # 새 스레드가 만들어졌다. 어떤 안내로 만들었는지도 같이 적어 둔다.
                            db.run("UPDATE conversations SET thread_id=?, rules_hash=? WHERE id=?", (event["id"], rules_hash, live.conversation_id))
                            if stale_thread:
                                await self._forget(stale_thread, live.conversation_id)
                                stale_thread = None
                    elif kind == "delta":
                        live.parts.append(event["text"])
                        live.publish({"type": "delta", "text": event["text"]})
                    elif kind == "status":
                        live.publish({"type": "status", "status": event["status"]})
                    elif kind == "done":
                        live.parts = [event["text"]]
                        used = context_size(event.get("usage") or {})
                        if used:
                            db.run("UPDATE conversations SET context_tokens=? WHERE id=?", (used, live.conversation_id))
                        status, note = ("stopped", "") if event.get("interrupted") else ("done", "")
                    elif kind == "error":
                        note = event["message"]
                if query is None:
                    break
                # 두뇌가 찾아봐야 한다고 했다(한 메시지에 한 번만). 찾아보고, 같은 스레드에 찾은 내용을 넣어 이어서 답하게 한다.
                searched = True
                found = await self._search(live, text, history, query)
                if live.thread_id:
                    turn = replace(turn, text=found + persona.AFTER_SEARCH, thread_id=live.thread_id, history=[], images=[])
                else:
                    turn = replace(turn, text=found + text)
        except asyncio.CancelledError:
            note = "답하는 중에 앱이 꺼졌어요."
            raise
        except Exception:  # noqa: BLE001
            logger.exception("답하는 중에 문제가 생겼어요")
        finally:
            db.run("UPDATE messages SET content=?, status=?, note=? WHERE id=?", ("".join(live.parts), status, note, live.assistant_id))
            db.run("UPDATE conversations SET updated_at=? WHERE id=?", (db.now(), live.conversation_id))
            live.finished = True
            self.live.pop(live.conversation_id, None)
            live.publish({"type": "error" if status == "error" else "done", "message": message(live.assistant_id)})
            if status == "done" and self.memories:
                try:
                    self.memories.after_turn(user["id"], live.conversation_id)
                except Exception:  # noqa: BLE001
                    logger.exception("기억 정리를 예약하지 못했어요")

    async def watch(self, live: LiveTurn, with_start: bool = False) -> AsyncIterator[dict]:
        """답하는 중인 차례를 따라 본다. 지금까지 온 글부터 준다."""
        queue: asyncio.Queue = asyncio.Queue()
        live.watchers.add(queue)
        try:
            if with_start:
                yield {"type": "start", "user_message": live.user_message, "assistant_id": live.assistant_id, "title": live.title}
            yield {"type": "snapshot", "assistant_id": live.assistant_id, "text": "".join(live.parts), "status": live.status}
            if live.finished:
                saved = message(live.assistant_id)
                yield {"type": "error" if saved and saved["status"] == "error" else "done", "message": saved}
                return
            while True:
                event = await queue.get()
                yield event
                if event["type"] in ("done", "error"):
                    return
        finally:
            live.watchers.discard(queue)

    async def stop(self, user: dict, conversation_id: int) -> None:
        conversation_of(user["id"], conversation_id)
        live = self.live.get(conversation_id)
        if live and live.thread_id:
            await self.brain.interrupt(live.thread_id)

    async def delete(self, user: dict, conversation_id: int) -> None:
        conversation = conversation_of(user["id"], conversation_id)
        if conversation_id in self.live:
            raise ChatError("답하는 중인 대화는 지울 수 없어요.", 409)
        uploads.delete_for_conversation(conversation_id)
        db.run("DELETE FROM conversations WHERE id=?", (conversation_id,))
        # 코덱스 폴더에 남은 그 대화의 기록도 지운다. 지운 것은 정말 지워져야 한다.
        if conversation["thread_id"]:
            await self._forget(conversation["thread_id"], conversation_id)

    async def _forget(self, thread_id: str, conversation_id: int) -> None:
        try:
            if not await self.brain.forget(thread_id):
                logger.warning("코덱스 쪽 대화 기록을 다 지우지 못했어요(대화 %s)", conversation_id)
        except Exception:  # noqa: BLE001
            logger.exception("코덱스 쪽 대화 기록을 지우지 못했어요(대화 %s)", conversation_id)

    async def shutdown(self) -> None:
        tasks = [live.task for live in self.live.values() if live.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
