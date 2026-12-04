"""Index Python source files into the local code-context database."""

import hashlib
import sys
from pathlib import Path

from chunker import ChunkingError, chunk_file
from database import (
    DatabaseError,
    create_tables,
    get_file_hash,
    get_file_edge_count,
    replace_file_relations,
    replace_file_index,
)
from embedder import embed_text
from relations import extract_file_relations
from scanner import scan_repo


def index_repo(repo_path: str | Path) -> dict[str, int]:
    """Scan, embed, and save Python chunks, skipping files whose hashes are unchanged."""
    root_path = Path(repo_path).resolve()
    scan_errors = 0

    def report_scan_error(message: str) -> None:
        nonlocal scan_errors
        scan_errors += 1
        print(message, file=sys.stderr)

    python_files = scan_repo(root_path, error_callback=report_scan_error)
    stats = {
        "files_found": len(python_files),
        "files_indexed": 0,
        "files_skipped": 0,
        "files_relations_only": 0,
        "chunks_saved": 0,
        "errors": scan_errors,
    }

    try:
        create_tables()
    except DatabaseError as error:
        print(f"Error preparing database: {error}", file=sys.stderr)
        stats["errors"] += 1
        _print_summary(stats)
        return stats

    for source_path in python_files:
        relative_path = source_path.relative_to(root_path).as_posix()

        try:
            file_contents = source_path.read_bytes()
            file_hash = hashlib.sha256(file_contents).hexdigest()

            if get_file_hash(relative_path) == file_hash:
                previous_edge_count = get_file_edge_count(relative_path)
                relations = extract_file_relations(source_path)
                replace_file_relations(relative_path, relations)
                if relations and previous_edge_count == 0:
                    stats["files_relations_only"] += 1
                    print(f"{relative_path}: relations refreshed", file=sys.stderr)
                else:
                    stats["files_skipped"] += 1
                    print(f"{relative_path}: unchanged, skipped", file=sys.stderr)
                continue

            chunks = chunk_file(source_path, root_path=root_path, strict=True)
            chunks_with_embeddings: list[tuple[dict[str, object], bytes]] = []

            for chunk in chunks:
                text_to_embed = f"{chunk['type']} {chunk['name']}\n{chunk['source_code']}"
                embedding = embed_text(text_to_embed)
                chunks_with_embeddings.append((chunk, embedding.tobytes()))

            relations = extract_file_relations(source_path)
            saved_count = replace_file_index(
                relative_path,
                file_hash,
                chunks_with_embeddings,
                relations=relations,
            )
            stats["files_indexed"] += 1
            stats["chunks_saved"] += saved_count
            print(f"{relative_path}: indexed {saved_count} chunks", file=sys.stderr)
        except (
            ChunkingError,
            DatabaseError,
            OSError,
            UnicodeError,
            RuntimeError,
            ValueError,
        ) as error:
            stats["errors"] += 1
            print(f"Error indexing {relative_path}: {error}", file=sys.stderr)

    _print_summary(stats)
    return stats


def _print_summary(stats: dict[str, int]) -> None:
    print(f"Files found: {stats['files_found']}", file=sys.stderr)
    print(f"Files indexed: {stats['files_indexed']}", file=sys.stderr)
    print(f"Files skipped: {stats['files_skipped']}", file=sys.stderr)
    print(f"Files relations-only: {stats['files_relations_only']}", file=sys.stderr)
    print(f"Chunks saved: {stats['chunks_saved']}", file=sys.stderr)
    print(f"Errors: {stats['errors']}", file=sys.stderr)