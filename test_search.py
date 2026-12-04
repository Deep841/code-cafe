"""Print hybrid search results for natural-language MediBot questions."""

from search import hybrid_search


QUERIES = [
    "How does the chat endpoint reject non medical questions?",
    "Which health terms are used to recognize medical questions?",
    "How does the application handle retrieval and language model errors?",
]


def main() -> None:
    for query in QUERIES:
        print(f"\nQuery: {query}")
        results = hybrid_search(query)

        if not results:
            print("  No matching chunks.")
            continue

        for result in results:
            print(
                f"  [{result['found_by']}] {result['file_path']}:{result['start_line']} "
                f"{result['type']} {result['name']} (score={result['score']:.4f})"
            )
            for preview_line in result["preview"].splitlines():
                print(f"    {preview_line}")


if __name__ == "__main__":
    main()