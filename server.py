"""MCP stdio server for indexing and exploring a local code repository."""

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

import database
from indexer import index_repo as run_indexing
from notes import get_notes as read_notes
from notes import save_note as write_note
from relations import get_related as read_related
from scanner import scan_repo
from search import get_full_code, hybrid_search


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
mcp = FastMCP("code-context")


def _configured_paths() -> tuple[Path, Path]:
    config: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open(encoding="utf-8") as config_file:
                loaded_config = json.load(config_file)
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Could not read {CONFIG_PATH}: {error}") from error
        if not isinstance(loaded_config, dict):
            raise ValueError(f"{CONFIG_PATH} must contain a JSON object.")
        config = loaded_config

    repo_value = os.environ.get("REPO_PATH") or config.get("REPO_PATH") or "sample_repo"
    db_value = os.environ.get("DB_PATH") or config.get("DB_PATH") or "code_context.db"
    repo_path = _resolve_path(str(repo_value))
    db_path = _resolve_path(str(db_value))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.DB_PATH = db_path
    return repo_path, db_path


def _resolve_path(path_value: str) -> Path:
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path.resolve()


def _error(tool_name: str, error: Exception) -> dict[str, str]:
    return {"error": f"{tool_name} failed: {error}"}


@mcp.tool()
def index_repo() -> dict[str, Any]:
    """Index or update the configured repository; use this before searching code."""
    try:
        repo_path, _ = _configured_paths()
        stats = run_indexing(repo_path)
        return {
            "found": stats["files_found"],
            "re_indexed": stats["files_indexed"],
            "skipped": stats["files_skipped"],
            "relations_only": stats["files_relations_only"],
            "errors": stats["errors"],
        }
    except Exception as error:
        return _error("index_repo", error)


@mcp.tool()
def index_status() -> dict[str, Any]:
    """Report indexed counts, last index time, and source files changed since indexing."""
    try:
        repo_path, db_path = _configured_paths()
        stored_hashes: dict[str, str] = {}
        counts = {"files_indexed": 0, "chunk_count": 0, "edge_count": 0, "note_count": 0}
        last_index_time: str | None = None

        if db_path.exists():
            with closing(sqlite3.connect(db_path)) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

                if "files" in tables:
                    counts["files_indexed"] = connection.execute(
                        "SELECT COUNT(*) FROM files"
                    ).fetchone()[0]
                    stored_hashes = dict(
                        connection.execute("SELECT file_path, file_hash FROM files").fetchall()
                    )
                    last_index_time = connection.execute(
                        "SELECT MAX(last_indexed_time) FROM files"
                    ).fetchone()[0]
                if "chunks" in tables:
                    counts["chunk_count"] = connection.execute(
                        "SELECT COUNT(*) FROM chunks"
                    ).fetchone()[0]
                if "edges" in tables:
                    counts["edge_count"] = connection.execute(
                        "SELECT COUNT(*) FROM edges"
                    ).fetchone()[0]
                if "notes" in tables:
                    counts["note_count"] = connection.execute(
                        "SELECT COUNT(*) FROM notes"
                    ).fetchone()[0]

        scan_errors: list[str] = []
        current_files = scan_repo(repo_path, error_callback=scan_errors.append)
        seen_paths: set[str] = set()
        changed_files: list[dict[str, str]] = []
        for source_path in current_files:
            relative_path = source_path.relative_to(repo_path).as_posix()
            seen_paths.add(relative_path)
            try:
                current_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            except OSError as error:
                changed_files.append(
                    {"file_path": relative_path, "status": "unreadable", "error": str(error)}
                )
                continue

            stored_hash = stored_hashes.get(relative_path)
            if stored_hash is None:
                changed_files.append({"file_path": relative_path, "status": "new"})
            elif stored_hash != current_hash:
                changed_files.append({"file_path": relative_path, "status": "modified"})

        for missing_path in sorted(stored_hashes.keys() - seen_paths):
            changed_files.append({"file_path": missing_path, "status": "deleted"})

        return {
            **counts,
            "last_index_time": last_index_time,
            "changed_files": changed_files,
            "scan_errors": scan_errors,
        }
    except Exception as error:
        return _error("index_status", error)


@mcp.tool()
def search_code(query: str, limit: int = 5) -> dict[str, Any]:
    """Find relevant indexed code by meaning and keywords; run index_repo first if the index is empty."""
    try:
        _configured_paths()
        database.create_tables()
        if not database.get_all_chunks():
            return {"message": "No code is indexed yet. Run index_repo first.", "results": []}
        return {"results": hybrid_search(query, limit=limit)}
    except Exception as error:
        return _error("search_code", error)


@mcp.tool()
def get_code(chunk_id: int) -> dict[str, Any]:
    """Retrieve the full source code and file location for a search result chunk ID."""
    try:
        _configured_paths()
        database.create_tables()
        return get_full_code(chunk_id)
    except Exception as error:
        return _error("get_code", error)


@mcp.tool()
def get_related(chunk_id: int) -> dict[str, Any]:
    """Show a chunk's calls, callers, and file imports with their source locations."""
    try:
        _configured_paths()
        database.create_tables()
        return read_related(chunk_id)
    except Exception as error:
        return _error("get_related", error)


@mcp.tool()
def save_note(file_path: str, chunk_name: str, note_text: str) -> dict[str, Any]:
    """Save or replace a durable note for a file and chunk name, tracking whether its code later changes."""
    try:
        _configured_paths()
        database.create_tables()
        return write_note(file_path, chunk_name, note_text)
    except Exception as error:
        return _error("save_note", error)


@mcp.tool()
def get_notes(
    file_path: str | None = None,
    chunk_name: str | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """List saved notes with stale flags, optionally filtered by file, chunk name, or note text."""
    try:
        _configured_paths()
        database.create_tables()
        return {"notes": read_notes(file_path=file_path, chunk_name=chunk_name, query=query)}
    except Exception as error:
        return _error("get_notes", error)


@mcp.tool()
def get_project_overview() -> dict[str, Any]:
    """Summarize indexed files as class/function names and line ranges without returning source code."""
    try:
        _configured_paths()
        database.create_tables()
        chunks = database.get_all_chunks()
        files: dict[str, list[dict[str, Any]]] = {}
        for chunk in chunks:
            files.setdefault(str(chunk["file_path"]), []).append(
                {
                    "name": chunk["name"],
                    "type": chunk["type"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                }
            )

        return {
            "files": [
                {"file_path": file_path, "declarations": declarations}
                for file_path, declarations in sorted(files.items())
            ]
        }
    except Exception as error:
        return _error("get_project_overview", error)


if __name__ == "__main__":
    mcp.run(transport="stdio")