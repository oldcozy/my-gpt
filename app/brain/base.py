"""두뇌 연결의 공통 모양. app-server와 exec가 같은 모양을 따른다."""

from __future__ import annotations

from dataclasses import dataclass, field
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
    async def rate_limits(self) -> dict | None: ...
    async def login_start(self) -> dict: ...
    async def login_cancel(self) -> None: ...
    async def logout(self) -> None: ...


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
