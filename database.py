"""SQLite storage for indexed source files and code chunks."""

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


DB_PATH = Path(__file__).resolve().with_name("code_context.db")


class DatabaseError(RuntimeError):
    """Raised when a code-context database operation fails."""


@contextmanager
def _connection(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    database_path = Path(db_path) if db_path is not None else DB_PATH
    connection: sqlite3.Connection | None = None

    try:
        connection = sqlite3.connect(database_path)
        yield connection
        connection.commit()
    except sqlite3.Error as error:
        if connection is not None:
            connection.rollback()
        raise DatabaseError(f"Code context database operation failed: {error}") from error
    except Exception:
        if connection is not None:
            connection.rollback()
        raise
    finally:
        if connection is not None:
            connection.close()


def _upsert_file(connection: sqlite3.Connection, file_path: str, file_hash: str) -> None:
    indexed_time = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO files (file_path, file_hash, last_indexed_time)
        VALUES (?, ?, ?)
        ON CONFLICT(file_path) DO UPDATE SET
            file_hash = excluded.file_hash,
            last_indexed_time = excluded.last_indexed_time
        """,
        (file_path, file_hash, indexed_time),
    )


def _chunk_identity(name: object, chunk_type: object, start_line: object, end_line: object) -> tuple[str, str, int, int]:
    return (str(name), str(chunk_type), int(start_line), int(end_line))


def _insert_relations(
    connection: sqlite3.Connection,
    chunk_ids: Mapping[tuple[str, str, int, int], int],
    relations: Sequence[Mapping[str, object]],
) -> None:
    for relation in relations:
        identity = _chunk_identity(
            relation["chunk_name"],
            relation["chunk_type"],
            relation["chunk_start_line"],
            relation["chunk_end_line"],
        )
        from_chunk_id = chunk_ids.get(identity)
        if from_chunk_id is None:
            continue

        connection.execute(
            """
            INSERT INTO edges (
                from_chunk_id, to_name, to_chunk_id, edge_type, start_line, end_line
            ) VALUES (?, ?, NULL, ?, ?, ?)
            """,
            (
                from_chunk_id,
                relation["to_name"],
                relation["edge_type"],
                relation["start_line"],
                relation["end_line"],
            ),
        )


def _resolve_edges(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        UPDATE edges
        SET to_chunk_id = (
            SELECT chunks.id
            FROM chunks
            WHERE chunks.name = edges.to_name
            ORDER BY chunks.file_path, chunks.start_line, chunks.id
            LIMIT 1
        )
        """
    )


def create_tables(db_path: str | Path | None = None) -> None:
    """Create the file, chunk, and FTS5 tables and synchronization triggers."""
    with _connection(db_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS files (
                file_path TEXT PRIMARY KEY,
                file_hash TEXT NOT NULL,
                last_indexed_time TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                name TEXT NOT NULL,
                type TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                source_code TEXT NOT NULL,
                embedding BLOB NOT NULL
            );

            CREATE TABLE IF NOT EXISTS edges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_chunk_id INTEGER NOT NULL,
                to_name TEXT NOT NULL,
                to_chunk_id INTEGER,
                edge_type TEXT NOT NULL CHECK (edge_type IN ('calls', 'imports')),
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS edges_from_chunk_idx ON edges(from_chunk_id);
            CREATE INDEX IF NOT EXISTS edges_to_chunk_idx ON edges(to_chunk_id);

            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                name,
                source_code,
                chunk_id UNINDEXED
            );

            CREATE TRIGGER IF NOT EXISTS chunks_fts_insert
            AFTER INSERT ON chunks BEGIN
                INSERT INTO chunks_fts (rowid, name, source_code, chunk_id)
                VALUES (new.id, new.name, new.source_code, new.id);
            END;

            CREATE TRIGGER IF NOT EXISTS chunks_fts_delete
            AFTER DELETE ON chunks BEGIN
                DELETE FROM chunks_fts WHERE rowid = old.id;
            END;

            CREATE TRIGGER IF NOT EXISTS chunks_fts_update
            AFTER UPDATE ON chunks BEGIN
                DELETE FROM chunks_fts WHERE rowid = old.id;
                INSERT INTO chunks_fts (rowid, name, source_code, chunk_id)
                VALUES (new.id, new.name, new.source_code, new.id);
            END;
            """
        )


def save_chunk(
    chunk: Mapping[str, object],
    embedding: bytes | bytearray | memoryview,
    db_path: str | Path | None = None,
) -> int:
    """Save one chunk and return its database ID."""
    with _connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO chunks (
                file_path, name, type, start_line, end_line, source_code, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chunk["file_path"],
                chunk["name"],
                chunk["type"],
                chunk["start_line"],
                chunk["end_line"],
                chunk["source_code"],
                sqlite3.Binary(bytes(embedding)),
            ),
        )
        return int(cursor.lastrowid)


def delete_chunks_for_file(file_path: str, db_path: str | Path | None = None) -> int:
    """Delete all chunks belonging to file_path and return the number removed."""
    with _connection(db_path) as connection:
        cursor = connection.execute("DELETE FROM chunks WHERE file_path = ?", (file_path,))
        return cursor.rowcount


def get_all_chunks(db_path: str | Path | None = None) -> list[dict[str, object]]:
    """Return every chunk, including its embedding blob."""
    with _connection(db_path) as connection:
        cursor = connection.execute(
            """
            SELECT id, file_path, name, type, start_line, end_line, source_code, embedding
            FROM chunks ORDER BY id
            """
        )
        column_names = [description[0] for description in cursor.description or []]
        return [dict(zip(column_names, row)) for row in cursor.fetchall()]


def get_chunk_by_id(chunk_id: int, db_path: str | Path | None = None) -> dict[str, object] | None:
    """Return one chunk by ID, or None when it does not exist."""
    with _connection(db_path) as connection:
        cursor = connection.execute(
            """
            SELECT id, file_path, name, type, start_line, end_line, source_code, embedding
            FROM chunks WHERE id = ?
            """,
            (chunk_id,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        column_names = [description[0] for description in cursor.description or []]
        return dict(zip(column_names, row))


def get_file_hash(file_path: str, db_path: str | Path | None = None) -> str | None:
    """Return the stored hash for a path, or None when it has not been indexed."""
    with _connection(db_path) as connection:
        row = connection.execute(
            "SELECT file_hash FROM files WHERE file_path = ?", (file_path,)
        ).fetchone()
        return str(row[0]) if row else None


def get_file_edge_count(file_path: str, db_path: str | Path | None = None) -> int:
    """Return the number of stored relations originating from a file's chunks."""
    with _connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) FROM edges
            WHERE from_chunk_id IN (SELECT id FROM chunks WHERE file_path = ?)
            """,
            (file_path,),
        ).fetchone()
        return int(row[0]) if row else 0


def replace_file_index(
    file_path: str,
    file_hash: str,
    chunks_with_embeddings: Sequence[tuple[Mapping[str, object], bytes]],
    relations: Sequence[Mapping[str, object]] = (),
    db_path: str | Path | None = None,
) -> int:
    """Atomically replace a file's chunks and relations and update its hash."""
    with _connection(db_path) as connection:
        connection.execute(
            "DELETE FROM edges WHERE from_chunk_id IN "
            "(SELECT id FROM chunks WHERE file_path = ?)",
            (file_path,),
        )
        connection.execute(
            "UPDATE edges SET to_chunk_id = NULL WHERE to_chunk_id IN "
            "(SELECT id FROM chunks WHERE file_path = ?)",
            (file_path,),
        )
        connection.execute("DELETE FROM chunks WHERE file_path = ?", (file_path,))
        chunk_ids: dict[tuple[str, str, int, int], int] = {}

        for chunk, embedding in chunks_with_embeddings:
            cursor = connection.execute(
                """
                INSERT INTO chunks (
                    file_path, name, type, start_line, end_line, source_code, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chunk["file_path"],
                    chunk["name"],
                    chunk["type"],
                    chunk["start_line"],
                    chunk["end_line"],
                    chunk["source_code"],
                    sqlite3.Binary(embedding),
                ),
            )

            identity = _chunk_identity(
                chunk["name"],
                chunk["type"],
                chunk["start_line"],
                chunk["end_line"],
            )
            chunk_ids[identity] = int(cursor.lastrowid)

        _insert_relations(connection, chunk_ids, relations)

        _upsert_file(connection, file_path, file_hash)
        _resolve_edges(connection)
        return len(chunks_with_embeddings)


def replace_file_relations(
    file_path: str,
    relations: Sequence[Mapping[str, object]],
    db_path: str | Path | None = None,
) -> None:
    """Refresh one file's edges without replacing its chunks or embeddings."""
    with _connection(db_path) as connection:
        chunk_rows = connection.execute(
            """
            SELECT id, name, type, start_line, end_line
            FROM chunks WHERE file_path = ?
            """,
            (file_path,),
        ).fetchall()
        chunk_ids = {
            _chunk_identity(row[1], row[2], row[3], row[4]): int(row[0])
            for row in chunk_rows
        }
        connection.execute(
            "DELETE FROM edges WHERE from_chunk_id IN "
            "(SELECT id FROM chunks WHERE file_path = ?)",
            (file_path,),
        )
        _insert_relations(connection, chunk_ids, relations)
        _resolve_edges(connection)