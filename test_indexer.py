"""Index the bundled sample repository twice and verify the second pass skips it."""

from pathlib import Path

from indexer import index_repo


def main() -> None:
    sample_repo = Path(__file__).resolve().parent / "sample_repo"
    print("First indexing pass")
    first_run = index_repo(sample_repo)

    print("\nSecond indexing pass")
    second_run = index_repo(sample_repo)

    if second_run["files_indexed"] != 0:
        raise AssertionError("The second indexing pass should not index any files.")
    if second_run["files_skipped"] != second_run["files_found"]:
        raise AssertionError("The second indexing pass should skip every discovered file.")
    if second_run["chunks_saved"] != 0:
        raise AssertionError("The second indexing pass should not save any chunks.")
    if first_run["errors"] or second_run["errors"]:
        raise AssertionError("Both indexing passes should complete without errors.")

    print("\nTwo-pass indexing check passed.")


if __name__ == "__main__":
    main()