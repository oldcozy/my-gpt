from tests.conftest import PASSWORD, events


def test_health_needs_no_login(clients):
    assert clients().get("/health").json() == {"ok": True}


def test_api_needs_login(clients):
    client = clients()
    for path in ("/api/me", "/api/conversations", "/api/status"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/conversations").status_code == 401


def test_login_and_wrong_password(clients):
    client = clients()
    assert client.post("/api/login", json={"username": "me", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/login", json={"username": "nobody", "password": PASSWORD}).status_code == 401
    assert client.post("/api/login", json={"username": "ME", "password": PASSWORD}).status_code == 200
    me = client.get("/api/me").json()["user"]
    assert me == {"id": 1, "username": "me", "name": "나", "is_admin": True}


def test_login_locks_after_many_failures(clients):
    client = clients()
    for _ in range(5):
        assert client.post("/api/login", json={"username": "seul", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/login", json={"username": "seul", "password": PASSWORD}).status_code == 429


def test_two_devices_stay_logged_in(clients):
    phone, laptop = clients("me"), clients("me")
    assert phone.get("/api/me").status_code == 200
    assert laptop.get("/api/me").status_code == 200
    phone.post("/api/logout")
    assert phone.get("/api/me").status_code == 401
    assert laptop.get("/api/me").status_code == 200  # 다른 기기는 그대로


def test_password_change_logs_out_other_devices(clients):
    phone, laptop = clients("seul"), clients("seul")
    assert phone.post("/api/password", json={"current": "wrong-password", "new": "new-password-2"}).status_code == 400
    assert phone.post("/api/password", json={"current": PASSWORD, "new": ""}).status_code == 400  # 빈 것만 막는다
    assert phone.post("/api/password", json={"current": PASSWORD, "new": "a"}).status_code == 200  # 길이 제한은 없다
    assert phone.post("/api/password", json={"current": "a", "new": PASSWORD}).status_code == 200
    assert phone.post("/api/password", json={"current": PASSWORD, "new": "new-password-2"}).status_code == 200
    assert phone.get("/api/me").status_code == 200
    assert laptop.get("/api/me").status_code == 401


def test_cross_site_requests_are_refused(clients):
    client = clients("me")
    assert client.post("/api/conversations", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/conversations", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/conversations", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_send_message_streams_and_saves(clients, brain):
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    assert client.get("/api/conversations").json()["conversations"] == []  # 빈 대화는 목록에 없다
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "안녕, 반가워"})
    assert response.headers["content-type"].startswith("text/event-stream")
    got = events(response)
    assert got[0]["type"] == "start" and got[-1]["type"] == "done"
    assert got[-1]["message"]["content"] == "들었어: 안녕, 반가워"

    saved = client.get(f"/api/conversations/{conversation_id}").json()
    assert saved["title"] == "안녕, 반가워"
    assert [(m["role"], m["status"]) for m in saved["messages"]] == [("user", "done"), ("assistant", "done")]
    assert saved["live"] is False

    # 이어 가면 같은 스레드를 쓴다
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "또 왔어"})
    assert brain.turns[1].thread_id == "fake-1"
    assert [m["content"] for m in brain.turns[1].history] == ["안녕, 반가워", "들었어: 안녕, 반가워"]
    assert [c["id"] for c in client.get("/api/conversations").json()["conversations"]] == [conversation_id]


def test_brain_failure_is_saved_as_error(clients, brain):
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    brain.fail = True
    got = events(client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "안녕"}))
    assert got[-1]["type"] == "error"
    assert got[-1]["message"]["note"] == "두뇌가 답하지 못했어요."
    # 실패한 답은 다음 차례의 지난 대화에 넣지 않는다
    brain.fail = False
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "다시"})
    assert [m["content"] for m in brain.turns[-1].history] == ["안녕"]


def test_people_cannot_see_each_others_conversations(clients):
    me, seul = clients("me"), clients("seul")
    conversation_id = me.post("/api/conversations").json()["id"]
    me.post(f"/api/conversations/{conversation_id}/messages", json={"text": "비밀 이야기"})
    assert seul.get("/api/conversations").json()["conversations"] == []
    assert seul.get(f"/api/conversations/{conversation_id}").status_code == 404
    assert seul.post(f"/api/conversations/{conversation_id}/messages", json={"text": "끼어들기"}).status_code == 404
    assert seul.delete(f"/api/conversations/{conversation_id}").status_code == 404
    assert seul.patch(f"/api/conversations/{conversation_id}", json={"title": "x"}).status_code == 404
    assert seul.get(f"/api/conversations/{conversation_id}/stream").status_code == 404


def test_delete_conversation(clients, brain):
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "안녕"})
    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 200
    assert client.get(f"/api/conversations/{conversation_id}").status_code == 404
    assert brain.forgotten == ["fake-1"]  # 코덱스 쪽 기록도 지워 달라고 했다


def test_status_hides_account_from_non_admin(clients):
    assert "account" in clients("me").get("/api/status").json()["brain"]
    data = clients("seul").get("/api/status").json()
    assert "account" not in data["brain"]
    assert data["limits"]["five_hours"]["used_percent"] == 12
    assert data["limits"]["week"]["used_percent"] == 34


def test_changed_rules_reach_ongoing_conversations(clients, brain):
    """성격 글이 바뀌면, 하던 대화도 다음 말부터 새 안내를 따른다(지난 대화를 넣어 새 스레드로 갈아탄다)."""
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "안녕"})
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "또"})
    assert brain.chats[-1].thread_id == "fake-1"  # 안내가 그대로면 같은 스레드를 쓴다

    assert client.put("/api/settings/personality", json={"text": "너는 시를 좋아하는 친구야."}).status_code == 200
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "말투 바뀌었어?"})
    turn = brain.chats[-1]
    assert turn.thread_id is None and turn.base_instructions.startswith("너는 시를 좋아하는 친구야.")
    assert [m["content"] for m in turn.history][:2] == ["안녕", "들었어: 안녕"]  # 지난 대화를 들고 간다
    assert brain.forgotten == ["fake-1"]  # 옛 스레드 기록은 지운다

    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "한 번 더"})
    assert brain.chats[-1].thread_id == "fake-2"  # 그 뒤로는 새 스레드를 이어 쓴다
