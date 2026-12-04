"""Check call relationships and stale-note detection on an isolated repo copy."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import database
from indexer import index_repo
from notes import get_notes, save_note
from relations import get_related


def main() -> None:
    sample_repo = Path(__file__).resolve().parent / "sample_repo"

    with TemporaryDirectory() as temporary_directory:
        temporary_path = Path(temporary_directory)
        repo_copy = temporary_path / "sample_repo"
        shutil.copytree(sample_repo, repo_copy)

        original_database_path = database.DB_PATH
        database.DB_PATH = temporary_path / "code_context.db"
        try:
            index_repo(repo_copy)

            chunks = database.get_all_chunks()
            chat_chunk = next(
                chunk for chunk in chunks
                if chunk["file_path"] == "app.py" and chunk["name"] == "chat"
            )
            medical_chunk = next(
                chunk for chunk in chunks
                if chunk["file_path"] == "app.py" and chunk["name"] == "is_medical_query"
            )
            related = get_related(int(chat_chunk["id"]))
            called_names = {relation["name"] for relation in related["calls"]}
            if "is_medical_query" not in called_names:
                raise AssertionError("Expected chat to resolve its call to is_medical_query.")
            print(f"Related calls for app.py:chat: {', '.join(sorted(called_names))}")
            print(f"Imports recorded for app.py:chat: {len(related['imports'])}")

            invoke_chunk = next(
                chunk for chunk in chunks
                if chunk["file_path"] == "app.py"
                and chunk["name"] == "invoke"
                and chunk["type"] == "method"
            )
            method_relations = get_related(int(invoke_chunk["id"]))
            if not method_relations["imports"]:
                raise AssertionError("Expected imports to be attached to method chunks too.")

            callers_before_edit = {
                relation["name"]
                for relation in get_related(int(medical_chunk["id"]))["called_by"]
            }
            if "test_is_medical_query" not in callers_before_edit:
                raise AssertionError("Expected a test function to resolve as an incoming call.")

            save_note("app.py", "is_medical_query", "Review medical query thresholds.")
            notes_before_edit = get_notes("app.py", "is_medical_query")
            if len(notes_before_edit) != 1 or notes_before_edit[0]["stale"]:
                raise AssertionError("The newly saved note should initially be current.")

            app_path = repo_copy / "app.py"
            app_source = app_path.read_text(encoding="utf-8")
            updated_source = app_source.replace("    score = 0", "    score = 1", 1)
            if updated_source == app_source:
                raise AssertionError("Could not find the medical scoring line to edit.")
            app_path.write_text(updated_source, encoding="utf-8")

            index_repo(repo_copy)
            notes_after_edit = get_notes("app.py", "is_medical_query")
            if len(notes_after_edit) != 1 or not notes_after_edit[0]["stale"]:
                raise AssertionError("The note should be flagged stale after its chunk changes.")
            updated_chunks = database.get_all_chunks()
            updated_medical_chunk = next(
                chunk for chunk in updated_chunks
                if chunk["file_path"] == "app.py" and chunk["name"] == "is_medical_query"
            )
            if updated_medical_chunk["id"] == medical_chunk["id"]:
                raise AssertionError("Re-indexing should have assigned a new chunk ID.")
            callers_after_edit = {
                relation["name"]
                for relation in get_related(int(updated_medical_chunk["id"]))["called_by"]
            }
            if "test_is_medical_query" not in callers_after_edit:
                raise AssertionError("Incoming edges should resolve to the new chunk ID.")
            print(f"Stale note detected after re-index: {notes_after_edit[0]['note_text']}")
        finally:
            database.DB_PATH = original_database_path

    print("Relation and stale-note checks passed.")


if __name__ == "__main__":
    main()