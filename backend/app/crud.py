from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Conversation, Message


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

async def list_conversations(db: AsyncSession) -> list[dict[str, Any]]:
    result = await db.execute(
        select(
            Conversation.id,
            Conversation.title,
            Conversation.created_at,
            Conversation.updated_at,
            func.count(Message.id).label("message_count"),
        )
        .outerjoin(Message, Message.conversation_id == Conversation.id)
        .group_by(Conversation.id)
        .order_by(desc(Conversation.updated_at))
    )
    rows = result.all()
    return [
        {
            "id": r.id,
            "title": r.title,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            "message_count": r.message_count,
        }
        for r in rows
    ]


async def create_conversation(db: AsyncSession, title: str | None = None) -> Conversation:
    conv = Conversation(id=str(uuid.uuid4()), title=title)
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


async def get_conversation(db: AsyncSession, conv_id: str) -> Conversation | None:
    result = await db.execute(
        select(Conversation)
        .where(Conversation.id == conv_id)
        .options(selectinload(Conversation.messages))
    )
    return result.scalar_one_or_none()


async def delete_conversation(db: AsyncSession, conv_id: str) -> bool:
    conv = await db.get(Conversation, conv_id)
    if not conv:
        return False
    await db.delete(conv)
    await db.commit()
    return True


async def update_conversation_title(db: AsyncSession, conv_id: str, title: str) -> None:
    conv = await db.get(Conversation, conv_id)
    if conv:
        conv.title = title
        await db.commit()


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

async def add_message(
    db: AsyncSession,
    conversation_id: str,
    role: str,
    content: str,
    screenshots: list[Any] | None = None,
    tokens: dict[str, Any] | None = None,
    trace: list[Any] | None = None,
    scheduled_task: dict[str, Any] | None = None,
    needs_input: list[Any] | None = None,
) -> Message:
    msg = Message(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        role=role,
        content=content,
        screenshots=screenshots or [],
        tokens=tokens,
        trace=trace or [],
        scheduled_task=scheduled_task,
        needs_input=needs_input,
    )
    db.add(msg)

    # Touch conversation updated_at
    conv = await db.get(Conversation, conversation_id)
    if conv:
        from sqlalchemy import update as sa_update
        from datetime import datetime, timezone
        conv.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(msg)
    return msg


def message_to_dict(msg: Message) -> dict[str, Any]:
    return {
        "id": msg.id,
        "conversation_id": msg.conversation_id,
        "role": msg.role,
        "content": msg.content,
        "screenshots": msg.screenshots or [],
        "tokens": msg.tokens,
        "trace": msg.trace or [],
        "scheduled_task": msg.scheduled_task,
        "needs_input": msg.needs_input,
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
    }


def conversation_to_dict(conv: Conversation) -> dict[str, Any]:
    return {
        "id": conv.id,
        "title": conv.title,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
        "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
        "messages": [message_to_dict(m) for m in conv.messages],
    }
