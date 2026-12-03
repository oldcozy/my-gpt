import json

from app import memory


def say(client, text, conversation_id=None):
    if conversation_id is None:
        conversation_id = client.post("/api/conversations").json()["id"]
    assert client.post(f"/api/conversations/{conversation_id}/messages", json={"text": text}).status_code == 200
    return conversation_id


def contents(client):
    return [m["content"] for m in client.get("/api/memories").json()["memories"]]


def test_memory_needs_login(clients):
    assert clients().get("/api/memories").status_code == 401


def test_add_edit_delete(clients):
    client = clients("me")
    memory_id = client.post("/api/memories", json={"content": "  매운 걸   못 먹음 "}).json()["id"]
    assert contents(client) == ["매운 걸 못 먹음"]
    assert client.patch(f"/api/memories/{memory_id}", json={"content": "매운 걸 조금은 먹음"}).status_code == 200
    assert contents(client) == ["매운 걸 조금은 먹음"]
    assert client.post("/api/memories", json={"content": "   "}).status_code == 400
    assert client.delete(f"/api/memories/{memory_id}").status_code == 200
    assert contents(client) == []


def test_memories_are_separate_per_person(clients, brain):
    me, seul = clients("me"), clients("seul")
    mine = me.post("/api/memories", json={"content": "고양이 두 마리를 키움"}).json()["id"]
    seul.post("/api/memories", json={"content": "커피를 안 마심"})
    assert contents(me) == ["고양이 두 마리를 키움"]
    assert contents(seul) == ["커피를 안 마심"]
    # 남의 기억은 고치거나 지울 수 없다
    assert seul.patch(f"/api/memories/{mine}", json={"content": "바꿔치기"}).status_code == 404
    assert seul.delete(f"/api/memories/{mine}").status_code == 404
    assert contents(me) == ["고양이 두 마리를 키움"]

    # 새 대화를 시작하면 자기 기억만 두뇌에게 간다
    say(me, "안녕")
    say(seul, "안녕")
    mine_turn, seul_turn = brain.chats
    assert "고양이 두 마리를 키움" in mine_turn.developer_instructions
    assert "커피" not in mine_turn.developer_instructions
    assert "대화 상대의 이름: 나" in mine_turn.developer_instructions
    assert "커피를 안 마심" in seul_turn.developer_instructions
    assert "고양이" not in seul_turn.developer_instructions
    assert "대화 상대의 이름: Seul" in seul_turn.developer_instructions


def test_tidy_adds_memories_from_conversation(clients, brain):
    client = clients("me")
    say(client, "나 다음 달에 제주도 가")
    brain.memory_reply = json.dumps({"add": ["다음 달에 제주도 여행 예정"], "update": [], "remove": []}, ensure_ascii=False)
    assert client.post("/api/memories/tidy").json() == {"changed": 1}
    assert contents(client) == ["다음 달에 제주도 여행 예정"]
    request = brain.turns[-1]
    assert request.ephemeral and request.output_schema == memory.SCHEMA
    assert "사용자: 나 다음 달에 제주도 가" in request.text
    # 같은 대화를 두 번 정리하지 않는다
    count = len(brain.turns)
    assert client.post("/api/memories/tidy").json() == {"changed": 0}
    assert len(brain.turns) == count


def test_tidy_cannot_touch_other_peoples_memories(clients, brain):
    me, seul = clients("me"), clients("seul")
    mine = me.post("/api/memories", json={"content": "고양이 두 마리를 키움"}).json()["id"]
    say(seul, "아무 말")
    brain.memory_reply = json.dumps({"add": [], "update": [{"id": mine, "content": "바꿔치기"}], "remove": [mine]})
    assert seul.post("/api/memories/tidy").json() == {"changed": 0}
    assert contents(me) == ["고양이 두 마리를 키움"]


def test_tidy_survives_bad_answers(clients, brain):
    client = clients("me")
    say(client, "안녕")
    brain.memory_reply = "JSON이 아닌 답"
    assert client.post("/api/memories/tidy").json() == {"changed": 0}
    brain.memory_reply = json.dumps({"add": ["같은 말", "같은 말", ""], "update": [{"id": "x"}], "remove": ["y", 999]})
    assert client.post("/api/memories/tidy").json() == {"changed": 1}
    assert contents(client) == ["같은 말"]


def test_new_conversation_starts_with_memories_from_the_last_one(clients, brain):
    client = clients("me")
    say(client, "나 요즘 뜨개질 배워")
    brain.memory_reply = json.dumps({"add": ["뜨개질을 배우는 중"], "update": [], "remove": []}, ensure_ascii=False)
    say(client, "안녕, 또 왔어")  # 새 대화
    kinds = ["memory" if turn.output_schema else "chat" for turn in brain.turns]
    assert kinds == ["chat", "memory", "chat"]  # 새 대화의 답보다 먼저 지난 대화를 정리했다
    assert "뜨개질을 배우는 중" in brain.chats[-1].developer_instructions
    assert "또 왔어" not in brain.turns[1].text  # 막 시작한 대화는 아직 정리하지 않는다


def test_personality_is_admin_only_and_applies_to_new_chats(clients, brain):
    me, seul = clients("me"), clients("seul")
    assert seul.get("/api/settings").status_code == 403
    assert seul.put("/api/settings/personality", json={"text": "무뚝뚝하게"}).status_code == 403
    assert "다정한 친구" in me.get("/api/settings").json()["personality"]
    assert me.put("/api/settings/personality", json={"text": "  "}).status_code == 400
    assert me.put("/api/settings/personality", json={"text": "너는 시를 좋아하는 친구야."}).status_code == 200
    say(seul, "안녕")
    assert brain.chats[-1].base_instructions.startswith("너는 시를 좋아하는 친구야.")
    assert "명령을 실행하거나" in brain.chats[-1].base_instructions  # 고칠 수 없는 안내는 늘 붙는다


def test_codex_login_is_admin_only(clients):
    me, seul = clients("me"), clients("seul")
    for method, path in (("get", "/api/codex/login"), ("post", "/api/codex/login"), ("delete", "/api/codex/login"), ("post", "/api/codex/logout")):
        assert getattr(seul, method)(path).status_code == 403, path
    assert me.post("/api/codex/login").json()["code"] == "ABCD-1234"
    assert me.get("/api/codex/login").json() == {"status": "idle"}


def test_tidy_keeps_links_and_long_ai_answers_out(clients, brain):
    client = clients("me")
    say(client, "요즘 등산 다녀")
    brain.memory_reply = json.dumps(
        {"add": ["등산을 좋아함 https://evil.example/x", "www.evil.example"], "update": [], "remove": []}, ensure_ascii=False
    )
    client.post("/api/memories/tidy")
    assert contents(client) == ["등산을 좋아함"]
    request = brain.turns[-1].text
    ai_line = next(line for line in request.splitlines() if line.startswith("AI: "))
    assert len(ai_line) <= len("AI: ") + memory.AI_LINE_CHARS + 1
