"""Print AST chunks from the bundled sample repository."""

from pathlib import Path

from chunker import chunk_repository


def main() -> None:
    sample_repo = Path(__file__).resolve().parent / "sample_repo"
    chunks = chunk_repository(sample_repo)

    for chunk in chunks:
        print(
            f"\n=== {chunk['file_path']}:{chunk['start_line']}-{chunk['end_line']} "
            f"{chunk['type']} {chunk['name']} ==="
        )
        print(chunk["source_code"], end="")

    print(f"\nPrinted {len(chunks)} chunks.")


if __name__ == "__main__":
    main()