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
        self.replies = []  # 정해 두면 대화 차례마다 앞에서부터 하나씩 꺼내 답한다
        self.fail = False
        self.forgotten = []  # 지워 달라고 한 스레드
        self.search_reply = "- 1994년에 세워짐 (https://example.com)"  # 찾아보기 물음에 주는 답
        self.usage = {}  # 답할 때 함께 돌려줄 사용량
        self.memory_reply = '{"add": [], "update": [], "remove": []}'  # 기억 정리 물음에 주는 답

    @property
    def chats(self):
        """기억 정리·찾아보기 물음을 뺀, 진짜 대화 차례들."""
        return [turn for turn in self.turns if turn.output_schema is None and not turn.web]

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
        if turn.output_schema is not None:  # 기억 정리 물음
            reply = self.memory_reply
        elif turn.web:  # 찾아보기 전용 한 번짜리
            reply = self.search_reply
        else:
            if self.replies:
                reply = self.replies.pop(0)
            else:
                reply = self.reply if self.reply is not None else f"들었어: {turn.text}"
        for piece in (reply[:3], reply[3:]):
            await asyncio.sleep(0)
            yield {"type": "delta", "text": piece}
        yield {"type": "done", "text": reply, "usage": self.usage}

    async def interrupt(self, thread_id): ...

    async def models(self):
        from app.brain.base import describe_model

        return [
            describe_model({"id": "gpt-6.2-sol", "displayName": "GPT-6.2-Sol", "isDefault": True, "description": "Fast",
                            "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium", "high", "xhigh")]}),
            describe_model({"id": "gpt-6-luna", "displayName": "GPT-6-Luna", "description": "Fast and affordable",
                            "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium")]}),
        ]

    async def forget(self, thread_id):
        self.forgotten.append(thread_id)
        return True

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


class Device:
    """기기(브라우저) 하나. 쿠키를 따로 들고 있다. 앱은 하나를 같이 쓴다."""

    def __init__(self, shared: TestClient):
        self.shared = shared
        self.cookies: dict[str, str] = {}

    def request(self, method, path, headers=None, **kwargs):
        headers = dict(headers or {})
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        self.shared.cookies.clear()
        response = self.shared.request(method, path, headers=headers, **kwargs)
        for name, value in response.cookies.items():
            self.cookies[name] = value
        for header in response.headers.get_list("set-cookie"):
            name, _, rest = header.partition("=")
            if rest.startswith('""') or "Max-Age=0" in header:  # 쿠키 지우기
                self.cookies.pop(name, None)
        self.shared.cookies.clear()
        return response

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)


@pytest.fixture
def clients(app):
    """로그인한 기기(브라우저)를 여러 개 만든다."""
    with TestClient(app) as shared:

        def open_client(username=None):
            device = Device(shared)
            if username:
                assert device.post("/api/login", json={"username": username, "password": PASSWORD}).status_code == 200
            return device

        yield open_client


def events(response):
    """SSE 응답에서 사건들을 꺼낸다."""
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
