# Code Context MCP Server
Code Context indexes Python files from a local repository into a SQLite database.
It lets an MCP client search code, open indexed chunks, and inspect functions, calls, and imports.
It also stores notes on code so you can see when the code behind a note has changed.

## Setup

From this project directory, create and activate a virtual environment, install the packages, and clone the sample repository:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
git clone https://github.com/deep841/medical-ai-chatbot sample_repo
```

The first indexing run downloads the sentence-transformers model used to embed code. Start the server through an MCP client, then call `index_repo` to build the index.

## Repository and Database Paths

Set `REPO_PATH` to the repository to index and `DB_PATH` to the SQLite database file. You can set either value as an environment variable or in `config.json`; environment variables take precedence. Relative paths in either place are resolved from this project directory. By default, the paths are `sample_repo` and `code_context.db`.

## MCP Tools

| Tool | What it does |
| --- | --- |
| `index_repo` | Indexes new or changed Python files in the configured repository. |
| `index_status` | Reports indexed counts, the last index time, and source files that changed. |
| `search_code` | Finds code using keyword and semantic search. |
| `get_code` | Returns the full source and location for an indexed chunk. |
| `get_related` | Shows a chunk's calls, callers, and file imports with locations. |
| `save_note` | Saves or replaces a note attached to a file and chunk name. |
| `get_notes` | Lists notes, optionally filtered by file, chunk name, or note text, and reports whether each is stale. |
| `get_project_overview` | Lists indexed files and their class or function names and line ranges. |

## VS Code

Create `.vscode/mcp.json` in your local project. This folder is gitignored because the server, interpreter, repository, and database paths are machine-specific. Replace the placeholder paths below with paths on your machine:

```json
{
	"servers": {
		"code-context": {
			"type": "stdio",
			"command": "/path/to/code-context-server/.venv/bin/python",
			"args": ["/path/to/code-context-server/server.py"],
			"env": {
				"REPO_PATH": "/path/to/code-context-server/sample_repo",
				"DB_PATH": "/path/to/code-context-server/code_context.db"
			}
		}
	}
}
```

## Search and Notes

Hybrid search runs keyword and semantic searches, then merges their ranked results with Reciprocal Rank Fusion (RRF).
If semantic embedding fails, search falls back to keyword results.

Each note stores a hash of the matching code chunk when the note is saved.
When notes are read, the current chunk is compared with that hash; a missing or changed chunk is marked stale.
