"""Seed Chroma's default ONNX MiniLM-L6-v2 embedding model from the build context.

chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 resolves its download
target as ``Path.home() / .cache / chroma / onnx_models / all-MiniLM-L6-v2``
at import time and re-downloads on the first query when the extracted
``onnx/`` folder is missing.  Service containers run as uid 10001 and
answers must not depend on egress (P5-T02 drill), so the model archive is
shipped in the build context (``onnx-models.tar.gz``, sha256-pinned),
verified, and extracted into /mike — the uid 10001 home — and
knowledge-bank sets HOME=/mike so runtime resolution finds it.
"""

from __future__ import annotations

import hashlib
import shutil
import tarfile
from pathlib import Path

MODEL_NAME = "all-MiniLM-L6-v2"
ARCHIVE_SRC = Path("/tmp/seed-onnx/onnx-models.tar.gz")
MODEL_SHA256 = (
    "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
)
ONNX_FILES = (
    "config.json",
    "model.onnx",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.txt",
)


def main() -> None:
    target = Path("/mike") / ".cache" / "chroma" / "onnx_models" / MODEL_NAME
    extracted = target / "onnx"
    if all((extracted / name).exists() for name in ONNX_FILES):
        print(f"onnx model already seeded at {extracted}")
        return

    digest = hashlib.sha256()
    with ARCHIVE_SRC.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            digest.update(chunk)
    if digest.hexdigest() != MODEL_SHA256:
        raise SystemExit("onnx model archive checksum mismatch — refusing to seed")

    target.mkdir(parents=True, exist_ok=True)
    archive = target / "onnx.tar.gz"
    shutil.copy2(ARCHIVE_SRC, archive)
    with tarfile.open(archive, mode="r:gz") as tar:
        tar.extractall(target)
    missing = [name for name in ONNX_FILES if not (extracted / name).exists()]
    if missing:
        raise SystemExit(f"onnx model extraction incomplete: missing {missing}")
    archive.unlink()
    print(f"onnx model seeded at {extracted}")


if __name__ == "__main__":
    main()
