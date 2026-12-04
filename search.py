"""Keyword, semantic, and hybrid search over indexed code chunks."""

import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from typing import TypedDict

import numpy as np

import database
from database import DatabaseError, get_all_chunks, get_chunk_by_id
from embedder import embed_text


class SearchResult(TypedDict):
    chunk_id: int
    file_path: str
    name: str
    type: str
    start_line: int
    end_line: int
    score: float
    preview: str
    found_by: str


def _clean_fts_query(query: str) -> str:
    words = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    return " OR ".join(f'"{word}"' for word in words)


def _make_result(
    chunk_id: int,
    file_path: str,
    name: str,
    chunk_type: str,
    start_line: int,
    end_line: int,
    source_code: str,
    score: float,
    found_by: str,
) -> SearchResult:
    return {
        "chunk_id": chunk_id,
        "file_path": file_path,
        "name": name,
        "type": chunk_type,
        "start_line": start_line,
        "end_line": end_line,
        "score": score,
        "preview": "\n".join(source_code.splitlines()[:5]),
        "found_by": found_by,
    }


def _keyword_search_cleaned(fts_query: str, limit: int) -> list[SearchResult]:
    if not fts_query or limit <= 0:
        return []

    try:
        with closing(sqlite3.connect(database.DB_PATH)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT
                    chunks.id AS chunk_id,
                    chunks.file_path,
                    chunks.name,
                    chunks.type,
                    chunks.start_line,
                    chunks.end_line,
                    chunks.source_code,
                    bm25(chunks_fts) AS relevance
                FROM chunks_fts
                JOIN chunks ON chunks.id = chunks_fts.chunk_id
                WHERE chunks_fts MATCH ?
                ORDER BY relevance ASC
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
    except sqlite3.Error as error:
        raise DatabaseError(f"Keyword search failed: {error}") from error

    return [
        _make_result(
            chunk_id=row["chunk_id"],
            file_path=row["file_path"],
            name=row["name"],
            chunk_type=row["type"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            source_code=row["source_code"],
            score=-float(row["relevance"]),
            found_by="keyword",
        )
        for row in rows
    ]


def keyword_search(query: str, limit: int = 10) -> list[SearchResult]:
    """Search chunk names and source with punctuation-safe FTS5 terms."""
    return _keyword_search_cleaned(_clean_fts_query(query), limit)


def _semantic_search_with_vector(
    query_vector: np.ndarray,
    limit: int,
) -> list[SearchResult]:
    if limit <= 0:
        return []

    query_norm = float(np.linalg.norm(query_vector))
    if query_norm == 0:
        return []

    matches: list[SearchResult] = []
    for chunk in get_all_chunks():
        embedding_blob = chunk["embedding"]
        if not isinstance(embedding_blob, (bytes, bytearray, memoryview)):
            continue

        chunk_vector = np.frombuffer(embedding_blob, dtype=np.float32)
        if chunk_vector.size != query_vector.size:
            continue

        chunk_norm = float(np.linalg.norm(chunk_vector))
        if chunk_norm == 0:
            continue

        similarity = float(np.dot(query_vector, chunk_vector) / (query_norm * chunk_norm))
        matches.append(
            _make_result(
                chunk_id=int(chunk["id"]),
                file_path=str(chunk["file_path"]),
                name=str(chunk["name"]),
                chunk_type=str(chunk["type"]),
                start_line=int(chunk["start_line"]),
                end_line=int(chunk["end_line"]),
                source_code=str(chunk["source_code"]),
                score=similarity,
                found_by="semantic",
            )
        )

    matches.sort(key=lambda result: (-result["score"], result["chunk_id"]))
    return matches[:limit]


def _embed_query_or_warn(query: str) -> np.ndarray | None:
    try:
        return np.asarray(embed_text(query), dtype=np.float32)
    except Exception as error:
        print(
            f"Warning: semantic embedding failed; using keyword-only results: {error}",
            file=sys.stderr,
        )
        return None


def semantic_search(query: str, limit: int = 10) -> list[SearchResult]:
    """Rank all stored chunks by cosine similarity to the embedded query."""
    query_vector = _embed_query_or_warn(query)
    if query_vector is None:
        return keyword_search(query, limit)
    return _semantic_search_with_vector(query_vector, limit)


def hybrid_search(query: str, limit: int = 5) -> list[SearchResult]:
    """Combine keyword and semantic rankings using Reciprocal Rank Fusion."""
    if limit <= 0:
        return []

    fts_query = _clean_fts_query(query)
    keyword_results = _keyword_search_cleaned(fts_query, limit)
    query_vector = _embed_query_or_warn(query)
    if query_vector is None:
        return keyword_results

    semantic_results = _semantic_search_with_vector(query_vector, limit)
    combined_scores: dict[int, float] = defaultdict(float)
    combined_results: dict[int, SearchResult] = {}
    sources: dict[int, set[str]] = defaultdict(set)

    for source_name, results in (
        ("keyword", keyword_results),
        ("semantic", semantic_results),
    ):
        for rank, result in enumerate(results, start=1):
            chunk_id = result["chunk_id"]
            combined_scores[chunk_id] += 1.0 / (60 + rank)
            combined_results[chunk_id] = result
            sources[chunk_id].add(source_name)

    ranked_results: list[SearchResult] = []
    for chunk_id, result in combined_results.items():
        found_sources = sources[chunk_id]
        found_by = "both" if len(found_sources) == 2 else next(iter(found_sources))
        ranked_results.append(
            {
                **result,
                "score": combined_scores[chunk_id],
                "found_by": found_by,
            }
        )

    ranked_results.sort(key=lambda result: (-result["score"], result["chunk_id"]))
    return ranked_results[:limit]


def get_full_code(chunk_id: int) -> dict[str, int | str]:
    """Return the complete source and location for a chunk ID."""
    try:
        chunk = get_chunk_by_id(chunk_id)
    except DatabaseError:
        raise

    if chunk is None:
        raise ValueError(f"No code chunk found with id {chunk_id}.")

    return {
        "chunk_id": int(chunk["id"]),
        "file_path": str(chunk["file_path"]),
        "name": str(chunk["name"]),
        "type": str(chunk["type"]),
        "start_line": int(chunk["start_line"]),
        "end_line": int(chunk["end_line"]),
        "source_code": str(chunk["source_code"]),
    }