"""Knowledge Bank finalize pipeline (§4.6 steps 5-8).

On approval, the API GW calls finalize with the one-time approval token:

    (a) approval row is `approved` and the token hash matches;
    (b) token is single-use (hash cleared on consumption);
    (c) staged file → live KB directory;
    (d) git add + commit with the §4.6 message format
        ``Approval: <approval_id> [add|update|delete] <path>``;
    (e) Chroma re-index (real embedded client, §4.6 step 6f);
    (f) knowledge_item row: git_commit_hash, status=active, chunk_count.

Delete operations archive (move to /archive) instead of removing, and
drop the item's chunks from Chroma by hash — never physically remove.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from services.knowledge_bank.staging import KBStageManager

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.engine import Engine


class FinalizeError(RuntimeError):
    """§4.6 finalize precondition failed or git/Chroma step failed."""


@dataclass(frozen=True)
class FinalizeResult:
    item_id: str
    path: str
    git_commit_hash: str
    chunk_count: int
    indexed_chunk_ids: list[str]


def _git(repo: Path, *args: str) -> str:
    """Run a git command as the KB role; raises FinalizeError on failure."""
    result = subprocess.run(  # nosec B603, B607 - fixed "git" argv, scrubbed env, no shell
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={
            "GIT_AUTHOR_NAME": "kbuser",
            "GIT_AUTHOR_EMAIL": "kbuser@mike.local",
            "GIT_COMMITTER_NAME": "kbuser",
            "GIT_COMMITTER_EMAIL": "kbuser@mike.local",
            "HOME": str(repo),
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        },
    )
    if result.returncode != 0:
        raise FinalizeError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _verify_and_consume_token(engine: Engine, approval_id: str, token: str) -> None:
    """§4.6 step 6a-c: approved status, hash match, single-use consumption."""
    import hashlib
    import uuid as _uuid

    from sqlalchemy import select, update

    from mike_common.db import Base

    approval = Base.metadata.tables["approval_request"]
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with engine.begin() as conn:
        row = conn.execute(
            select(approval.c.status, approval.c.approval_token_hash).where(
                approval.c.id == _uuid.UUID(approval_id)
            )
        ).fetchone()
        if row is None:
            raise FinalizeError("approval not found")
        if row.status != "approved":
            raise FinalizeError(f"approval not in approved state: {row.status}")
        if row.approval_token_hash is None or row.approval_token_hash != token_hash:
            raise FinalizeError("approval token mismatch or already consumed")
        conn.execute(
            update(approval)
            .where(approval.c.id == _uuid.UUID(approval_id))
            .values(approval_token_hash=None)
        )


def finalize_kb_item(
    *,
    engine: Engine,
    approval_id: str,
    approval_token: str,
    kb_root: Path,
    archive_root: Path,
    collection: Any,
    content: bytes,
    filename: str,
    domain_path: str,
    title: str,
    user_id: str,
    operation: str = "add",
    chunk_size: int = 1000,
) -> FinalizeResult:
    """Run the §4.6 finalize flow for one approved knowledge item."""
    import uuid as _uuid

    from sqlalchemy import insert, select

    from mike_common.db import Base

    _verify_and_consume_token(engine, approval_id, approval_token)

    knowledge_item = Base.metadata.tables["knowledge_item"]

    if operation == "delete":
        return _finalize_delete(
            engine=engine,
            approval_id=approval_id,
            kb_root=kb_root,
            archive_root=archive_root,
            collection=collection,
            filename=filename,
            user_id=user_id,
        )

    # (c) stage → write into the live KB tree via the real stage manager.
    manager = KBStageManager(staging_root=kb_root / ".staging")
    staged = manager.stage(content, original_filename=filename)
    live_rel = f"{domain_path}/{filename}" if domain_path else filename
    live_path = kb_root / live_rel
    live_path.parent.mkdir(parents=True, exist_ok=True)
    live_path.write_bytes(content)

    # (d) git add + commit with the §4.6 message format.
    _git(kb_root, "add", "-A")
    commit_msg = f"Approval: {approval_id} [{operation}] {live_rel}"
    _git(kb_root, "commit", "-m", commit_msg, "--allow-empty")
    commit_hash = _git(kb_root, "rev-parse", "HEAD")

    # (e) Chroma index (§4.6 step 6f): chunk + embed + upsert.
    text = content.decode("utf-8", errors="replace")
    chunks = [text[i : i + chunk_size] for i in range(0, max(len(text), 1), chunk_size)]
    item_id = _uuid.uuid4()
    chunk_ids = [f"{item_id}-chunk-{i}" for i in range(len(chunks))]
    collection.upsert(
        ids=chunk_ids,
        documents=chunks,
        metadatas=[
            {
                "item_id": str(item_id),
                "item_hash": staged.file_hash,
                "domain_path": domain_path,
                "title": title,
                "path": live_rel,
                "chunk_index": i,
            }
            for i in range(len(chunks))
        ],
    )

    # (f) knowledge_item row: active + commit hash + chunk_count.
    domain_table = Base.metadata.tables["knowledge_domain"]
    with engine.begin() as conn:
        domain_row = conn.execute(
            select(domain_table.c.id).where(
                domain_table.c.path == (domain_path or "/")
            )
        ).fetchone()
        if domain_row is None:
            conn.execute(
                insert(domain_table).values(
                    id=_uuid.uuid4(),
                    user_id=_uuid.UUID(user_id),
                    path=domain_path or "/",
                    name=(domain_path.rsplit("/", 1)[-1] if domain_path else "root"),
                    depth=len(domain_path.split("/")) if domain_path else 0,
                )
            )
            domain_row = conn.execute(
                select(domain_table.c.id).where(
                    domain_table.c.path == (domain_path or "/")
                )
            ).fetchone()
        assert domain_row is not None
        conn.execute(
            insert(knowledge_item).values(
                id=item_id,
                user_id=_uuid.UUID(user_id),
                domain_id=domain_row.id,
                path=live_rel,
                file_hash=staged.file_hash,
                title=title,
                type="document",
                format="md",
                status="active",
                chunk_count=len(chunks),
                source="manual",
                git_commit_hash=commit_hash,
                approval_id=_uuid.UUID(approval_id),
            )
        )

    return FinalizeResult(
        item_id=str(item_id),
        path=live_rel,
        git_commit_hash=commit_hash,
        chunk_count=len(chunks),
        indexed_chunk_ids=chunk_ids,
    )


def _finalize_delete(
    *,
    engine: Engine,
    approval_id: str,
    kb_root: Path,
    archive_root: Path,
    collection: Any,
    filename: str,
    user_id: str,
) -> FinalizeResult:
    """§4.6 step 7: archive (never rm) + Chroma delete by hash."""
    import hashlib
    import shutil

    from sqlalchemy import update

    from mike_common.db import Base

    knowledge_item = Base.metadata.tables["knowledge_item"]
    live_rel = filename
    live_path = kb_root / live_rel
    if not live_path.exists():
        raise FinalizeError(f"cannot delete missing item: {live_rel}")

    file_hash = hashlib.sha256(live_path.read_bytes()).hexdigest()

    archive_root.mkdir(parents=True, exist_ok=True)
    shutil.move(str(live_path), str(archive_root / live_path.name))

    _git(kb_root, "add", "-A")
    _git(kb_root, "commit", "-m", f"Approval: {approval_id} [delete] {live_rel}")
    commit_hash = _git(kb_root, "rev-parse", "HEAD")

    # Chroma delete by hash (§4.6 step 7).
    try:
        collection.delete(where={"item_hash": file_hash})
    except Exception as exc:  # pragma: no cover - chroma API variance
        raise FinalizeError(f"chroma delete failed: {exc}") from exc

    with engine.begin() as conn:
        conn.execute(
            update(knowledge_item)
            .where(knowledge_item.c.path == live_rel)
            .values(status="archived", git_commit_hash=commit_hash)
        )

    return FinalizeResult(
        item_id="",
        path=live_rel,
        git_commit_hash=commit_hash,
        chunk_count=0,
        indexed_chunk_ids=[],
    )


def semantic_search(
    collection: Any,
    *,
    query: str,
    k: int = 5,
    domain_path: str | None = None,
) -> list[dict[str, Any]]:
    """§4.6 read path: KB-only semantic retrieval with §4.4-L5 metadata."""
    where = {"domain_path": domain_path} if domain_path else None
    res = collection.query(query_texts=[query], n_results=k, where=where)
    hits: list[dict[str, Any]] = []
    ids = res.get("ids", [[]])[0]
    docs = res.get("documents", [[]])[0]
    metas = res.get("metadatas", [[]])[0]
    dists = res.get("distances", [[0.0] * len(ids)])[0]
    for i, chunk_id in enumerate(ids):
        hits.append(
            {
                "chunk_id": chunk_id,
                "document": docs[i] if i < len(docs) else "",
                "metadata": metas[i] if i < len(metas) else {},
                "relevance_score": 1.0 - float(dists[i]) if i < len(dists) else 0.0,
            }
        )
    return hits


__all__ = [
    "FinalizeError",
    "FinalizeResult",
    "finalize_kb_item",
    "semantic_search",
]
