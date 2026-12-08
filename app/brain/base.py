"""두뇌 연결의 공통 모양. app-server와 exec가 같은 모양을 따른다."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Protocol


class BrainError(Exception):
    """두뇌가 답하지 못했을 때. message는 사용자에게 보여도 되는 쉬운 말."""


@dataclass
class Turn:
    """한 번 묻고 답하기에 필요한 것."""

    text: str
    thread_id: str | None = None  # 이어 가는 대화면 지난 스레드 id
    base_instructions: str = ""  # 성격 글
    developer_instructions: str = ""  # 이름·기억 등
    history: list[dict] = field(default_factory=list)  # 스레드를 못 살렸을 때 넣을 지난 대화 [{role, content}]
    output_schema: dict | None = None  # 답을 정해진 JSON 모양으로 받을 때
    ephemeral: bool = False  # 남기지 않는 한 번짜리(기억 정리 등)
    images: list[str] = field(default_factory=list)  # 같이 보내는 사진 파일 경로(우리가 저장한 것만)
    model: str | None = None  # 이 차례에 쓸 모델(비우면 설정의 기본값)
    effort: str | None = None  # 생각 깊이 low·medium·high(비우면 설정의 기본값)
    web: bool = False  # 이 스레드에서 웹 검색을 쓸지(앱 설정 MYGPT_WEB_SEARCH가 켜져 있을 때만 먹는다). 대화 스레드는 켜고, 기억 정리는 끈다.


# chat()이 내보내는 사건:
#   {"type": "thread", "id": "..."}            스레드가 정해짐(새로 만들었거나 살렸음)
#   {"type": "delta", "text": "..."}           답 조각
#   {"type": "status", "status": "searching"}  웹에서 찾아보는 중
#   {"type": "done", "text": "...", "usage": {...}}   끝
#   {"type": "error", "message": "..."}        실패(쉬운 말)


class Brain(Protocol):
    name: str

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def status(self) -> dict: ...
    def chat(self, turn: Turn) -> AsyncIterator[dict]: ...
    async def interrupt(self, thread_id: str) -> None: ...
    async def forget(self, thread_id: str) -> bool: ...
    async def models(self) -> list[dict]: ...
    async def rate_limits(self) -> dict | None: ...
    async def login_start(self) -> dict: ...
    async def login_cancel(self) -> None: ...
    async def logout(self) -> None: ...


EFFORTS = ("low", "medium", "high")  # 화면에서 고를 수 있는 생각 깊이


def describe_model(item: dict) -> dict:
    """model/list의 한 줄을 화면에 쓸 모양으로. 설명은 이름의 갈래(Luna·Terra·Sol·Astra)로 쉬운 말을 붙인다."""
    model_id = str(item.get("id") or item.get("model") or "")
    family = next((name for name in ("luna", "terra", "sol", "astra") if name in model_id.lower()), "")
    note = {
        "luna": "가볍고 빨라요 · 한도를 아껴요",
        "terra": "가벼워요 · 사진을 잘 봐요",
        "sol": "빠르고 무난해요",
        "astra": "가장 똑똑해요 · 느리고 한도를 많이 써요",
    }.get(family, str(item.get("description") or ""))
    description = str(item.get("description") or "").lower()
    old = "previous" in description or "legacy" in description
    efforts = [str(e.get("reasoningEffort")) for e in item.get("supportedReasoningEfforts") or [] if isinstance(e, dict)]
    return {
        "id": model_id,
        "name": str(item.get("displayName") or model_id).strip(),
        "note": note + (" · 이전 세대" if old else ""),
        "old": old,
        "default": bool(item.get("isDefault")),
        "efforts": [e for e in EFFORTS if e in efforts] or list(EFFORTS),
        "images": "image" in (item.get("inputModalities") or ["image"]),
    }


THREAD_ID = re.compile(r"^[0-9a-fA-F-]{16,64}$")


def remove_thread_files(codex_home: Path, thread_id: str) -> int:
    """코덱스 폴더에 남은 그 스레드의 기록 파일을 지운다. 지운 개수를 돌려준다.

    스레드 id 모양(16진수와 -)이 아니면 아무것도 하지 않는다. 파일 이름 끝이 `-<id>.jsonl`인 것만 지운다.
    """
    if not THREAD_ID.match(thread_id or ""):
        return 0
    removed = 0
    for folder in ("sessions", "archived_sessions"):
        root = codex_home / folder
        if not root.is_dir():
            continue
        for path in root.rglob(f"*-{thread_id}.jsonl"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def history_block(history: list[dict], limit_chars: int = 12000) -> str:
    """지난 대화를 글로 만든다(스레드를 못 살렸을 때 새 스레드에 알려 줄 용도). 최근 것부터 한도까지."""
    lines: list[str] = []
    used = 0
    for message in reversed(history):
        who = "사용자" if message.get("role") == "user" else "나"
        line = f"{who}: {message.get('content') or '(사진)'}"
        used += len(line)
        if used > limit_chars:
            break
        lines.append(line)
    if not lines:
        return ""
    return "아래는 이 대화에서 지금까지 나눈 이야기야. 이어서 대화해.\n\n" + "\n".join(reversed(lines))
