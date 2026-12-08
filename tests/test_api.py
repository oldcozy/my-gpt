from app import auth, config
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


def test_long_conversation_moves_to_a_lighter_thread(clients, brain):
    """두뇌가 읽는 양이 한도를 넘으면, 다음 메시지는 최근 대화만 들고 새 스레드로 넘어간다."""
    from app import chat

    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    brain.usage = {"inputTokens": 12000}
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "옛날 이야기 " + "가" * 7000})
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "둘째"})
    assert brain.chats[-1].thread_id == "fake-1"  # 아직 가볍다

    brain.usage = {"inputTokens": chat.MAX_CONTEXT_TOKENS + 1}
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "셋째"})
    brain.usage = {"inputTokens": 9000}
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "넷째"})
    turn = brain.chats[-1]
    assert turn.thread_id is None  # 새 스레드
    carried = [m["content"] for m in turn.history]
    assert carried[-2:] == ["셋째", "들었어: 셋째"]  # 최근 것은 들고 가고
    assert not any(c.startswith("옛날 이야기") for c in carried)  # 아주 긴 옛 이야기는 두고 간다
    assert brain.forgotten == ["fake-1"]

    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "다섯째"})
    assert brain.chats[-1].thread_id == "fake-2"  # 가벼워졌으니 새 스레드를 이어 쓴다


def test_conversation_can_search_the_web_itself(clients, brain):
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "오늘 날씨 어때?"})
    # ChatGPT처럼 대화 두뇌가 직접 찾는다: 대화 스레드에 웹 검색이 켜지고, 따로 찾아보는 차례는 없다
    (turn,) = brain.turns
    assert turn.web and not turn.ephemeral and turn.text == "오늘 날씨 어때?"
    # 예전 화면이 보내는 web 값은 그냥 무시한다
    assert client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "또", "web": True}).status_code == 200
    # 기억 정리에는 웹 검색을 켜지 않는다
    assert all(not t.web for t in brain.turns if t.output_schema is not None)


def test_no_web_when_web_search_is_off(clients, brain, monkeypatch):
    monkeypatch.setenv("MYGPT_WEB_SEARCH", "0")
    config.get_settings.cache_clear()
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "날씨 어때?"})
    assert not any(turn.web for turn in brain.turns)


def test_pick_model_and_effort_per_conversation(clients, brain):
    client = clients("me")
    listed = client.get("/api/models").json()
    assert [m["id"] for m in listed["models"]] == ["gpt-6.2-sol", "gpt-6-luna"]
    assert listed["default_model"] == "gpt-6.2-sol"
    luna = listed["models"][1]
    assert "한도를 아껴요" in luna["note"] and luna["efforts"] == ["low", "medium"]

    conversation_id = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "안녕", "model": "gpt-6-luna", "effort": "low"})
    assert (brain.chats[-1].model, brain.chats[-1].effort) == ("gpt-6-luna", "low")
    saved = client.get(f"/api/conversations/{conversation_id}").json()
    assert (saved["model"], saved["effort"]) == ("gpt-6-luna", "low")

    # 그 모델이 못 하는 생각 깊이는 기본값으로
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "깊게", "model": "gpt-6-luna", "effort": "high"})
    assert (brain.chats[-1].model, brain.chats[-1].effort) == ("gpt-6-luna", None)
    # 같은 대화에서 모델을 바꿀 수 있다(스레드는 그대로)
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "바꿔", "model": "gpt-6.2-sol", "effort": "high"})
    assert (brain.chats[-1].model, brain.chats[-1].effort, brain.chats[-1].thread_id) == ("gpt-6.2-sol", "high", "fake-1")
    # 안 고르면 기본값
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "그냥"})
    assert (brain.chats[-1].model, brain.chats[-1].effort) == (None, None)

    for bad in ({"model": "gpt-누군가"}, {"effort": "ultra"}):
        assert client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "x", **bad}).status_code == 400


def test_screen_files_carry_a_version(clients):
    client = clients("me")
    page = client.get("/")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
    version = page.text.split('/app.js?v=')[1][:10]
    assert f'/style.css?v={version}"' in page.text
    assert f'from "/draw.js?v={version}"' in client.get(f"/app.js?v={version}").text
    assert client.get(f"/style.css?v={version}").status_code == 200
    assert client.get("/index.html").text == page.text


def test_someone_else_cannot_lock_me_out(clients):
    # 다른 곳(IP)에서 내 아이디로 계속 틀려도, 내가 있는 곳에서는 로그인된다
    attacker, me = clients(), clients()
    elsewhere = {"CF-Connecting-IP": "203.0.113.9"}
    for _ in range(6):
        attacker.post("/api/login", json={"username": "seul", "password": "wrong"}, headers=elsewhere)
    assert attacker.post("/api/login", json={"username": "seul", "password": PASSWORD}, headers=elsewhere).status_code == 429
    assert me.post("/api/login", json={"username": "seul", "password": PASSWORD}).status_code == 200


def test_one_place_cannot_try_many_names(clients):
    client = clients()
    place = {"CF-Connecting-IP": "203.0.113.10"}
    for index in range(auth.MAX_FAILS_PLACE):
        client.post("/api/login", json={"username": f"guess{index}", "password": "x"}, headers=place)
    assert client.post("/api/login", json={"username": "me", "password": PASSWORD}, headers=place).status_code == 429


def test_big_requests_are_refused(clients):
    client = clients("me")
    conversation_id = client.post("/api/conversations").json()["id"]
    huge = "가" * 200_000  # 600KB
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": huge})
    assert response.status_code == 413 and "너무 커요" in response.json()["message"]
    # 길이를 안 알려 주고 조각으로 보내도 읽으면서 끊는다
    chunks = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024 * 1024 for _ in range(8))
    response = client.post("/api/uploads", content=chunks, headers={"Content-Type": "image/png"})
    assert response.status_code == 413
    assert client.post("/api/uploads", content=b"x", headers={"Content-Length": "abc"}).status_code == 400


def test_update_notes_once_per_person(clients, monkeypatch):
    from app import changes

    monkeypatch.setattr(changes, "CHANGES", [
        {"id": "b", "title": "둘째", "items": ["새것"]},
        {"id": "a", "title": "첫째", "items": ["옛것"]},
    ])
    me, seul = clients("me"), clients("seul")
    # 처음 보는 사람에게는 가장 최근 것 하나만
    assert [c["id"] for c in me.get("/api/changes").json()["changes"]] == ["b"]
    assert me.post("/api/changes/seen").status_code == 200
    assert me.get("/api/changes").json()["changes"] == []  # 한 번 보면 다시 안 뜬다
    assert [c["id"] for c in seul.get("/api/changes").json()["changes"]] == ["b"]  # 사람마다 따로

    # 새 소식이 둘 쌓이면 못 본 것만 최근 것부터
    monkeypatch.setattr(changes, "CHANGES", [{"id": "d", "title": "넷째", "items": []}, {"id": "c", "title": "셋째", "items": []}, *changes.CHANGES])
    assert [c["id"] for c in me.get("/api/changes").json()["changes"]] == ["d", "c"]
