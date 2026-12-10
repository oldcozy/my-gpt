"""app/changes.py의 진짜 CHANGES 목록 모양을 검사한다(사람이 손으로 더하므로 실수를 잡는다)."""

from __future__ import annotations

import re
from datetime import date

from app.changes import CHANGES

ALLOWED_KEYS = {"id", "title", "items"}
ID_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d+))?$")


def _sort_key(change_id: str) -> tuple[date, int]:
    """(날짜, 번호). 번호 없는 것은 1로 본다."""
    found = ID_PATTERN.match(change_id)
    assert found, f"id 꼴이 틀려요: {change_id!r} (YYYY-MM-DD 또는 YYYY-MM-DD-숫자)"
    try:
        day = date.fromisoformat(found.group(1))
    except ValueError:
        raise AssertionError(f"없는 날짜예요: {change_id!r}") from None
    return day, int(found.group(2) or 1)


def check_changes(changes: list[dict]) -> None:
    """목록이 규칙에 맞는지 본다. 어기면 AssertionError."""
    assert changes, "소식 목록이 비었어요"

    ids = []
    for change in changes:
        assert isinstance(change, dict), f"항목이 딕셔너리가 아니에요: {change!r}"
        assert set(change) == ALLOWED_KEYS, f"키가 id·title·items만이어야 해요: {sorted(change)}"
        assert isinstance(change["id"], str), f"id가 문자열이 아니에요: {change['id']!r}"
        title = change["title"]
        assert isinstance(title, str) and title.strip(), f"title이 비었거나 문자열이 아니에요: {change['id']}"
        items = change["items"]
        assert isinstance(items, list) and items, f"items가 비었거나 목록이 아니에요: {change['id']}"
        for item in items:
            assert isinstance(item, str) and item.strip(), f"items에 빈 값이 있어요: {change['id']}"
        ids.append(change["id"])

    assert len(set(ids)) == len(ids), f"id가 겹쳐요: {ids}"

    keys = [_sort_key(change_id) for change_id in ids]
    for newer, older, newer_id, older_id in zip(keys, keys[1:], ids, ids[1:]):
        assert newer >= older, f"최근 것이 앞이어야 해요: {newer_id} 다음에 {older_id}"


def _entry(change_id: str, items: list | None = None) -> dict:
    return {"id": change_id, "title": "제목", "items": ["내용"] if items is None else items}


def test_real_changes_follow_the_rules():
    check_changes(CHANGES)


def test_check_accepts_good_list():
    check_changes([_entry("2026-12-09"), _entry("2026-12-08-2"), _entry("2026-12-08")])


def test_check_rejects_empty_list():
    try:
        check_changes([])
    except AssertionError:
        return
    raise AssertionError("빈 목록을 잡지 못했어요")


def _rejects(changes: list[dict]) -> bool:
    try:
        check_changes(changes)
    except AssertionError:
        return True
    return False


def test_check_rejects_duplicate_ids():
    assert _rejects([_entry("2026-12-08"), _entry("2026-12-08")])


def test_check_rejects_empty_items():
    assert _rejects([_entry("2026-12-08", [])])
    assert _rejects([_entry("2026-12-08", ["  "])])


def test_check_rejects_bad_shape():
    assert _rejects([{"id": "2026-12-08", "title": "제목"}])
    assert _rejects([{**_entry("2026-12-08"), "extra": 1}])
    assert _rejects([{**_entry("2026-12-08"), "title": " "}])
    assert _rejects([_entry("12월 8일")])
    assert _rejects([_entry("2026-13-40")])


def test_check_rejects_reversed_order():
    assert _rejects([_entry("2026-12-08"), _entry("2026-12-09")])
    # 같은 날이면 번호 큰 것이 앞, 번호 없는 것은 1
    assert _rejects([_entry("2026-12-08"), _entry("2026-12-08-2")])
    assert _rejects([_entry("2026-12-08-2"), _entry("2026-12-08-3")])
