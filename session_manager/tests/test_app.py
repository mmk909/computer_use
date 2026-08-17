from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from sqlalchemy.sql.dml import Delete

from app import app
from db import get_session
from models import ChatMessage, ChatSession


class _FakeMessage:
    def __init__(self, role, content, created_at):
        self.role = role
        self.content = content
        self.created_at = created_at


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self._rows

    def all(self):
        return self._rows


class _FakeSessionRow:
    def __init__(self, session_id, message_count, updated_at, last_content):
        self.session_id = session_id
        self.message_count = message_count
        self.updated_at = updated_at
        self.last_content = last_content


class FakeSession:
    """In-memory stand-in for the async SQLAlchemy session."""

    def __init__(self):
        self._messages: list[dict] = []
        self._sessions: set[str] = set()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def begin(self):
        return self

    async def flush(self):
        pass

    async def get(self, model, session_id):
        if model is ChatSession:
            if session_id in self._sessions:
                return ChatSession(session_id=session_id)
        return None

    def add(self, obj):
        if isinstance(obj, ChatSession):
            self._sessions.add(obj.session_id)
        elif isinstance(obj, ChatMessage):
            self._messages.append(
                {
                    "session_id": obj.session_id,
                    "role": obj.role,
                    "content": obj.content,
                    "created_at": datetime.now(timezone.utc),
                }
            )

    async def delete(self, obj):
        if isinstance(obj, ChatSession):
            self._sessions.discard(obj.session_id)
            self._messages = [
                m for m in self._messages if m["session_id"] != obj.session_id
            ]

    async def execute(self, stmt):
        if isinstance(stmt, Delete):
            self._messages = []
            return _FakeResult([])
        froms = list(getattr(stmt, "froms", []))
        if ChatSession.__table__ in froms:
            by_session: dict[str, list[dict]] = {sid: [] for sid in self._sessions}
            for message in self._messages:
                by_session.setdefault(message["session_id"], []).append(message)
            rows = [
                _FakeSessionRow(
                    session_id=sid,
                    message_count=len(msgs),
                    updated_at=(msgs[-1]["created_at"] if msgs else datetime.now(timezone.utc)),
                    last_content=(msgs[-1]["content"] if msgs else None),
                )
                for sid, msgs in by_session.items()
            ]
            return _FakeResult(rows)
        rows = [
            _FakeMessage(m["role"], m["content"], m["created_at"])
            for m in self._messages
        ]
        return _FakeResult(rows)



@pytest.fixture
def client():
    fake = FakeSession()
    app.dependency_overrides[get_session] = lambda: fake
    try:
        yield TestClient(app), fake
    finally:
        app.dependency_overrides.clear()


def test_health(client):
    test_client, _ = client
    assert test_client.get("/health").json() == {"status": "ok"}


def test_save_and_load_history(client):
    test_client, fake = client
    resp = test_client.put(
        "/api/sessions/s1/messages",
        json={
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "hi"}]},
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "hello"}],
                },
            ]
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"session_id": "s1", "saved": 2}

    resp = test_client.get("/api/sessions/s1/messages")
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] == "s1"
    assert len(data["messages"]) == 2
    assert data["messages"][0]["role"] == "user"
    assert data["messages"][0]["content"] == [{"type": "text", "text": "hi"}]
    assert "created_at" in data["messages"][0]


def test_save_replaces_history(client):
    test_client, _ = client
    put = {
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
    }
    assert test_client.put("/api/sessions/s1/messages", json=put).status_code == 200
    assert (
        test_client.put(
            "/api/sessions/s1/messages",
            json={
                "messages": [
                    {"role": "assistant", "content": [{"type": "text", "text": "yo"}]}
                ]
            },
        ).status_code
        == 200
    )

    data = test_client.get("/api/sessions/s1/messages").json()
    assert len(data["messages"]) == 1
    assert data["messages"][0]["role"] == "assistant"


def test_create_empty_session(client):
    test_client, _ = client
    resp = test_client.post("/api/sessions/new-chat-123")
    assert resp.status_code == 200
    assert resp.json() == {"session_id": "new-chat-123", "created": True}

    data = test_client.get("/api/sessions").json()
    ids = {s["session_id"] for s in data["sessions"]}
    assert "new-chat-123" in ids


def test_load_unknown_session_returns_empty(client):
    test_client, _ = client
    data = test_client.get("/api/sessions/nope/messages").json()
    assert data["session_id"] == "nope"
    assert data["messages"] == []


def test_save_persists_images_as_content(client):
    test_client, _ = client
    image_message = {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "1",
                "content": [
                    {"type": "image", "source": {"type": "base64", "data": "AAAA"}}
                ],
            }
        ],
    }
    resp = test_client.put(
        "/api/sessions/s1/messages", json={"messages": [image_message]}
    )
    assert resp.status_code == 200
    data = test_client.get("/api/sessions/s1/messages").json()
    assert data["messages"][0]["content"] == image_message["content"]


def test_append_messages_accumulates_on_same_session(client):
    test_client, _ = client
    user = {"messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]}
    assistant = {
        "messages": [
            {"role": "assistant", "content": [{"type": "text", "text": "hello"}]}
        ]
    }
    assert (
        test_client.post("/api/sessions/s1/messages", json=user).status_code == 200
    )
    assert (
        test_client.post("/api/sessions/s1/messages", json=assistant).status_code
        == 200
    )

    data = test_client.get("/api/sessions/s1/messages").json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert data["messages"][0]["content"] == [{"type": "text", "text": "hi"}]
    assert data["messages"][1]["content"] == [{"type": "text", "text": "hello"}]


def test_list_sessions(client):
    test_client, _ = client
    test_client.put(
        "/api/sessions/s1/messages",
        json={"messages": [{"role": "user", "content": [{"type": "text", "text": "first"}]}]},
    )
    test_client.put(
        "/api/sessions/s2/messages",
        json={
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "hi"}]},
                {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
            ]
        },
    )

    data = test_client.get("/api/sessions").json()
    ids = {s["session_id"] for s in data["sessions"]}
    assert ids == {"s1", "s2"}

    s2 = next(s for s in data["sessions"] if s["session_id"] == "s2")
    assert s2["message_count"] == 2
    assert s2["last_preview"] == "hello"


def test_delete_session(client):
    test_client, _ = client
    put = {"messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]}
    test_client.put("/api/sessions/s1/messages", json=put)
    assert test_client.delete("/api/sessions/s1").status_code == 200

    data = test_client.get("/api/sessions/s1/messages").json()
    assert data["messages"] == []


def test_delete_unknown_session_returns_404(client):
    test_client, _ = client
    assert test_client.delete("/api/sessions/nope").status_code == 404