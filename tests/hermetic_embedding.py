"""Deterministic, network-free embedder for KB pipeline tests.

Chroma's default embedder downloads an ONNX model on first use, which fails
wherever the network is blocked. The KB tests assert stage -> index ->
retrieve behaviour, so a lexical bag-of-words embedding is enough: texts that
share words are close, unrelated texts are not. Set
``MIKE_TEST_REAL_EMBEDDER=1`` to run the same tests against chroma's real
default model instead (needs the model cached or network access).
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any

_TOKEN = re.compile(r"[a-z0-9]+")


class HashingBagOfWordsEmbedding:
    """Hashing-trick term-frequency vectors, L2-normalised, fixed width."""

    DIMENSIONS = 512

    @staticmethod
    def name() -> str:
        return "mike-hermetic-bow"

    def is_legacy(self) -> bool:
        return False

    @staticmethod
    def default_space() -> str:
        return "cosine"

    @staticmethod
    def supported_spaces() -> list[str]:
        return ["cosine", "l2", "ip"]

    def __call__(self, input: Any) -> Any:
        return self._embed(input)

    def embed_query(self, input: Any) -> Any:
        return self._embed(input)

    def _embed(self, input: Any) -> Any:
        import numpy as np

        texts = [input] if isinstance(input, str) else list(input)
        vectors: list[Any] = []
        for text in texts:
            vec = np.zeros(self.DIMENSIONS, dtype=np.float32)
            for token in _TOKEN.findall(str(text).lower()):
                digest = hashlib.sha256(token.encode()).digest()
                index = int.from_bytes(digest[:4], "big") % self.DIMENSIONS
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vec[index] += sign
            norm = float(np.linalg.norm(vec))
            if norm == 0.0:  # empty/untokenisable text: any fixed unit vector
                vec[0] = 1.0
                norm = 1.0
            vectors.append(vec / norm)
        return vectors


def kb_embedding_function() -> Any:
    """The embedding function KB tests should hand to chroma collections."""
    if os.environ.get("MIKE_TEST_REAL_EMBEDDER") == "1":
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

        return DefaultEmbeddingFunction()
    return HashingBagOfWordsEmbedding()
