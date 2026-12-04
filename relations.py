"""Extract and inspect call and import relationships between code chunks."""

import ast
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import TypedDict

import database
from database import DatabaseError


ChunkIdentity = tuple[str, str, int, int]


class RelationRecord(TypedDict):
    chunk_name: str
    chunk_type: str
    chunk_start_line: int
    chunk_end_line: int
    to_name: str
    edge_type: str
    start_line: int
    end_line: int


def _chunk_identity(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, chunk_type: str) -> ChunkIdentity:
    decorator_lines = [decorator.lineno for decorator in node.decorator_list]
    start_line = min([node.lineno, *decorator_lines])
    return (node.name, chunk_type, start_line, node.end_lineno or node.lineno)


def _call_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


class RelationVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.chunk_stack: list[ChunkIdentity] = []
        self.calls: dict[ChunkIdentity, list[tuple[str, int, int]]] = defaultdict(list)
        self.identities: set[ChunkIdentity] = set()
        self.imports: list[tuple[str, int, int]] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_chunk(node, "class")

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        chunk_type = "method" if self.chunk_stack and self.chunk_stack[-1][1] == "class" else "function"
        self._visit_chunk(node, chunk_type)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        chunk_type = "method" if self.chunk_stack and self.chunk_stack[-1][1] == "class" else "function"
        self._visit_chunk(node, chunk_type)

    def _visit_chunk(
        self,
        node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
        chunk_type: str,
    ) -> None:
        identity = _chunk_identity(node, chunk_type)
        self.identities.add(identity)
        self.chunk_stack.append(identity)
        self.generic_visit(node)
        self.chunk_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node.func)
        if name is not None and self.chunk_stack:
            self.calls[self.chunk_stack[-1]].append(
                (name, node.lineno, node.end_lineno or node.lineno)
            )
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for imported_name in node.names:
            self.imports.append(
                (imported_name.name, node.lineno, node.end_lineno or node.lineno)
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for imported_name in node.names:
            self.imports.append(
                (imported_name.name, node.lineno, node.end_lineno or node.lineno)
            )


def extract_file_relations(file_path: str | Path) -> list[RelationRecord]:
    """Extract calls and file imports, keyed to the chunk containing each call."""
    source_path = Path(file_path)
    try:
        syntax_tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    except (OSError, UnicodeError, SyntaxError) as error:
        raise ValueError(f"Could not extract relations from {source_path}: {error}") from error

    visitor = RelationVisitor()
    visitor.visit(syntax_tree)
    relations: list[RelationRecord] = []

    for identity in visitor.identities:
        chunk_name, chunk_type, chunk_start_line, chunk_end_line = identity
        for to_name, start_line, end_line in visitor.calls.get(identity, []):
            relations.append(
                {
                    "chunk_name": chunk_name,
                    "chunk_type": chunk_type,
                    "chunk_start_line": chunk_start_line,
                    "chunk_end_line": chunk_end_line,
                    "to_name": to_name,
                    "edge_type": "calls",
                    "start_line": start_line,
                    "end_line": end_line,
                }
            )
        for to_name, start_line, end_line in visitor.imports:
            relations.append(
                {
                    "chunk_name": chunk_name,
                    "chunk_type": chunk_type,
                    "chunk_start_line": chunk_start_line,
                    "chunk_end_line": chunk_end_line,
                    "to_name": to_name,
                    "edge_type": "imports",
                    "start_line": start_line,
                    "end_line": end_line,
                }
            )

    return relations


def get_related(chunk_id: int) -> dict[str, object]:
    """Return outgoing calls, incoming callers, and file imports for a chunk."""
    try:
        with closing(sqlite3.connect(database.DB_PATH)) as connection:
            connection.row_factory = sqlite3.Row
            chunk = connection.execute(
                """
                SELECT id, file_path, name, type, start_line, end_line
                FROM chunks WHERE id = ?
                """,
                (chunk_id,),
            ).fetchone()
            if chunk is None:
                raise ValueError(f"No code chunk found with id {chunk_id}.")

            outgoing_rows = connection.execute(
                """
                SELECT edges.to_name, edges.to_chunk_id,
                    edges.start_line AS relation_start_line,
                    edges.end_line AS relation_end_line,
                    source.file_path AS source_file_path,
                    target.name AS target_name,
                    target.file_path AS target_file_path,
                    target.start_line AS target_start_line,
                    target.end_line AS target_end_line
                FROM edges
                JOIN chunks AS source ON source.id = edges.from_chunk_id
                LEFT JOIN chunks AS target ON target.id = edges.to_chunk_id
                WHERE edges.from_chunk_id = ? AND edges.edge_type = 'calls'
                ORDER BY edges.start_line, edges.id
                """,
                (chunk_id,),
            ).fetchall()
            incoming_rows = connection.execute(
                """
                SELECT edges.start_line AS relation_start_line,
                    edges.end_line AS relation_end_line,
                    source.id AS source_chunk_id,
                    source.name AS source_name,
                    source.type AS source_type,
                    source.file_path AS source_file_path,
                    source.start_line AS source_start_line,
                    source.end_line AS source_end_line
                FROM edges
                JOIN chunks AS source ON source.id = edges.from_chunk_id
                WHERE edges.to_chunk_id = ? AND edges.edge_type = 'calls'
                ORDER BY source.file_path, source.start_line, edges.start_line
                """,
                (chunk_id,),
            ).fetchall()
            import_rows = connection.execute(
                """
                SELECT edges.to_name, edges.to_chunk_id, edges.start_line, edges.end_line
                FROM edges
                WHERE edges.from_chunk_id = ? AND edges.edge_type = 'imports'
                ORDER BY edges.start_line, edges.to_name
                """,
                (chunk_id,),
            ).fetchall()
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not retrieve code relationships: {error}") from error

    calls = [
        {
            "name": row["target_name"] or row["to_name"],
            "chunk_id": row["to_chunk_id"],
            "resolved": row["to_chunk_id"] is not None,
            "file_path": row["target_file_path"] or row["source_file_path"],
            "start_line": row["target_start_line"] or row["relation_start_line"],
            "end_line": row["target_end_line"] or row["relation_end_line"],
            "relation_start_line": row["relation_start_line"],
            "relation_end_line": row["relation_end_line"],
        }
        for row in outgoing_rows
    ]
    called_by = [
        {
            "name": row["source_name"],
            "type": row["source_type"],
            "chunk_id": row["source_chunk_id"],
            "file_path": row["source_file_path"],
            "start_line": row["source_start_line"],
            "end_line": row["source_end_line"],
            "relation_start_line": row["relation_start_line"],
            "relation_end_line": row["relation_end_line"],
        }
        for row in incoming_rows
    ]
    imports = [
        {
            "name": row["to_name"],
            "chunk_id": row["to_chunk_id"],
            "resolved": row["to_chunk_id"] is not None,
            "file_path": chunk["file_path"],
            "start_line": row["start_line"],
            "end_line": row["end_line"],
        }
        for row in import_rows
    ]

    return {
        "chunk_id": chunk["id"],
        "file_path": chunk["file_path"],
        "name": chunk["name"],
        "type": chunk["type"],
        "start_line": chunk["start_line"],
        "end_line": chunk["end_line"],
        "calls": calls,
        "called_by": called_by,
        "imports": imports,
    }