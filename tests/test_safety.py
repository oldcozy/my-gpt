from app.brain import safety


def test_locked_config_wins_over_extra():
    args = safety.config_args(("features.shell_tool=true", "mcp_servers.x.enabled=false"))
    values = args[1::2]
    assert "features.shell_tool=true" not in values  # 잠근 설정은 덮어쓸 수 없다
    assert "features.shell_tool=false" in values
    assert "mcp_servers.x.enabled=false" in values
    assert 'sandbox_mode="read-only"' in values
    assert 'approval_policy="never"' in values
    assert 'web_search="disabled"' in values


def test_thread_must_be_locked_down():
    good = {"sandbox": {"type": "readOnly", "networkAccess": False}, "approvalPolicy": "never"}
    assert safety.check_thread(good) is None
    assert safety.check_thread({**good, "sandbox": {"type": "workspaceWrite", "networkAccess": False}})
    assert safety.check_thread({**good, "sandbox": {"type": "readOnly", "networkAccess": True}})
    assert safety.check_thread({**good, "approvalPolicy": "on-request"})
    assert safety.check_thread({})


def test_tool_servers_are_refused():
    assert safety.check_tool_servers([]) is None
    assert safety.check_tool_servers([{"name": "off", "tools": {}}]) is None
    assert "node_repl" in safety.check_tool_servers([{"name": "node_repl", "tools": {"run": {}}}])


def test_workdir_must_be_empty(tmp_path):
    assert safety.check_workdir(tmp_path / "work") is None
    (tmp_path / "work" / "secret.txt").write_text("x")
    assert safety.check_workdir(tmp_path / "work")


def test_every_server_request_is_declined():
    assert safety.decline("item/commandExecution/requestApproval") == {"result": {"decision": "decline"}}
    assert safety.decline("item/fileChange/requestApproval") == {"result": {"decision": "decline"}}
    assert safety.decline("execCommandApproval") == {"result": {"decision": "denied"}}
    assert safety.decline("applyPatchApproval") == {"result": {"decision": "denied"}}
    assert safety.decline("mcpServer/elicitation/request") == {"result": {"action": "decline"}}
    for other in ("item/permissions/requestApproval", "item/tool/call", "item/tool/requestUserInput", "something/new"):
        assert "error" in safety.decline(other)
