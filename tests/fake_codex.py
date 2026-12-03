"""시험용 가짜 `codex app-server`. 진짜와 같은 모양으로 한 줄에 JSON 하나씩 주고받는다.

CODEX_HOME/fake.json의 {"tools": true}면 도구 서버가 붙은 척하고, {"sandbox": "..."}로 샌드박스 종류를 바꾼다.
(앱은 코덱스에게 고른 환경 변수만 넘기므로 시험 설정은 파일로 받는다.)
보낸 말이 "명령"이면 명령 실행 승인 요청을 보내고, 받은 답을 그대로 답으로 돌려준다.
보낸 말이 "죽어"이면 답하다가 꺼진다.
"""

import json
import os
import sys

threads = set()
try:
    with open(os.path.join(os.environ["CODEX_HOME"], "fake.json"), encoding="utf-8") as file:
        OPTIONS = json.load(file)
except (KeyError, OSError, ValueError):
    OPTIONS = {}
count = 0


def send(message):
    sys.stdout.buffer.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def thread_result(thread_id):
    return {
        "thread": {"id": thread_id},
        "sandbox": {"type": OPTIONS.get("sandbox", "readOnly"), "networkAccess": False},
        "approvalPolicy": "never",
    }


for line in sys.stdin.buffer:
    message = json.loads(line.decode("utf-8"))
    method, params, rid = message.get("method"), message.get("params") or {}, message.get("id")
    if method == "initialize":
        send({"id": rid, "result": {"userAgent": "fake"}})
    elif method == "mcpServerStatus/list":
        tools = {"run": {}} if OPTIONS.get("tools") else {}
        send({"id": rid, "result": {"data": [{"name": "node_repl", "tools": tools}]}})
    elif method == "account/read":
        send({"id": rid, "result": {"account": {"type": "chatgpt", "email": "fake@example.com", "planType": "team"}}})
    elif method == "account/rateLimits/read":
        send({"id": rid, "result": {"rateLimits": {"primary": {"usedPercent": 3, "windowDurationMins": 300, "resetsAt": 1}}}})
    elif method == "thread/start":
        count += 1
        thread_id = f"fake-{os.getpid()}-{count}"
        threads.add(thread_id)
        send({"id": rid, "result": thread_result(thread_id)})
    elif method == "thread/resume":
        if params["threadId"] in threads or params["threadId"].startswith("old-"):
            threads.add(params["threadId"])
            send({"id": rid, "result": thread_result(params["threadId"])})
        else:
            send({"id": rid, "error": {"code": -32600, "message": "no rollout found"}})
    elif method == "turn/start":
        thread_id = params["threadId"]
        text = params["input"][0]["text"]
        send({"id": rid, "result": {"turn": {"id": "turn-1"}}})
        if text == "죽어":
            send({"method": "item/agentMessage/delta", "params": {"threadId": thread_id, "itemId": "a", "delta": "으"}})
            sys.exit(1)
        reply = f"들었어: {text}"
        if text == "명령":
            send({"id": 9001, "method": "item/commandExecution/requestApproval", "params": {"threadId": thread_id, "command": "dir"}})
            answer = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
            reply = "승인 답: " + json.dumps(answer.get("result") or answer.get("error"), ensure_ascii=False)
        for piece in (reply[:3], reply[3:]):
            send({"method": "item/agentMessage/delta", "params": {"threadId": thread_id, "itemId": "a", "delta": piece}})
        send({"method": "thread/tokenUsage/updated", "params": {"threadId": thread_id, "tokenUsage": {"last": {"inputTokens": 10}}}})
        send({"method": "turn/completed", "params": {"threadId": thread_id, "turn": {"id": "turn-1", "status": "completed"}}})
    elif rid is not None:
        send({"id": rid, "result": {}})
