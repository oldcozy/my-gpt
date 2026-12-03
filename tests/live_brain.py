"""진짜 코덱스를 불러 보는 손 시험(한도를 쓴다). 자동 시험(pytest)에는 들어가지 않는다.

사용: python -m tests.live_brain "첫 질문" "둘째 질문" ...
연결 방식은 설정(MYGPT_BRAIN)을 따른다. 성격 글은 앱의 기본 글(app/persona.py)을 쓴다.
"""

import asyncio
import sys
import time

from app import persona
from app.brain import make_brain
from app.brain.base import Turn
from app.config import get_settings


async def main(questions: list[str]) -> None:
    out = open(sys.stdout.fileno(), "w", encoding="utf-8", closefd=False)
    brain = make_brain(get_settings())
    status = await brain.status()
    status["account"] = bool(status.get("account"))
    print("상태:", status, file=out)
    instructions = persona.DEFAULT_PERSONALITY + "\n\n" + persona.fixed_rules(get_settings().web_search)
    thread_id = None
    for text in questions:
        began = time.time()
        first = None
        count = 0
        print("나:", text, file=out)
        async for event in brain.chat(Turn(text=text, thread_id=thread_id, base_instructions=instructions, ephemeral=True)):
            if event["type"] == "thread":
                thread_id = event["id"]
            elif event["type"] == "delta":
                first = first or time.time() - began
                count += 1
            elif event["type"] == "done":
                print("답:", event["text"], file=out)
                print("  첫 글자 %.1f초, 끝 %.1f초, 조각 %d개, 사용량 %s" % (first or -1, time.time() - began, count, event["usage"]), file=out)
            else:
                print("오류:", event, file=out)
    await brain.stop()
    out.flush()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
