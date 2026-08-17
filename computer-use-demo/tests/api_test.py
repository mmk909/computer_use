import json
from unittest import mock

from fastapi.testclient import TestClient

from computer_use_demo.app import app

client = TestClient(app)


def _parse_sse(text: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in text.split("\n\n")
        if line.startswith("data: ")
    ]


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_models_endpoint():
    data = client.get("/api/models").json()
    assert "defaults" in data
    assert "claude-opus-4-8" in data["models"]
    assert data["models"]["claude-opus-4-8"]["thinking_modes"] == ["adaptive", "off"]


def test_get_history_delegates_to_session_manager():
    loaded = [{"role": "user", "content": [{"type": "text", "text": "Hello"}]}]
    with mock.patch(
        "computer_use_demo.app.load_history",
        new=mock.AsyncMock(return_value=loaded),
    ):
        resp = client.get("/api/sessions/s1/history")
        assert resp.status_code == 200
        assert resp.json() == {"session_id": "s1", "messages": loaded}


def test_list_sessions_delegates_to_session_manager():
    sessions = {
        "sessions": [
            {
                "session_id": "s1",
                "message_count": 2,
                "updated_at": "2026-01-01T00:00:00",
                "last_preview": "hello",
            }
        ]
    }

    class _FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return sessions

    with mock.patch(
        "computer_use_demo.app._get_http_client",
        new=mock.MagicMock(
            return_value=mock.MagicMock(get=mock.AsyncMock(return_value=_FakeResponse()))
        ),
    ):
        resp = client.get("/api/sessions")
        assert resp.status_code == 200
        assert resp.json() == sessions


def test_chat_streams_done_event_and_saves_history():
    loaded = [{"role": "user", "content": [{"type": "text", "text": "Hello"}]}]
    final = [
        {"role": "user", "content": [{"type": "text", "text": "Hello"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Hi"}]},
    ]

    async def fake_loop(**kwargs):
        kwargs["output_callback"]({"type": "text", "text": "Hi"})
        return final

    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(return_value=loaded),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ) as save_mock,
        mock.patch("computer_use_demo.app.sampling_loop", new=fake_loop),
    ):
        resp = client.post("/api/chat", json={"session_id": "s1", "message": "Hello"})
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse(resp.text)
        assert events[0]["type"] == "start"
        assert events[0]["message"] == "Hello"
        assert "assistant_block" in [e["type"] for e in events]
        assert events[-1]["type"] == "done"
        assert events[-1]["messages"] == final

        save_mock.assert_awaited_once_with("s1", final)


def test_chat_loads_history_before_running_loop():
    async def fake_loop(**kwargs):
        assert kwargs["messages"][0] == {
            "role": "user",
            "content": [{"type": "text", "text": "prior"}],
        }
        return kwargs["messages"]

    loaded = [{"role": "user", "content": [{"type": "text", "text": "prior"}]}]
    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(return_value=loaded),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ),
        mock.patch("computer_use_demo.app.sampling_loop", new=fake_loop),
    ):
        resp = client.post("/api/chat", json={"session_id": "s1", "message": "next"})
        events = _parse_sse(resp.text)
        assert events[-1]["type"] == "done"
        assert events[-1]["messages"][0]["content"] == [
            {"type": "text", "text": "prior"}
        ]
        assert events[-1]["messages"][-1]["role"] == "user"


def test_chat_emits_error_event_when_loop_fails():
    async def failing_loop(**kwargs):
        raise RuntimeError("boom")

    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(return_value=[]),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ),
        mock.patch("computer_use_demo.app.sampling_loop", new=failing_loop),
    ):
        resp = client.post("/api/chat", json={"session_id": "s1", "message": "Hello"})
        events = _parse_sse(resp.text)
        assert events[-1]["type"] == "error"
        assert "boom" in events[-1]["message"]


def test_chat_emits_error_event_when_history_load_fails():
    async def fail_load(_session_id):
        raise ConnectionError("session_manager down")

    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(side_effect=fail_load),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ),
        mock.patch("computer_use_demo.app.sampling_loop"),
    ):
        resp = client.post("/api/chat", json={"session_id": "s1", "message": "Hello"})
        events = _parse_sse(resp.text)
        assert events[-1]["type"] == "error"
        assert "session_manager down" in events[-1]["message"]


def test_chat_heals_orphaned_tool_use_from_history():
    loaded = [
        {"role": "user", "content": [{"type": "text", "text": "prior"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "t1", "name": "computer", "input": {}}
            ],
        },
    ]

    async def fake_loop(**kwargs):
        last = kwargs["messages"][-1]
        blocks = last["content"]
        assert any(
            b.get("type") == "text" and "stopped or interrupted" in b.get("text", "")
            for b in blocks
        )
        assert any(
            b.get("type") == "tool_result"
            and b.get("tool_use_id") == "t1"
            and b.get("is_error")
            for b in blocks
        )
        assert blocks[-1] == {"type": "text", "text": "continue"}
        return kwargs["messages"]

    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(return_value=loaded),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ),
        mock.patch("computer_use_demo.app.sampling_loop", new=fake_loop),
    ):
        resp = client.post(
            "/api/chat", json={"session_id": "s1", "message": "continue"}
        )
        assert _parse_sse(resp.text)[-1]["type"] == "done"


def test_chat_adds_no_interrupt_blocks_for_complete_history():
    loaded = [
        {"role": "user", "content": [{"type": "text", "text": "prior"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]

    async def fake_loop(**kwargs):
        last = kwargs["messages"][-1]
        assert last["content"] == [{"type": "text", "text": "next"}]
        return kwargs["messages"]

    with (
        mock.patch(
            "computer_use_demo.app.load_history",
            new=mock.AsyncMock(return_value=loaded),
        ),
        mock.patch(
            "computer_use_demo.app.save_history",
            new=mock.AsyncMock(),
        ),
        mock.patch("computer_use_demo.app.sampling_loop", new=fake_loop),
    ):
        resp = client.post("/api/chat", json={"session_id": "s1", "message": "next"})
        assert _parse_sse(resp.text)[-1]["type"] == "done"


def test_chat_validates_request():
    resp = client.post("/api/chat", json={"session_id": "", "message": "Hello"})
    assert resp.status_code == 422

    resp = client.post("/api/chat", json={"session_id": "s1", "message": ""})
    assert resp.status_code == 422
