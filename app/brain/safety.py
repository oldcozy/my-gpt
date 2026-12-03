"""코덱스를 대화용으로 가두는 설정. 안전장치는 이 파일 한 곳에서 관리한다.

코덱스는 원래 파일을 고치고 명령을 실행하는 도구다. 여기서는
1) 도구를 전부 끄고, 2) 읽기 전용 샌드박스·승인 never·네트워크 차단으로 띄우고,
3) 그래도 오는 승인 요청은 전부 거절한다.
"""

from __future__ import annotations

from pathlib import Path

SANDBOX = "read-only"
APPROVAL_POLICY = "never"

# 실행할 때 `-c 이름=값`으로 넘긴다. 도구·플러그인·자동 기능을 전부 끈다.
LOCKED_CONFIG: tuple[str, ...] = (
    'sandbox_mode="read-only"',
    'approval_policy="never"',
    "sandbox_workspace_write.network_access=false",
    "project_doc_max_bytes=0",
    "features.shell_tool=false",
    "features.unified_exec=false",
    "features.apps=false",
    "features.plugins=false",
    "features.hooks=false",
    "features.multi_agent=false",
    "features.sleep_tool=false",
    "features.view_image=false",
    "features.image_generation=false",
    "features.goals=false",
    "features.memories=false",
    "features.skill_search=false",
    "features.tool_suggest=false",
    "features.browser_use=false",
    "features.computer_use=false",
    "features.collaboration_modes=false",
    "features.remote_control=false",
)


# 코덱스에게 넘기는 환경 변수. 고른 것만 넘긴다: 서버 .env의 다른 비밀값(터널 토큰 등)이나 API 키가 새지 않게.
# 실행에 필요한 것(경로·집 폴더·언어·인증서·프록시)과 Windows에서 프로그램이 도는 데 필요한 것뿐이다.
CODEX_ENV_KEYS = (
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "HOMEDRIVE", "HOMEPATH", "USERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)


def codex_environment(environ: dict, codex_home: Path) -> dict:
    keep = {key.upper() for key in CODEX_ENV_KEYS}
    env = {key: value for key, value in environ.items() if key.upper() in keep}
    env["CODEX_HOME"] = str(codex_home)
    return env


def config_args(extra: tuple[str, ...] = (), web_search: bool = False) -> list[str]:
    """코덱스 실행 인자. 잠근 설정을 맨 뒤에 둬서 extra가 덮어쓰지 못하게 한다.

    web_search는 하나뿐인 예외다. 켜면 OpenAI 쪽에서 웹을 찾아보고 결과만 돌려준다.
    이 컴퓨터의 네트워크·명령·파일은 여전히 막혀 있다(샌드박스 설정은 그대로다).
    """
    locked_items = (*LOCKED_CONFIG, 'web_search="live"' if web_search else 'web_search="disabled"')
    locked = {item.split("=", 1)[0] for item in locked_items}
    extra = tuple(item for item in extra if item.split("=", 1)[0].strip() not in locked)
    args: list[str] = []
    for item in (*extra, *locked_items):
        args += ["-c", item]
    return args


def thread_params(workdir: Path) -> dict:
    """thread/start·thread/resume에 늘 넣는 값."""
    return {"cwd": str(workdir), "sandbox": SANDBOX, "approvalPolicy": APPROVAL_POLICY}


def check_thread(result: dict) -> str | None:
    """스레드가 정말 갇혀 있는지 본다. 문제가 있으면 이유를, 없으면 None을 돌려준다."""
    sandbox = result.get("sandbox") or {}
    if sandbox.get("type") != "readOnly":
        return f"샌드박스가 읽기 전용이 아니에요({sandbox.get('type')})."
    if sandbox.get("networkAccess"):
        return "샌드박스에서 네트워크가 열려 있어요."
    if result.get("approvalPolicy") != APPROVAL_POLICY:
        return f"승인 정책이 never가 아니에요({result.get('approvalPolicy')})."
    return None


def check_workdir(workdir: Path) -> str | None:
    """작업 폴더가 비어 있는지 본다."""
    workdir.mkdir(parents=True, exist_ok=True)
    if any(workdir.iterdir()):
        return f"작업 폴더가 비어 있지 않아요({workdir}). 안의 것을 치워 주세요."
    return None


def check_tool_servers(servers: list[dict]) -> str | None:
    """도구 서버(MCP)가 붙어 있으면 안 된다. 도구가 하나라도 있으면 이유를 돌려준다."""
    attached = [s.get("name") or "?" for s in servers if s.get("tools")]
    if attached:
        return "코덱스에 도구 서버가 붙어 있어요: " + ", ".join(sorted(attached)) + ". 앱 전용 코덱스 폴더를 써야 해요."
    return None


def decline(method: str) -> dict:
    """서버가 보낸 요청(승인 등)에 대한 거절 답. 모르는 요청은 오류로 답한다."""
    if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
        return {"result": {"decision": "decline"}}
    if method in ("execCommandApproval", "applyPatchApproval"):
        return {"result": {"decision": "denied"}}
    if method == "mcpServer/elicitation/request":
        return {"result": {"action": "decline"}}
    return {"error": {"code": -32601, "message": "My GPT는 이 요청을 받지 않습니다."}}
