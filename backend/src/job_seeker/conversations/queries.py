"""Queries over conversations and their turns."""

from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.db import Connection, execute, fetch_all, fetch_one


async def latest_conversation(conn: Connection, channel: str) -> int | None:
    row = await fetch_one(
        conn,
        "SELECT id FROM conversations WHERE channel = :channel ORDER BY id DESC LIMIT 1",
        {"channel": channel},
    )
    return row and row["id"]


async def add_conversation(conn: Connection, channel: str) -> int:
    row = await fetch_one(
        conn,
        "INSERT INTO conversations (channel) VALUES (:channel) RETURNING id",
        {"channel": channel},
    )
    return row["id"]


async def read_turns(conn: Connection, conversation_id: int, limit: int) -> list[dict[str, Any]]:
    """The latest turns as the owner saw them, oldest first. One that did not end has no
    answer."""
    return await fetch_all(
        conn,
        """
        SELECT question, answer, failed, profile FROM (
            SELECT id, question, answer, failed, profile FROM conversation_turns
            WHERE conversation_id = :conversation_id ORDER BY id DESC LIMIT :limit
        ) latest ORDER BY id
        """,
        {"conversation_id": conversation_id, "limit": limit},
    )


async def recent_turns(
    conn: Connection, conversation_id: int, *, max_turns: int, max_chars: int
) -> list[dict[str, Any]]:
    """The latest turns that fit in `max_chars`, oldest first. The last one always does."""
    return await fetch_all(
        conn,
        """
        SELECT question, answer, memory, failed FROM (
            SELECT id, question, answer, memory, failed OR answer IS NULL AS failed,
                   row_number() OVER (ORDER BY id DESC) AS back,
                   sum(length(question) + coalesce(length(answer), 0)
                       + length(CAST(memory AS text))) OVER (ORDER BY id DESC) AS chars
            FROM conversation_turns WHERE conversation_id = :conversation_id
            ORDER BY id DESC LIMIT :max_turns
        ) latest WHERE chars <= :max_chars OR back = 1 ORDER BY id
        """,
        {"conversation_id": conversation_id, "max_turns": max_turns, "max_chars": max_chars},
    )


async def add_turn(
    conn: Connection, conversation_id: int, question: str, memory: dict[str, Any]
) -> int:
    """A turn to be answered. Returns its id, to finish it."""
    turn = await fetch_one(
        conn,
        """
        INSERT INTO conversation_turns (conversation_id, question, memory)
        VALUES (:conversation_id, :question, :memory) RETURNING id
        """,
        {"conversation_id": conversation_id, "question": question, "memory": Jsonb(memory)},
    )
    return turn["id"]


async def finish_turn(
    conn: Connection,
    turn_id: int,
    *,
    answer: str,
    memory: dict[str, Any] | None = None,
    failed: bool = False,
    profile: dict[str, Any] | None = None,
) -> None:
    """Without `memory`, it keeps the one it has."""
    await execute(
        conn,
        """
        UPDATE conversation_turns
        SET answer = :answer, memory = coalesce(CAST(:memory AS jsonb), memory),
            failed = :failed, profile = :profile
        WHERE id = :turn_id
        """,
        {
            "turn_id": turn_id,
            "answer": answer,
            "memory": memory and Jsonb(memory),
            "failed": failed,
            "profile": profile and Jsonb(profile),
        },
    )
