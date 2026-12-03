"""App Server 연결을 가짜 서버(tests/fake_codex.py)로 시험한다."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from app import config
from app.brain.app_server import AppServerBrain
from app.brain.base import Turn

FAKE = [sys.executable, str(Path(__file__).parent / "fake_codex.py")]


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MYGPT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MYGPT_CODEX_HOME", str(tmp_path / "codex-home"))
    config.get_settings.cache_clear()
    yield config.get_settings()
    config.get_settings.cache_clear()


def scenario(settings, steps):
    """가짜 서버로 두뇌를 띄워 steps(brain)를 돌리고 끈다."""

    async def body():
        brain = AppServerBrain(settings, command=FAKE)
        try:
            await steps(brain)
        finally:
            await brain.stop()

    asyncio.run(body())


async def ask(brain, text, thread_id=None, history=()):
    return [event async for event in brain.chat(Turn(text=text, thread_id=thread_id, history=list(history)))]


def test_chat_streams_and_keeps_thread(settings):
    async def steps(brain):
        first = await ask(brain, "안녕")
        assert [e["type"] for e in first] == ["thread", "delta", "delta", "done"]
        assert first[-1]["text"] == "들었어: 안녕"
        second = await ask(brain, "또", thread_id=first[0]["id"])
        assert second[0]["id"] == first[0]["id"]
        assert brain.starts == 1

    scenario(settings, steps)


def test_approval_requests_are_declined(settings):
    async def steps(brain):
        result = await ask(brain, "명령")
        assert result[-1]["text"] == '승인 답: {"decision": "decline"}'
        assert brain.declined == 1

    scenario(settings, steps)


def test_restarts_after_death_and_falls_back_to_history(settings):
    async def steps(brain):
        first = await ask(brain, "안녕")
        died = await ask(brain, "죽어", thread_id=first[0]["id"])
        assert died[-1]["type"] == "error"
        # 다시 보내면 새로 띄운다. 새 프로세스는 옛 스레드를 모르므로 지난 대화를 넣어 새 스레드를 만든다.
        again = await ask(brain, "다시", thread_id=first[0]["id"], history=[{"role": "user", "content": "안녕"}])
        assert again[-1]["text"] == "들었어: 다시"
        assert again[0]["id"] != first[0]["id"]
        assert brain.starts == 2

    scenario(settings, steps)


def test_resume_is_used_when_thread_exists(settings):
    async def steps(brain):
        result = await ask(brain, "이어서", thread_id="old-123")
        assert result[0]["id"] == "old-123"

    scenario(settings, steps)


def test_forget_removes_thread_files(settings):
    sessions = settings.codex_home / "sessions" / "2026" / "12" / "03"
    sessions.mkdir(parents=True)
    mine = sessions / "rollout-2026-12-03T09-00-00-0a1b2c3d-1111-2222-3333-444455556666.jsonl"
    other = sessions / "rollout-2026-12-03T09-00-01-0a1b2c3d-1111-2222-3333-444455557777.jsonl"
    mine.write_text("{}")
    other.write_text("{}")

    async def steps(brain):
        assert await brain.forget("0a1b2c3d-1111-2222-3333-444455556666") is True
        assert not mine.exists() and other.exists()  # 그 스레드 것만 지운다
        assert await brain.forget("*") is True  # 스레드 id 모양이 아니면 아무것도 지우지 않는다
        assert await brain.forget("../../mygpt") is True
        assert other.exists()

    scenario(settings, steps)


def fake_options(settings, options: dict) -> None:
    settings.codex_home.mkdir(parents=True, exist_ok=True)
    (settings.codex_home / "fake.json").write_text(json.dumps(options), encoding="utf-8")


def test_codex_gets_only_chosen_environment(monkeypatch, tmp_path):
    from app.brain import safety

    environ = {"PATH": "/bin", "HOME": "/home/a", "CLOUDFLARE_TUNNEL_TOKEN": "secret", "OPENAI_API_KEY": "k", "MYGPT_X": "1"}
    env = safety.codex_environment(environ, tmp_path)
    assert env == {"PATH": "/bin", "HOME": "/home/a", "CODEX_HOME": str(tmp_path)}


def test_refuses_when_tool_servers_attached(settings, monkeypatch):
    fake_options(settings, {"tools": True})

    async def steps(brain):
        result = await ask(brain, "안녕")
        assert result[-1]["type"] == "error" and "도구 서버" in result[-1]["message"]
        assert (await brain.status())["ok"] is False

    scenario(settings, steps)


def test_refuses_when_sandbox_is_not_read_only(settings, monkeypatch):
    fake_options(settings, {"sandbox": "workspaceWrite"})

    async def steps(brain):
        result = await ask(brain, "안녕")
        assert result[-1]["type"] == "error" and "읽기 전용" in result[-1]["message"]

    scenario(settings, steps)


def test_refuses_when_workdir_has_files(settings):
    settings.workdir.mkdir(parents=True)
    (settings.workdir / "note.txt").write_text("x")

    async def steps(brain):
        result = await ask(brain, "안녕")
        assert result[-1]["type"] == "error" and "작업 폴더" in result[-1]["message"]

    scenario(settings, steps)
