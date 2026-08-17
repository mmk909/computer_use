"""Persistence for chat history: load and save messages per chat session."""

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models import ChatMessage, ChatSession


def _preview_text(content) -> str:
    """Extract a short text preview from a message's content blocks."""
    if not isinstance(content, list):
        return ""
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            return str(block.get("text", ""))[:80]
        if block.get("type") == "tool_result":
            return "tool result"
    return ""


async def list_sessions(session: AsyncSession) -> list[dict]:
    """List all chat sessions with message count and last message preview.

    Ordered by most recently updated first.
    """
    last_content = (
        select(ChatMessage.content)
        .where(ChatMessage.session_id == ChatSession.session_id)
        .order_by(ChatMessage.id.desc())
        .limit(1)
        .correlate(ChatSession)
        .scalar_subquery()
    )
    result = await session.execute(
        select(
            ChatSession.session_id,
            ChatSession.updated_at,
            func.count(ChatMessage.id).label("message_count"),
            last_content.label("last_content"),
        )
        .outerjoin(ChatMessage, ChatMessage.session_id == ChatSession.session_id)
        .group_by(ChatSession.session_id)
        .order_by(ChatSession.updated_at.desc())
    )
    return [
        {
            "session_id": row.session_id,
            "message_count": row.message_count,
            "updated_at": row.updated_at.isoformat(),
            "last_preview": _preview_text(row.last_content),
        }
        for row in result.all()
    ]


async def get_messages(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Load all messages for a chat session, oldest first."""
    result = await session.execute(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.id)
    )
    return [
        {
            "role": message.role,
            "content": message.content,
            "created_at": message.created_at.isoformat(),
        }
        for message in result.scalars()
    ]


async def save_messages(
    session: AsyncSession, session_id: str, messages: list[dict[str, Any]]
) -> None:
    """Replace the chat history for a session with the given messages."""
    async with session.begin():
        chat_session = await session.get(ChatSession, session_id)
        if chat_session is None:
            session.add(ChatSession(session_id=session_id))
            # Flush the parent row now so message inserts below satisfy the FK.
            await session.flush()

        await session.execute(
            delete(ChatMessage).where(ChatMessage.session_id == session_id)
        )
        for message in messages:
            session.add(
                ChatMessage(
                    session_id=session_id,
                    role=message["role"],
                    content=message["content"],
                )
            )


async def append_messages(
    session: AsyncSession, session_id: str, messages: list[dict[str, Any]]
) -> None:
    """Append messages to a session's existing history without removing old ones."""
    async with session.begin():
        chat_session = await session.get(ChatSession, session_id)
        if chat_session is None:
            session.add(ChatSession(session_id=session_id))
            # Flush the parent row now so message inserts below satisfy the FK.
            await session.flush()

        for message in messages:
            session.add(
                ChatMessage(
                    session_id=session_id,
                    role=message["role"],
                    content=message["content"],
                )
            )


async def create_session(session: AsyncSession, session_id: str) -> bool:
    """Create an empty session if it does not already exist."""
    async with session.begin():
        chat_session = await session.get(ChatSession, session_id)
        if chat_session is not None:
            return False
        session.add(ChatSession(session_id=session_id))
        return True


async def delete_session(session: AsyncSession, session_id: str) -> bool:
    """Delete a chat session and all of its messages. Returns True if it existed."""
    async with session.begin():
        chat_session = await session.get(ChatSession, session_id)
        if chat_session is None:
            return False
        await session.delete(chat_session)
        return True