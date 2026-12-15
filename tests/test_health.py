import pytest

from app import main


@pytest.fixture
def calls(brain):
    brain.status_calls = 0
    original = brain.status

    async def counted():
        brain.status_calls += 1
        return await original()

    brain.status = counted
    return brain


def test_logged_in_is_one(clients, calls):
    response = clients().get("/health/brain.txt")
    assert response.status_code == 200
    assert response.text.splitlines()[0] == "1"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("text/plain")
    assert "fake@example.com" not in response.text


def test_logged_out_is_zero(clients, brain):
    async def out():
        return {"logged_in": False}

    brain.status = out
    assert clients().get("/health/brain.txt").text.splitlines()[0] == "0"


def test_logged_out_with_problem_is_minus_one(clients, brain):
    async def failed():
        return {"logged_in": False, "problem": "두뇌에 묻지 못했어요"}

    brain.status = failed
    assert clients().get("/health/brain.txt").text.splitlines()[0] == "-1"


def test_status_error_is_minus_one(clients, brain):
    async def broken():
        raise RuntimeError("x")

    brain.status = broken
    response = clients().get("/health/brain.txt")
    assert response.status_code == 200
    assert response.text.splitlines()[0] == "-1"


def test_not_running_is_minus_one_without_asking(clients, calls):
    calls.is_running = lambda: False
    assert clients().get("/health/brain.txt").text.splitlines()[0] == "-1"
    assert calls.status_calls == 0


@pytest.mark.parametrize("header", ["cf-connecting-ip", "cf-ray"])
def test_cloudflare_requests_get_404(clients, header):
    assert clients().get("/health/brain.txt", headers={header: "1"}).status_code == 404


def test_cached_for_sixty_seconds(clients, calls, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: now[0])
    device = clients()
    device.get("/health/brain.txt")
    now[0] += 30
    device.get("/health/brain.txt")
    assert calls.status_calls == 1
    now[0] += 31
    device.get("/health/brain.txt")
    assert calls.status_calls == 2
