import asyncio

from app import main


def test_sse_close_while_waiting_does_not_raise(monkeypatch):
    """이벤트를 기다리는 중에 body가 닫혀도 aclose 오류가 없고 원래 생성기의 finally가 돈다."""
    monkeypatch.setattr(main, "PING_SECONDS", 0.05)
    finished = []

    async def events():
        try:
            await asyncio.sleep(60)
            yield {"type": "never"}
        finally:
            await asyncio.sleep(0)
            finished.append(True)

    async def run():
        body = main.sse(events()).body_iterator
        assert await body.__anext__() == b": ping\n\n"  # 이제 __anext__가 돌고 있는 중
        await body.aclose()

    asyncio.run(run())
    assert finished == [True]
