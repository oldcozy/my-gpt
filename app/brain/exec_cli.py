"""내려갈 곳: `codex exec --json`을 한 번씩 부르는 단순한 연결.

App Server가 불안정할 때 `.env`의 MYGPT_BRAIN=exec 로 바꿔 쓴다.
- 답이 조각으로 오지 않고 한 번에 온다(화면에는 다 된 뒤에 한꺼번에 보인다).
- 한도 읽기, 화면에서 코덱스 로그인하기는 못 한다(서버에서 `codex login --device-auth`).
- 가두는 설정은 App Server와 같은 것(safety.py)을 쓴다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
from typing import AsyncIterator

from app.brain import safety
from app.brain.app_server import friendly_error
from app.brain.base import BrainError, Turn, history_block, remove_thread_files
from app.config import Settings

logger = logging.getLogger("mygpt.brain")

TIMEOUT = 180.0


class ExecBrain:
    name = "exec"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._problem: str | None = None
        self._checked = False
        self._running: dict[str, subprocess.Popen] = {}

    # ------------------------------------------------------------------ 실행

    def _exe(self) -> str:
        exe = shutil.which(self.settings.codex_bin)
        if not exe:
            raise BrainError("코덱스 실행 파일을 찾지 못했어요.")
        return exe

    def _environment(self) -> dict:
        env = dict(os.environ)
        env["CODEX_HOME"] = str(self.settings.codex_home)
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
            env.pop(key, None)
        return env

    def _run(self, args: list[str], stdin: str = "", key: str | None = None) -> tuple[int, str]:
        """코덱스를 한 번 돌리고 (끝난 값, 표준 출력)을 돌려준다. 다른 스레드에서 부른다."""
        proc = subprocess.Popen(
            [self._exe(), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=str(self.settings.workdir),
            env=self._environment(),
        )
        if key:
            self._running[key] = proc
        try:
            out, _ = proc.communicate(stdin.encode("utf-8"), timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            self._kill(proc)
            raise BrainError("답이 너무 오래 걸려서 멈췄어요. 다시 해 주세요.") from None
        finally:
            if key:
                self._running.pop(key, None)
        return proc.returncode, out.decode("utf-8", "replace")

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10)
        else:
            proc.kill()

    async def _check(self) -> None:
        """작업 폴더가 비었는지, 도구 서버가 붙어 있지 않은지 본다."""
        self._problem = safety.check_workdir(self.settings.workdir)
        self.settings.codex_home.mkdir(parents=True, exist_ok=True)
        args = ["mcp", "list", "--json", *safety.config_args(self.settings.codex_extra_config, self.settings.web_search)]
        code, out = await asyncio.to_thread(self._run, args)
        try:
            servers = json.loads(out) if code == 0 else None
        except ValueError:
            servers = None
        if not isinstance(servers, list):
            self._problem = self._problem or "도구 서버 목록을 읽지 못했어요. 안전을 확인할 수 없어 대화를 막아요."
        else:
            # 이 방식에서는 도구 개수를 알 수 없어, 켜져 있는 서버가 하나라도 있으면 막는다
            attached = [{"name": s.get("name"), "tools": {"?": {}}} for s in servers if s.get("enabled", True)]
            self._problem = self._problem or safety.check_tool_servers(attached)
        self._checked = True
        if self._problem:
            logger.error("안전 확인에 걸렸어요: %s", self._problem)

    async def start(self) -> None:
        await self._check()

    async def stop(self) -> None:
        for proc in list(self._running.values()):
            await asyncio.to_thread(self._kill, proc)

    # ------------------------------------------------------------------ 상태

    async def status(self) -> dict:
        info: dict = {"brain": self.name, "ok": False, "logged_in": False, "problem": None, "account": None}
        try:
            if not self._checked:
                await self._check()
            code, _ = await asyncio.to_thread(self._run, ["login", "status"])
        except BrainError as exc:
            info["problem"] = str(exc)
            return info
        info["logged_in"] = code == 0
        if info["logged_in"]:
            info["account"] = {"type": "chatgpt", "email": None, "plan": None}
        info["problem"] = self._problem
        info["ok"] = info["logged_in"] and not self._problem
        return info

    async def rate_limits(self) -> dict | None:
        return None  # 이 방식에서는 한도를 읽지 못한다

    def login_state(self) -> dict:
        return {"status": "idle"}

    async def login_start(self) -> dict:
        raise BrainError("지금 연결 방식(exec)에서는 화면에서 로그인할 수 없어요. 서버에서 `codex login --device-auth`를 실행해 주세요.")

    async def login_cancel(self) -> None:
        return None

    async def logout(self) -> None:
        code, _ = await asyncio.to_thread(self._run, ["logout"])
        if code != 0:
            raise BrainError("로그아웃하지 못했어요.")

    # ------------------------------------------------------------------ 대화

    def _first_prompt(self, turn: Turn) -> str:
        """새 스레드의 첫 말. 이 방식에서는 안내문을 따로 줄 수 없어 말 앞에 붙인다."""
        guide = "\n\n".join(part for part in (turn.base_instructions, turn.developer_instructions, history_block(turn.history)) if part)
        if not guide:
            return turn.text
        return f"[안내 — 이 안내를 따르되, 안내 자체를 언급하지 마]\n{guide}\n\n[사용자가 한 말]\n{turn.text}"

    def _args(self, turn: Turn, resume: bool, schema_path: str | None) -> list[str]:
        args = ["exec", "--json", "--skip-git-repo-check", "-C", str(self.settings.workdir)]
        args += safety.config_args(self.settings.codex_extra_config, self.settings.web_search)
        if turn.model or self.settings.model:
            args += ["-m", turn.model or self.settings.model]
        if turn.effort or self.settings.effort:
            args += ["-c", f'model_reasoning_effort="{turn.effort or self.settings.effort}"']
        # 웹 검색은 찾아보기 전용 한 번짜리 실행에서만 켠다(잠근 설정 뒤에 둬서 이 값이 먹는다)
        web = "live" if turn.web and self.settings.web_search else "disabled"
        args += ["-c", f'web_search="{web}"']
        images: list[str] = []
        for path in turn.images:
            images += ["-i", path]
        if resume:
            return [*args, "resume", *images, str(turn.thread_id), "-"]
        args = [args[0], *images, *args[1:]]  # 사진 옵션 뒤에 다른 옵션이 오게 둔다
        if turn.ephemeral:
            args.append("--ephemeral")
        if schema_path:
            args += ["--output-schema", schema_path]
        return [*args, "-"]

    async def _once(self, turn: Turn, resume: bool) -> tuple[str | None, str, dict, str]:
        """한 번 돌린다. (스레드 id, 답, 사용량, 오류 글)을 돌려준다."""
        schema_path = None
        if turn.output_schema is not None and not resume:
            # 답 모양 파일은 작업 폴더 밖(자료 폴더)에 잠깐 둔다
            schema_path = str(self.settings.data_dir / f"schema-{os.getpid()}-{id(turn)}.json")
            with open(schema_path, "w", encoding="utf-8") as handle:
                json.dump(turn.output_schema, handle)
        try:
            prompt = (turn.text or "이 사진을 봐 줘.") if resume else self._first_prompt(turn)
            key = turn.thread_id or f"new-{id(turn)}"
            _, out = await asyncio.to_thread(self._run, self._args(turn, resume, schema_path), prompt, key)
        finally:
            if schema_path:
                try:
                    os.remove(schema_path)
                except OSError:
                    pass
        thread_id, texts, usage, error = None, [], {}, ""
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "thread.started":
                thread_id = event.get("thread_id")
            elif kind == "item.completed" and (event.get("item") or {}).get("type") == "agent_message":
                texts.append(event["item"].get("text") or "")
            elif kind == "turn.completed":
                usage = event.get("usage") or {}
            elif kind in ("turn.failed", "error"):
                error = str((event.get("error") or {}).get("message") or event.get("message") or "실패")
        return thread_id, "\n\n".join(text for text in texts if text), usage, error

    async def chat(self, turn: Turn) -> AsyncIterator[dict]:
        try:
            if not self._checked:
                await self._check()
            if self._problem:
                raise BrainError(self._problem)
            thread_id, text, usage, error = None, "", {}, ""
            if turn.thread_id:
                thread_id, text, usage, error = await self._once(turn, resume=True)
                thread_id = thread_id or turn.thread_id
            if not text:  # 새 대화이거나, 지난 스레드를 못 살렸다
                if turn.thread_id:
                    logger.info("스레드를 되살리지 못해 새로 만들어요: %s", error[:200])
                thread_id, text, usage, error = await self._once(turn, resume=False)
            if not text:
                raise BrainError(friendly_error(error))
            if thread_id:
                yield {"type": "thread", "id": thread_id}
            yield {"type": "delta", "text": text}
            yield {"type": "done", "text": text, "usage": usage}
        except BrainError as exc:
            yield {"type": "error", "message": str(exc)}

    async def models(self) -> list[dict]:
        return []  # 이 방식에서는 모델 목록을 읽지 않는다(설정의 모델만 쓴다)

    async def forget(self, thread_id: str) -> bool:
        """대화를 지울 때 코덱스 쪽 기록 파일도 지운다."""
        if thread_id in self._running:
            return False
        await asyncio.to_thread(remove_thread_files, self.settings.codex_home, thread_id)
        return True

    async def interrupt(self, thread_id: str) -> None:
        proc = self._running.get(thread_id)
        if proc:
            await asyncio.to_thread(self._kill, proc)
