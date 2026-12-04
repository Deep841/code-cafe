"""Sentence-transformers embedding model used by the code index."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from sentence_transformers import SentenceTransformer


MODEL_NAME = "all-MiniLM-L6-v2"


@lru_cache(maxsize=1)
def _load_model() -> SentenceTransformer:
    try:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(MODEL_NAME)
    except Exception as error:
        raise RuntimeError(
            f"Could not load sentence-transformers model '{MODEL_NAME}': {error}"
        ) from error


def embed_text(text: str) -> np.ndarray:
    """Encode text as a float32 NumPy embedding vector."""
    try:
        import numpy as np

        embedding = np.asarray(
            _load_model().encode(text, convert_to_numpy=True, show_progress_bar=False),
            dtype=np.float32,
        )
        if embedding.ndim != 1 or embedding.size == 0:
            raise ValueError(f"Expected a non-empty vector, got shape {embedding.shape}")
        return embedding
    except Exception as error:
        raise RuntimeError(f"Could not embed text with '{MODEL_NAME}': {error}") from error