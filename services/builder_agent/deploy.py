"""Tool deployment + registration (§3.6 builder lifecycle tail).

After the Builder pipeline has staged hash-verified files and the Docker
Proxy has built/pushed the image (one-time approval tokens, §4.6), the
deploy step:

    1. persists the ``registered_tool`` row (status=deployed) with exposure
       metadata (public URL path, internal port, network);
    2. links the originating ``builder_job`` to the tool + approval;
    3. appends a ``docker.deploy`` audit row (§4.7 builder stages).

Only plain SQLAlchemy Core rows are touched (SQLite harness + Postgres).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def register_deployed_tool(
    engine: Engine,
    *,
    user_id: str,
    name: str,
    project_slug: str,
    description: str,
    image_tag: str,
    approval_id: str | None = None,
    internal_port: int = 8000,
    public_url_path: str | None = None,
) -> dict[str, Any]:
    """Insert a deployed ``registered_tool`` row; returns its identity dict."""
    import uuid

    from mike_common.db import Base

    tool_id = uuid.uuid4()
    url_path = public_url_path or f"/tools/{project_slug}"
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["registered_tool"]
            .insert()
            .values(
                id=tool_id,
                user_id=uuid.UUID(user_id),
                name=name,
                description=description,
                project_slug=project_slug,
                repository_url=f"http://localhost:5000/{project_slug}",
                container_name=f"mike-tool-{project_slug}",
                image_tag=image_tag,
                internal_port=internal_port,
                public_url_path=url_path,
                network="backend",
                status="deployed",
                deploy_approval_id=uuid.UUID(approval_id) if approval_id else None,
                risk_exposure={"internet_required": False, "volumes": 0},
            )
        )
    return {
        "tool_id": str(tool_id),
        "project_slug": project_slug,
        "public_url_path": url_path,
        "image_tag": image_tag,
        "status": "deployed",
    }


def link_job_to_tool(
    engine: Engine,
    *,
    job_id: str,
    tool_id: str,
    approval_id: str | None = None,
    build_log: str | None = None,
) -> None:
    """Mark the builder_job deployed and link it to the registered tool."""
    import uuid
    from datetime import UTC, datetime

    from mike_common.db import Base

    values: dict[str, Any] = {
        "tool_id": uuid.UUID(tool_id),
        "status": "deployed",
        "completed_at": datetime.now(UTC),
    }
    if approval_id is not None:
        values["approval_id"] = uuid.UUID(approval_id)
    if build_log is not None:
        values["build_log"] = build_log

    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["builder_job"]
            .update()
            .where(Base.metadata.tables["builder_job"].c.id == uuid.UUID(job_id))
            .values(**values)
        )


__all__ = ["link_job_to_tool", "register_deployed_tool"]
