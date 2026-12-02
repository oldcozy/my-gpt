"""진짜 코덱스를 불러 보는 손 시험(한도를 쓴다). 자동 시험(pytest)에는 들어가지 않는다.

사용: python -m tests.live_brain "첫 질문" "둘째 질문" ...
"""

import asyncio
import sys
import time

from app.brain.app_server import AppServerBrain
from app.brain.base import Turn
from app.config import get_settings


async def main(questions: list[str]) -> None:
    out = open(sys.stdout.fileno(), "w", encoding="utf-8", closefd=False)
    brain = AppServerBrain(get_settings())
    status = await brain.status()
    status["account"] = bool(status.get("account"))
    print("상태:", status, file=out)
    thread_id = None
    for text in questions:
        began = time.time()
        first = None
        count = 0
        print("나:", text, file=out)
        async for event in brain.chat(Turn(text=text, thread_id=thread_id, base_instructions="너는 다정한 친구야. 반말로 짧게 답해.")):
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
    print("거절한 서버 요청:", brain.declined, file=out)
    await brain.stop()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
