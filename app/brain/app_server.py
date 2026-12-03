"""Codex App Server 연결. `codex app-server`를 자식 프로세스로 띄우고 표준 입출력으로 JSON-RPC를 주고받는다.

- 한 줄에 메시지 하나(JSON).
- 죽으면 다음 요청 때 다시 띄운다. 그때 살아 있던 스레드는 `thread/resume`으로 되살린다.
- 가두는 설정은 safety.py에 있다. 여기서는 그 결과를 확인하고, 어긋나면 대화를 거절한다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from typing import AsyncIterator

from app.brain import safety
from app.brain.base import THREAD_ID, BrainError, Turn, describe_model, history_block, remove_thread_files
from app.config import Settings

logger = logging.getLogger("mygpt.brain")

CLIENT_INFO = {"name": "my-gpt", "title": "My GPT", "version": "0.1.0"}
REQUEST_TIMEOUT = 40.0  # 보통 요청의 답을 기다리는 시간(초)
TURN_IDLE_TIMEOUT = 120.0  # 답하는 중에 이 시간 동안 아무 소식이 없으면 실패로 본다
LOGIN_CODE_MINUTES = 15  # 기기 코드 유효 시간
LIMITS_CACHE_SECONDS = 30.0
MODELS_CACHE_SECONDS = 600.0


def friendly_error(message: str) -> str:
    """코덱스가 준 오류를 쉬운 말로 바꾼다."""
    low = (message or "").lower()
    if "usage limit" in low or "rate limit" in low or "usage_limit" in low:
        return "지금은 사용 한도를 다 썼어요. 한도가 다시 찰 때까지 기다려 주세요."
    if "not logged in" in low or "unauthorized" in low or "401" in low or "login" in low and "required" in low:
        return "코덱스 로그인이 필요해요. 설정에서 [코덱스 로그인]을 눌러 주세요."
    return "두뇌가 답하지 못했어요. 잠시 뒤에 다시 해 주세요." + (f" ({message[:200]})" if message else "")


class AppServerBrain:
    name = "app-server"

    def __init__(self, settings: Settings, command: list[str] | None = None):
        self.settings = settings
        self._fixed_command = command  # 시험에서 가짜 서버를 끼울 때만 쓴다
        self._proc: subprocess.Popen | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._start_lock: asyncio.Lock | None = None
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._turns: dict[str, asyncio.Queue] = {}  # 스레드 id → 답하는 중인 차례의 소식 줄
        self._turn_ids: dict[str, str] = {}
        self._loaded: set[str] = set()  # 이 프로세스에서 열어 둔 스레드
        self._problem: str | None = None  # 안전 확인에서 걸린 이유
        self._stderr: deque[str] = deque(maxlen=20)
        self._limits: tuple[float, dict] | None = None
        self._models: tuple[float, list[dict]] | None = None
        self._login: dict = {"status": "idle"}
        self.starts = 0  # 띄운 횟수(되살린 횟수 포함)
        self.declined = 0  # 거절한 서버 요청 수

    # ------------------------------------------------------------------ 프로세스

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _command(self) -> list[str]:
        if self._fixed_command:
            return list(self._fixed_command)
        exe = shutil.which(self.settings.codex_bin)
        if not exe:
            raise BrainError("코덱스 실행 파일을 찾지 못했어요.")
        return [exe, "app-server", *safety.config_args(self.settings.codex_extra_config, self.settings.web_search)]

    def _environment(self) -> dict:
        env = dict(os.environ)
        env["CODEX_HOME"] = str(self.settings.codex_home)
        # API 키 방식은 쓰지 않는다. 혹시 있어도 넘기지 않는다.
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
            env.pop(key, None)
        return env

    async def start(self) -> None:
        await self._ensure()

    async def _ensure(self) -> None:
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._alive():
                return
            self._loop = asyncio.get_running_loop()
            self._loaded.clear()
            self._problem = safety.check_workdir(self.settings.workdir)
            self.settings.codex_home.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(
                self._command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(self.settings.workdir),
                env=self._environment(),
            )
            self._proc = proc
            self.starts += 1
            threading.Thread(target=self._read_stdout, args=(proc,), daemon=True).start()
            threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()
            logger.info("코덱스 App Server를 띄웠어요(%d번째)", self.starts)
            try:
                await self._request("initialize", {"clientInfo": CLIENT_INFO})
                self._send({"method": "initialized"})
                servers = await self._tool_servers()
            except BrainError:
                self._kill(proc)
                raise
            self._problem = self._problem or safety.check_tool_servers(servers)
            if self._problem:
                logger.error("안전 확인에 걸렸어요: %s", self._problem)

    async def _tool_servers(self) -> list[dict]:
        servers: list[dict] = []
        cursor = None
        for _ in range(20):
            result = await self._request("mcpServerStatus/list", {"cursor": cursor} if cursor else {})
            servers += result.get("data") or []
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return servers

    def _read_stdout(self, proc: subprocess.Popen) -> None:
        loop = self._loop
        try:
            for raw in proc.stdout:  # type: ignore[union-attr]
                try:
                    message = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                loop.call_soon_threadsafe(self._on_message, proc, message)  # type: ignore[union-attr]
        finally:
            try:
                loop.call_soon_threadsafe(self._on_exit, proc)  # type: ignore[union-attr]
            except RuntimeError:
                pass  # 앱이 꺼지는 중

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        for raw in proc.stderr:  # type: ignore[union-attr]
            self._stderr.append(raw.decode("utf-8", "replace").rstrip()[:300])

    def _kill(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            if sys.platform == "win32":
                # codex.cmd 아래에 진짜 프로세스가 있어 가지째 끈다
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10)
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:  # noqa: BLE001
            logger.exception("코덱스 프로세스를 끄지 못했어요")

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            await asyncio.to_thread(self._kill, proc)

    def _on_exit(self, proc: subprocess.Popen) -> None:
        if proc is not self._proc:
            return
        logger.warning("코덱스 App Server가 꺼졌어요. 다음 요청 때 다시 띄워요. %s", " | ".join(list(self._stderr)[-3:]))
        self._proc = None
        self._loaded.clear()
        error = BrainError("두뇌가 잠깐 꺼졌어요. 다시 보내 주세요.")
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()
        for queue in self._turns.values():
            queue.put_nowait({"method": "_exit"})
        if self._login.get("status") == "waiting":
            self._login = {"status": "failed", "message": "로그인을 기다리던 중에 두뇌가 꺼졌어요. 다시 눌러 주세요."}

    # ------------------------------------------------------------------ 주고받기

    def _send(self, message: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise BrainError("두뇌가 꺼져 있어요. 다시 보내 주세요.")
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                proc.stdin.write(data)
                proc.stdin.flush()
        except OSError as exc:
            raise BrainError("두뇌가 꺼져 있어요. 다시 보내 주세요.") from exc

    async def _request(self, method: str, params: dict | None = None, timeout: float = REQUEST_TIMEOUT) -> dict:
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message: dict = {"id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            self._send(message)
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError as exc:
            raise BrainError("두뇌가 대답이 없어요. 잠시 뒤에 다시 해 주세요.") from exc
        finally:
            self._pending.pop(request_id, None)

    def _on_message(self, proc: subprocess.Popen, message: dict) -> None:
        if proc is not self._proc:
            return
        method = message.get("method")
        if method is None:  # 우리 요청에 대한 답
            future = self._pending.get(message.get("id"))
            if future is None or future.done():
                return
            if "error" in message:
                future.set_exception(BrainError(friendly_error(str((message["error"] or {}).get("message") or ""))))
            else:
                future.set_result(message.get("result") or {})
            return
        if "id" in message:  # 서버가 우리에게 보낸 요청(승인 등). 전부 거절한다.
            self.declined += 1
            logger.warning("서버 요청을 거절했어요: %s", method)
            try:
                self._send({"id": message["id"], **safety.decline(method)})
            except BrainError:
                pass
            return
        params = message.get("params") or {}
        if method == "account/rateLimits/updated":
            if isinstance(params.get("rateLimits"), dict):
                self._limits = (time.monotonic(), params["rateLimits"])
        elif method == "account/login/completed":
            self._on_login_completed(params)
        thread_id = params.get("threadId")
        queue = self._turns.get(thread_id) if thread_id else None
        if queue is not None:
            queue.put_nowait(message)

    # ------------------------------------------------------------------ 상태·한도

    async def status(self) -> dict:
        info: dict = {"brain": self.name, "ok": False, "logged_in": False, "problem": None, "account": None}
        try:
            await self._ensure()
            result = await self._request("account/read", {"refreshToken": False})
        except BrainError as exc:
            info["problem"] = str(exc)
            return info
        account = result.get("account")
        if account:
            info["logged_in"] = True
            info["account"] = {"type": account.get("type"), "email": account.get("email"), "plan": account.get("planType")}
        info.update(problem=self._problem, starts=self.starts, declined=self.declined)
        info["ok"] = info["logged_in"] and not self._problem
        return info

    async def rate_limits(self) -> dict | None:
        if self._limits and time.monotonic() - self._limits[0] < LIMITS_CACHE_SECONDS:
            return self._limits[1]
        try:
            await self._ensure()
            result = await self._request("account/rateLimits/read")
        except BrainError:
            return self._limits[1] if self._limits else None
        limits = result.get("rateLimits")
        if isinstance(limits, dict):
            self._limits = (time.monotonic(), limits)
        return limits

    # ------------------------------------------------------------------ 코덱스 로그인(기기 코드)

    def login_state(self) -> dict:
        state = dict(self._login)
        if state.get("status") == "waiting" and time.time() > state.get("expires_at", 0):
            self._login = state = {"status": "expired", "message": "코드 유효 시간이 지났어요. 다시 눌러 주세요."}
        state.pop("login_id", None)
        return state

    async def login_start(self) -> dict:
        await self._ensure()
        if self._login.get("status") == "waiting":
            await self.login_cancel()
        result = await self._request("account/login/start", {"type": "chatgptDeviceCode"})
        self._login = {
            "status": "waiting",
            "login_id": result.get("loginId"),
            "url": result.get("verificationUrl") or "",
            "code": result.get("userCode") or "",
            "expires_at": time.time() + LOGIN_CODE_MINUTES * 60,
        }
        return self.login_state()

    async def login_cancel(self) -> None:
        login_id = self._login.get("login_id")
        self._login = {"status": "idle"}
        if login_id and self._alive():
            try:
                await self._request("account/login/cancel", {"loginId": login_id})
            except BrainError:
                pass

    def _on_login_completed(self, params: dict) -> None:
        if self._login.get("status") != "waiting":
            return
        if params.get("loginId") not in (None, self._login.get("login_id")):
            return
        if params.get("success"):
            self._login = {"status": "done", "message": "로그인됐어요."}
            self._limits = None
        else:
            self._login = {"status": "failed", "message": "로그인하지 못했어요. 다시 눌러 주세요."}
            logger.warning("코덱스 로그인 실패: %s", str(params.get("error"))[:200])

    async def logout(self) -> None:
        await self._ensure()
        await self._request("account/logout")
        self._limits = None
        self._login = {"status": "idle"}

    # ------------------------------------------------------------------ 대화

    async def _open_thread(self, turn: Turn) -> str:
        """이어 갈 스레드를 연다. 못 살리면 지난 대화를 넣어 새로 만든다."""
        base = safety.thread_params(self.settings.workdir)
        # 웹 검색은 스레드마다 정한다. 앱 설정에서 꺼 두었으면 늘 끈다.
        base["config"] = {"web_search": "live" if turn.web and self.settings.web_search else "disabled"}
        if turn.thread_id:
            if turn.thread_id in self._loaded:
                return turn.thread_id
            try:
                result = await self._request("thread/resume", {"threadId": turn.thread_id, "excludeTurns": True, **base})
            except BrainError as exc:
                logger.info("스레드를 되살리지 못해 새로 만들어요: %s", exc)
            else:
                problem = safety.check_thread(result)
                if problem:
                    raise BrainError(problem)
                self._loaded.add(turn.thread_id)
                return turn.thread_id
        developer = turn.developer_instructions
        if turn.history:
            developer = (developer + "\n\n" + history_block(turn.history)).strip()
        params: dict = {**base, "ephemeral": turn.ephemeral}
        if turn.base_instructions:
            params["baseInstructions"] = turn.base_instructions
        if developer:
            params["developerInstructions"] = developer
        if turn.model or self.settings.model:
            params["model"] = turn.model or self.settings.model
        result = await self._request("thread/start", params)
        problem = safety.check_thread(result)
        if problem:
            raise BrainError(problem)
        thread_id = (result.get("thread") or {}).get("id")
        if not thread_id:
            raise BrainError(friendly_error("스레드 id가 없어요"))
        self._loaded.add(thread_id)
        return thread_id

    async def chat(self, turn: Turn) -> AsyncIterator[dict]:
        thread_id: str | None = None
        registered = False
        try:
            await self._ensure()
            if self._problem:
                raise BrainError(self._problem)
            thread_id = await self._open_thread(turn)
            yield {"type": "thread", "id": thread_id}
            if thread_id in self._turns:
                raise BrainError("이 대화는 아직 답하는 중이에요.")
            queue: asyncio.Queue = asyncio.Queue()
            self._turns[thread_id] = queue
            registered = True
            items: list[dict] = [{"type": "text", "text": turn.text}] if turn.text else []
            items += [{"type": "localImage", "path": path} for path in turn.images]
            params: dict = {"threadId": thread_id, "input": items}
            if turn.model:
                params["model"] = turn.model  # 이 차례부터 이 모델로
            if turn.effort or self.settings.effort:
                params["effort"] = turn.effort or self.settings.effort
            if turn.output_schema is not None:
                params["outputSchema"] = turn.output_schema
            started = await self._request("turn/start", params)
            self._turn_ids[thread_id] = (started.get("turn") or {}).get("id") or ""

            parts: list[str] = []
            completed: list[str] = []  # 조각 없이 한 번에 온 답
            usage: dict | None = None
            last_error = ""
            last_item = None
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), TURN_IDLE_TIMEOUT)
                except asyncio.TimeoutError as exc:
                    await self.interrupt(thread_id)
                    raise BrainError("답이 너무 오래 걸려서 멈췄어요. 다시 해 주세요.") from exc
                method = message["method"]
                params = message.get("params") or {}
                if method == "item/agentMessage/delta":
                    delta = params.get("delta") or ""
                    if last_item is not None and params.get("itemId") != last_item and parts:
                        delta = "\n\n" + delta
                    last_item = params.get("itemId")
                    if delta:
                        parts.append(delta)
                        yield {"type": "delta", "text": delta}
                elif method == "item/started":
                    if (params.get("item") or {}).get("type") == "webSearch":
                        yield {"type": "status", "status": "searching"}
                elif method == "item/completed":
                    item = params.get("item") or {}
                    if item.get("type") == "agentMessage" and item.get("text"):
                        completed.append(item["text"])
                elif method == "thread/tokenUsage/updated":
                    usage = (params.get("tokenUsage") or {}).get("last") or usage
                elif method == "error":
                    if not params.get("willRetry"):
                        last_error = str((params.get("error") or {}).get("message") or "")
                elif method == "turn/completed":
                    info = params.get("turn") or {}
                    status = info.get("status")
                    text = "".join(parts) or "\n\n".join(completed)
                    if status == "completed" and text:
                        yield {"type": "done", "text": text, "usage": usage or {}}
                    elif status == "interrupted":
                        yield {"type": "done", "text": text, "usage": usage or {}, "interrupted": True}
                    else:
                        detail = str((info.get("error") or {}).get("message") or last_error)
                        raise BrainError(friendly_error(detail))
                    return
                elif method == "_exit":
                    raise BrainError("두뇌가 잠깐 꺼졌어요. 다시 보내 주세요.")
        except BrainError as exc:
            yield {"type": "error", "message": str(exc)}
        finally:
            if registered and thread_id:
                self._turns.pop(thread_id, None)
                self._turn_ids.pop(thread_id, None)

    async def models(self) -> list[dict]:
        """고를 수 있는 모델들. 자주 바뀌지 않으니 잠깐 들고 있는다."""
        if self._models and time.monotonic() - self._models[0] < MODELS_CACHE_SECONDS:
            return self._models[1]
        found: list[dict] = []
        cursor = None
        try:
            await self._ensure()
            for _ in range(10):
                result = await self._request("model/list", {"cursor": cursor} if cursor else {})
                found += [describe_model(item) for item in result.get("data") or [] if not item.get("hidden")]
                cursor = result.get("nextCursor")
                if not cursor:
                    break
        except BrainError:
            return self._models[1] if self._models else []
        if found:
            self._models = (time.monotonic(), found)
        return found

    async def forget(self, thread_id: str) -> bool:
        """대화를 지울 때 코덱스 쪽 기록도 지운다. 남은 것이 없으면 True."""
        if thread_id in self._turns:
            return False  # 답하는 중인 스레드는 지우지 않는다
        if not THREAD_ID.match(thread_id or ""):
            return True  # 스레드 id 모양이 아니면 지울 것이 없다
        try:
            await self._ensure()
            await self._request("thread/delete", {"threadId": thread_id})
        except BrainError as exc:
            logger.info("코덱스에 스레드 지우기를 부탁하지 못해 파일을 직접 지워요: %s", exc)
        self._loaded.discard(thread_id)
        # 코덱스가 지웠어도 혹시 남은 기록 파일이 있으면 마저 지운다
        await asyncio.to_thread(remove_thread_files, self.settings.codex_home, thread_id)
        return not await asyncio.to_thread(self._has_files, thread_id)

    def _has_files(self, thread_id: str) -> bool:
        return any(
            True
            for folder in ("sessions", "archived_sessions")
            if (self.settings.codex_home / folder).is_dir()
            for _ in (self.settings.codex_home / folder).rglob(f"*-{thread_id}.jsonl")
        )

    async def interrupt(self, thread_id: str) -> None:
        turn_id = self._turn_ids.get(thread_id)
        if not turn_id or not self._alive():
            return
        try:
            await self._request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id}, timeout=10)
        except BrainError:
            pass
