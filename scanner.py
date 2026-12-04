"""Find readable Python files in a repository."""

import os
import sys
from pathlib import Path
from typing import Callable


SKIP_DIRECTORIES = {".git", "node_modules", ".venv"}


def scan_repo(
    repo_path: str | Path,
    error_callback: Callable[[str], None] | None = None,
) -> list[Path]:
    """Return readable .py files under repo_path, excluding generated directories."""
    root_path = Path(repo_path)

    def report_error(message: str) -> None:
        if error_callback is None:
            print(message, file=sys.stderr)
        else:
            error_callback(message)

    try:
        if not root_path.is_dir():
            report_error(f"Skipping repository path that is not a directory: {root_path}")
            return []
    except OSError as error:
        report_error(f"Skipping repository path {root_path}: {error}")
        return []

    python_files: list[Path] = []

    def report_walk_error(error: OSError) -> None:
        report_error(f"Skipping unreadable directory {error.filename}: {error}")

    for current_dir, directory_names, file_names in os.walk(
        root_path, topdown=True, onerror=report_walk_error
    ):
        directory_names[:] = sorted(
            directory_name
            for directory_name in directory_names
            if directory_name not in SKIP_DIRECTORIES
        )

        for file_name in sorted(file_names):
            if not file_name.endswith(".py"):
                continue

            file_path = Path(current_dir) / file_name
            try:
                with file_path.open("rb") as source_file:
                    source_file.read(1)
            except OSError as error:
                report_error(f"Skipping unreadable Python file {file_path}: {error}")
                continue

            python_files.append(file_path)

    return python_files