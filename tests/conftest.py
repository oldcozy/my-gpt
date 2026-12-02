"""자동 시험 준비. 진짜 코덱스를 부르지 않는다(한도를 쓰지 않는다)."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import auth, config, db

PASSWORD = "test-password-1"  # 시험용 가짜 계정의 비밀번호(진짜가 아니다)


class FakeBrain:
    name = "fake"

    def __init__(self):
        self.turns = []
        self.count = 0
        self.reply = None  # 정해 두면 이 글로 답한다
        self.fail = False

    async def start(self): ...
    async def stop(self): ...

    async def status(self):
        return {"brain": "fake", "ok": True, "logged_in": True, "problem": None, "account": {"email": "fake@example.com", "plan": "team"}}

    async def rate_limits(self):
        return {
            "primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 1},
            "secondary": {"usedPercent": 34, "windowDurationMins": 10080, "resetsAt": 2},
            "planType": "team",
        }

    async def chat(self, turn):
        self.turns.append(turn)
        thread_id = turn.thread_id
        if not thread_id:
            self.count += 1
            thread_id = f"fake-{self.count}"
        yield {"type": "thread", "id": thread_id}
        if self.fail:
            yield {"type": "error", "message": "두뇌가 답하지 못했어요."}
            return
        reply = self.reply if self.reply is not None else f"들었어: {turn.text}"
        for piece in (reply[:3], reply[3:]):
            await asyncio.sleep(0)
            yield {"type": "delta", "text": piece}
        yield {"type": "done", "text": reply, "usage": {}}

    async def interrupt(self, thread_id): ...

    def login_state(self):
        return {"status": "idle"}

    async def login_start(self):
        return {"status": "waiting", "url": "https://example.com/device", "code": "ABCD-1234", "expires_at": 0}

    async def login_cancel(self): ...
    async def logout(self): ...


@pytest.fixture
def brain():
    return FakeBrain()


@pytest.fixture
def app(tmp_path, monkeypatch, brain):
    monkeypatch.setenv("MYGPT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MYGPT_CODEX_HOME", str(tmp_path / "codex-home"))
    config.get_settings.cache_clear()
    auth._fails.clear()
    from app import main

    monkeypatch.setattr(main, "make_brain", lambda settings: brain)
    db.init(config.get_settings().db_path)
    auth.add_user("me", "나", PASSWORD, is_admin=True)
    auth.add_user("seul", "Seul", PASSWORD)
    yield main.app
    config.get_settings.cache_clear()


@pytest.fixture
def clients(app):
    """로그인한 기기(브라우저)를 여러 개 만든다."""
    opened = []

    def open_client(username=None):
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        if username:
            assert client.post("/api/login", json={"username": username, "password": PASSWORD}).status_code == 200
        return client

    yield open_client
    for client in opened:
        client.__exit__(None, None, None)


def events(response):
    """SSE 응답에서 사건들을 꺼낸다."""
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
