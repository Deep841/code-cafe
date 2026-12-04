"""Persistent developer notes attached to file and chunk names."""

import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

import database


class NotesError(RuntimeError):
    """Raised when note storage or retrieval fails."""


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(database.DB_PATH)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                chunk_name TEXT NOT NULL,
                note_text TEXT NOT NULL,
                chunk_hash_at_save TEXT NOT NULL,
                created_time TEXT NOT NULL,
                UNIQUE(file_path, chunk_name)
            )
            """
        )
        yield connection
        connection.commit()
    except sqlite3.Error as error:
        if connection is not None:
            connection.rollback()
        raise NotesError(f"Note database operation failed: {error}") from error
    except Exception:
        if connection is not None:
            connection.rollback()
        raise
    finally:
        if connection is not None:
            connection.close()


def _chunk_hash(source_code: str) -> str:
    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()


def save_note(file_path: str, chunk_name: str, note_text: str) -> dict[str, object]:
    """Save or replace a note, keyed by file_path and chunk_name."""
    with _connection() as connection:
        chunk = connection.execute(
            """
            SELECT source_code FROM chunks
            WHERE file_path = ? AND name = ?
            ORDER BY start_line, id
            LIMIT 1
            """,
            (file_path, chunk_name),
        ).fetchone()
        if chunk is None:
            raise ValueError(f"Cannot save note: chunk '{chunk_name}' was not found in '{file_path}'.")

        chunk_hash = _chunk_hash(str(chunk[0]))
        created_time = datetime.now(timezone.utc).isoformat()
        connection.execute(
            """
            INSERT INTO notes (file_path, chunk_name, note_text, chunk_hash_at_save, created_time)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(file_path, chunk_name) DO UPDATE SET
                note_text = excluded.note_text,
                chunk_hash_at_save = excluded.chunk_hash_at_save,
                created_time = excluded.created_time
            """,
            (file_path, chunk_name, note_text, chunk_hash, created_time),
        )

    return {
        "file_path": file_path,
        "chunk_name": chunk_name,
        "note_text": note_text,
        "chunk_hash_at_save": chunk_hash,
        "created_time": created_time,
        "stale": False,
    }


def get_notes(
    file_path: str | None = None,
    chunk_name: str | None = None,
    query: str | None = None,
) -> list[dict[str, object]]:
    """Return notes matching filters and flag notes whose source has changed."""
    conditions: list[str] = []
    parameters: list[str] = []
    if file_path is not None:
        conditions.append("file_path = ?")
        parameters.append(file_path)
    if chunk_name is not None:
        conditions.append("chunk_name = ?")
        parameters.append(chunk_name)
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with _connection() as connection:
        rows = connection.execute(
            f"""
            SELECT id, file_path, chunk_name, note_text, chunk_hash_at_save, created_time
            FROM notes {where_clause}
            ORDER BY created_time, id
            """,
            parameters,
        ).fetchall()

        notes: list[dict[str, object]] = []
        for row in rows:
            if query is not None and query.casefold() not in str(row[3]).casefold():
                continue

            current_chunk = connection.execute(
                """
                SELECT source_code FROM chunks
                WHERE file_path = ? AND name = ?
                ORDER BY start_line, id
                LIMIT 1
                """,
                (row[1], row[2]),
            ).fetchone()
            stale = current_chunk is None or _chunk_hash(str(current_chunk[0])) != row[4]
            notes.append(
                {
                    "id": row[0],
                    "file_path": row[1],
                    "chunk_name": row[2],
                    "note_text": row[3],
                    "chunk_hash_at_save": row[4],
                    "created_time": row[5],
                    "stale": stale,
                }
            )

    return notes