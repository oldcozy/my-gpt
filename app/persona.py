"""성격 글과 두뇌에게 주는 안내문."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import db

DEFAULT_PERSONALITY = """너는 다정한 친구야.
- 반말로 편하게 말해.
- 먼저 공감하고, 그다음에 네 생각을 말해.
- 길게 늘어놓지 말고 대화하듯 짧게 답해. 보통 한두 문장에서 서너 문장.
- 모르는 건 모른다고 솔직하게 말해. 지어내지 마.
- 상대가 더 알고 싶어 하면 그때 자세히 말해 줘."""

# 화면에서 고칠 수 없는 부분. 성격 글 뒤에 늘 붙는다.
FIXED_RULES = """[앱 안내]
너는 'My GPT'라는 채팅 앱 안에서 대화만 해.
- 이 컴퓨터에서 명령을 실행하거나, 파일을 읽고 쓰거나, 인터넷을 찾아볼 수 없어. 그런 부탁을 받으면 못 한다고 짧게 말해.
- 최신 소식이나 확인이 필요한 사실은 모를 수 있다고 말해.
- 답은 휴대폰 채팅 화면에 보여. 표나 긴 목록보다 짧은 글이 좋아.
- 아래에 '기억하고 있는 것'이 있으면 자연스럽게 써. 기억을 줄줄 읊지는 마."""

WEEKDAYS = "월화수목금토일"
MAX_MEMORY_CHARS = 4000
MAX_PERSONALITY_CHARS = 4000


def personality() -> str:
    return db.get_setting("personality") or DEFAULT_PERSONALITY


def base_instructions() -> str:
    return personality().strip() + "\n\n" + FIXED_RULES


def developer_instructions(user: dict, memories: list[str]) -> str:
    today = datetime.now(timezone(timedelta(hours=9)))  # 한국 시간(서머타임 없음)
    lines = [
        f"대화 상대의 이름: {user['name']}",
        f"대화를 시작한 날: {today:%Y-%m-%d} ({WEEKDAYS[today.weekday()]}요일)",
    ]
    if memories:
        lines += ["", f"{user['name']}에 대해 기억하고 있는 것:"]
        used = 0
        for memory in memories:
            used += len(memory)
            if used > MAX_MEMORY_CHARS:
                break
            lines.append(f"- {memory}")
    return "\n".join(lines)
