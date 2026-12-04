"""Split Python files into class and function declaration chunks."""

import ast
import sys
from pathlib import Path
from typing import TypedDict

from scanner import scan_repo


class CodeChunk(TypedDict):
    file_path: str
    name: str
    type: str
    start_line: int
    end_line: int
    source_code: str


class ChunkingError(RuntimeError):
    """Raised when a source file cannot be read or parsed in strict mode."""


class DeclarationVisitor(ast.NodeVisitor):
    def __init__(self, file_path: str, source_lines: list[str]) -> None:
        self.file_path = file_path
        self.source_lines = source_lines
        self.chunks: list[CodeChunk] = []
        self.scope_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.add_chunk(node, "class")
        self.scope_stack.append("class")
        self.generic_visit(node)
        self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        chunk_type = "method" if self.scope_stack and self.scope_stack[-1] == "class" else "function"
        self.add_chunk(node, chunk_type)
        self.scope_stack.append("function")
        self.generic_visit(node)
        self.scope_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        chunk_type = "method" if self.scope_stack and self.scope_stack[-1] == "class" else "function"
        self.add_chunk(node, chunk_type)
        self.scope_stack.append("function")
        self.generic_visit(node)
        self.scope_stack.pop()

    def add_chunk(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, chunk_type: str) -> None:
        decorator_lines = [decorator.lineno for decorator in node.decorator_list]
        start_line = min([node.lineno, *decorator_lines])
        end_line = node.end_lineno or node.lineno

        self.chunks.append(
            {
                "file_path": self.file_path,
                "name": node.name,
                "type": chunk_type,
                "start_line": start_line,
                "end_line": end_line,
                "source_code": "".join(self.source_lines[start_line - 1 : end_line]),
            }
        )


def chunk_file(
    file_path: str | Path,
    root_path: str | Path | None = None,
    *,
    strict: bool = False,
) -> list[CodeChunk]:
    """Return one source chunk per class, function, and method in file_path."""
    source_path = Path(file_path)

    try:
        source_code = source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        message = f"Skipping unreadable Python file {source_path}: {error}"
        if strict:
            raise ChunkingError(message) from error
        print(message, file=sys.stderr)
        return []

    try:
        syntax_tree = ast.parse(source_code, filename=str(source_path))
    except SyntaxError as error:
        message = f"Skipping invalid Python file {source_path}:{error.lineno}: {error.msg}"
        if strict:
            raise ChunkingError(message) from error
        print(message, file=sys.stderr)
        return []

    if root_path is None:
        display_path = str(source_path)
    else:
        try:
            display_path = str(source_path.relative_to(Path(root_path)))
        except ValueError:
            display_path = str(source_path)

    visitor = DeclarationVisitor(display_path, source_code.splitlines(keepends=True))
    visitor.visit(syntax_tree)
    visitor.chunks.sort(key=lambda chunk: (chunk["start_line"], -chunk["end_line"]))
    return visitor.chunks


def chunk_repository(repo_path: str | Path) -> list[CodeChunk]:
    """Scan a repository and collect chunks from every readable, valid Python file."""
    root_path = Path(repo_path)
    chunks: list[CodeChunk] = []

    for file_path in scan_repo(root_path):
        chunks.extend(chunk_file(file_path, root_path=root_path))

    return chunks