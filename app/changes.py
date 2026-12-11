"""업데이트 소식. 앱을 연 사람이 아직 못 본 소식이 있으면 화면에 한 번 띄운다.

사용자 눈에 보이는 것이 바뀌는 배포마다 맨 위에 한 덩어리를 더한다. 쉬운 말로, 사용자에게 말하듯 쓴다.
id는 겹치지 않게(같은 날 두 번이면 2026-12-08-2처럼). 이미 나간 것은 고치지 않는다.
"""

from __future__ import annotations

from app import db

CHANGES: list[dict] = [
    {
        "id": "2026-12-11",
        "title": "웹 검색이 다시 돼요",
        "items": [
            "서버에 검색에 필요한 부품이 빠져 있어서 '검색 도구를 시작하지 못했다'는 답이 나왔어요. 고쳤어요.",
            "전에 검색이 안 된다고 답했던 대화도, 다시 물어보면 이제 찾아보고 답해요.",
        ],
    },
    {
        "id": "2026-12-08-3",
        "title": "웹 검색이 훨씬 빨라졌어요",
        "items": [
            "이제 ChatGPT처럼 대화하면서 바로 찾아보고 답해요. 찾아봐야 하는 질문도 보통 10~20초면 답이 시작돼요.",
            "같은 대화에서 이어 물으면 더 빨라요(몇 초).",
        ],
    },
    {
        "id": "2026-12-08-2",
        "title": "웹 검색이 더 꼼꼼해졌어요",
        "items": [
            "[웹 검색] 단추가 없어졌어요. 찾아봐야 하는 질문이면 언제나 알아서 찾아봐요.",
            "추천·비교·제도·가격처럼 찾아볼 일을 더 넓게 알아보고, 여러 곳을 확인해서 출처와 함께 자세히 답해요.",
            "조건이 조금 빠져도 되묻기보다 먼저 찾아서 답하고, 필요하면 그다음에 물어봐요. 대신 답이 시작되기까지 조금 더 걸릴 수 있어요.",
        ],
    },
    {
        "id": "2026-12-08",
        "title": "12월 8일 업데이트",
        "items": [
            "[웹 검색] 단추를 안 눌러도, 날씨·뉴스·가격처럼 찾아봐야 하는 질문이면 알아서 웹에서 찾아보고 답해요. 단추를 누르면 꼭 찾아봐요.",
            "대화 속 사진을 누르면 화면 가득 크게 보여요. 사진을 한 번 더 누르면 원래 크기로 커지고, 바깥이나 ✕를 누르면 닫혀요.",
            "앞으로 업데이트가 있으면 앱을 처음 열 때 이렇게 알려 드릴게요.",
        ],
    },
]


def unseen(seen: str | None) -> list[dict]:
    """아직 못 본 소식(최근 것부터). 처음이거나 모르는 값이면 가장 최근 것 하나만."""
    ids = [change["id"] for change in CHANGES]
    if seen in ids:
        return CHANGES[: ids.index(seen)]
    return CHANGES[:1]


def unseen_for(user_id: int) -> list[dict]:
    found = db.row("SELECT seen_changes FROM users WHERE id=?", (user_id,))
    return unseen(found["seen_changes"] if found else None)


def mark_seen(user_id: int) -> None:
    if CHANGES:
        db.run("UPDATE users SET seen_changes=? WHERE id=?", (CHANGES[0]["id"], user_id))
