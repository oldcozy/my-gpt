from pathlib import Path

from app import persona
from app.brain import safety
from tests.conftest import events

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32  # 머리글자만 PNG인 시험용 조각
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def upload(client, data=PNG):
    return client.post("/api/uploads", content=data, headers={"Content-Type": "image/png"})


def test_upload_needs_login_and_must_be_an_image(clients):
    assert upload(clients()).status_code == 401
    client = clients("me")
    assert upload(client, b"").status_code == 400
    assert upload(client, b"<html>not an image</html>").status_code == 400
    assert upload(client, b"MZ" + b"\x00" * 64).status_code == 400
    assert upload(client, JPEG).status_code == 200


def test_send_message_with_photo(clients, brain):
    client = clients("me")
    upload_id = upload(client).json()["id"]
    conversation_id = client.post("/api/conversations").json()["id"]
    got = events(client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "", "images": [upload_id]}))
    assert got[0]["user_message"]["images"] == [upload_id]
    assert got[0]["title"] == "사진"
    assert got[-1]["type"] == "done"

    # 두뇌에게는 우리가 저장한 파일 경로가 간다. 그 파일은 작업 폴더 밖(uploads)에 있다.
    (path,) = brain.chats[-1].images
    assert Path(path).is_file() and Path(path).parent.name == "uploads" and Path(path).name == f"{upload_id}.png"

    saved = client.get(f"/api/conversations/{conversation_id}").json()["messages"]
    assert saved[0]["images"] == [upload_id] and saved[1]["images"] == []
    response = client.get(f"/api/uploads/{upload_id}")
    assert response.status_code == 200 and response.headers["content-type"] == "image/png" and response.content == PNG

    # 같은 사진을 다른 메시지에 또 붙일 수는 없다
    assert client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "또", "images": [upload_id]}).status_code == 404
    # 사진만 있던 차례도 다음 차례의 지난 대화에 들어간다
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "어때?"})
    assert [m["content"] for m in brain.chats[-1].history] == ["", "들었어: "]

    # 대화를 지우면 사진 파일도 지워진다
    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 200
    assert not Path(path).exists()
    assert client.get(f"/api/uploads/{upload_id}").status_code == 404


def test_photos_are_private_and_limited(clients):
    me, seul = clients("me"), clients("seul")
    mine = upload(me).json()["id"]
    assert seul.get(f"/api/uploads/{mine}").status_code == 404
    conversation_id = seul.post("/api/conversations").json()["id"]
    # 남의 사진을 내 메시지에 붙일 수 없다
    assert seul.post(f"/api/conversations/{conversation_id}/messages", json={"text": "훔쳐보기", "images": [mine]}).status_code == 404
    assert seul.post(f"/api/conversations/{conversation_id}/messages", json={"text": "x", "images": ["../../mygpt.db"]}).status_code == 404
    five = [upload(seul).json()["id"] for _ in range(5)]
    assert seul.post(f"/api/conversations/{conversation_id}/messages", json={"text": "많이", "images": five}).status_code == 400
    assert seul.post(f"/api/conversations/{conversation_id}/messages", json={"text": "", "images": []}).status_code == 400


def test_web_search_is_the_only_switch():
    off = safety.config_args()[1::2]
    on = safety.config_args(("web_search=\"disabled\"", "features.shell_tool=true"), web_search=True)[1::2]
    assert 'web_search="disabled"' in off and 'web_search="live"' not in off
    assert 'web_search="live"' in on and 'web_search="disabled"' not in on
    # 웹 검색을 켜도 나머지 잠금은 그대로다
    assert set(off) - {'web_search="disabled"'} == set(on) - {'web_search="live"'}
    assert "features.shell_tool=false" in on and 'sandbox_mode="read-only"' in on


def test_rules_match_the_web_search_setting():
    assert "웹 검색을 직접 할 수 있어" in persona.fixed_rules(True)
    assert "인터넷을 찾아볼 수 없어" in persona.fixed_rules(False)
    assert "웹 검색을 직접" not in persona.fixed_rules(False)
    for rules in (persona.fixed_rules(True), persona.fixed_rules(False)):
        assert "명령을 실행" in rules


def test_personal_images_per_person(clients):
    me, seul = clients("me"), clients("seul")
    assert me.get("/api/me").json()["personal"] == {"background": None, "avatar": None}
    assert me.get("/api/personal/background").status_code == 404
    assert me.put("/api/personal/background", content=b"not an image").status_code == 400
    assert me.put("/api/personal/secret", content=PNG).status_code == 404

    first = me.put("/api/personal/background", content=PNG).json()["personal"]
    assert first["background"] and first["avatar"] is None
    assert me.get("/api/personal/background").content == PNG
    # 다른 사람에게는 보이지 않는다
    assert seul.get("/api/personal/background").status_code == 404
    assert seul.get("/api/me").json()["personal"]["background"] is None

    # 바꾸면 주소에 붙는 값이 바뀌고, 옛 파일은 지워진다
    second = me.put("/api/personal/background", content=JPEG).json()["personal"]
    assert second["background"] != first["background"]
    assert me.get("/api/personal/background").headers["content-type"] == "image/jpeg"
    assert me.put("/api/personal/avatar", content=PNG).status_code == 200
    from app import uploads
    assert len(list(uploads.folder().glob("personal-1-*"))) == 2

    assert me.delete("/api/personal/background").json()["personal"]["background"] is None
    assert me.get("/api/personal/background").status_code == 404
    assert me.get("/api/personal/avatar").status_code == 200
    assert clients().get("/api/personal/avatar").status_code == 401


def test_too_many_unsent_photos_are_refused(clients):
    client = clients("me")
    for _ in range(20):
        assert upload(client).status_code == 200
    assert upload(client).status_code == 429
