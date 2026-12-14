"""SYSTEM_MAP.md contract (RED first).

Locks the system map to the actual repository: directories, services,
dependency edges, and counts must match disk reality, not aspiration.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "SYSTEM_MAP.md"
TEXT = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""


def test_system_map_exists() -> None:
    assert DOC.is_file(), "SYSTEM_MAP.md is the map deliverable"


def test_code_fences_balanced() -> None:
    assert TEXT.count("```") % 2 == 0, "unclosed code fence"


def test_service_inventory_matches_disk() -> None:
    """Every service dir on disk (with a service.py/api.py) must be mapped."""
    services_root = REPO / "services"
    on_disk = {
        p.name
        for p in services_root.iterdir()
        if p.is_dir()
        and not p.name.startswith(("__", "."))
        and ((p / "service.py").is_file() or (p / "api.py").is_file())
    }
    on_disk.add("api_gateway")  # routers layout
    missing = {name for name in on_disk if name not in TEXT}
    assert not missing, f"services on disk missing from the map: {sorted(missing)}"


def test_shared_lib_mapped() -> None:
    for mod in ("mike_common", "approval", "db", "security", "engine.py"):
        assert mod in TEXT, f"shared lib component {mod} must be mapped"


def test_tests_tree_mapped() -> None:
    for t in ("tests/db", "tests/e2e", "tests/docker", "tests/integration"):
        assert t in TEXT, f"{t} must appear in the tests mapping"


def test_runtime_and_entrypoint_mapped() -> None:
    for f in ("services/runtime.py", "services/health_endpoint.py", "setup.sh"):
        assert f in TEXT, f"{f} must be mapped"


def test_key_dependency_edges_stated() -> None:
    """Real import edges (verified against source) must be in the map.

    Each edge is checked on BOTH sides (review 2026-12-13 §7: the old test
    only asserted the source name appeared anywhere in the document — the
    `_b, _c` halves were literally unused parameters): the import must exist
    in the source tree, and both endpoints must be stated in the map.
    """
    edges = [
        # (source file, import pattern proving the edge, map source, map target)
        (
            "services/runtime.py",
            r"from mike_common\.db import create_hardened_engine",
            "services/runtime.py",
            "db/engine.py",
        ),
        (
            "services/api_gateway/routers/tasks.py",
            r"from mike_common\.db import Base",
            "api_gateway",
            "mike_common",
        ),
        (
            "services/knowledge_bank/api.py",
            r"import chromadb",
            "knowledge_bank",
            "Chroma",
        ),
    ]
    for src, pattern, a, b in edges:
        src_path = REPO / src
        assert src_path.is_file(), f"edge source file {src} must exist"
        assert re.search(pattern, src_path.read_text(encoding="utf-8")), (
            f"the {a} -> {b} edge no longer exists in {src}; update the map"
        )
        assert a in TEXT, f"edge source {a} must be mapped"
        assert b in TEXT, f"edge target {b} must be mapped"


def test_counts_match_disk() -> None:
    """Any 'N services'/'N tables' claim must match reality (disk truth:
    19 python package dirs incl. shared/testing_framework; 18 runtime
    services = 17 underscore dirs excluding shared + testing_framework
    minus the two hyphen-named leftovers... measured directly)."""
    match = re.search(r"(\d+)\s+python\s+service\s+packages", TEXT, re.I)
    assert match, "a 'python service packages' count must be stated"
    services_root = REPO / "services"
    real = len(
        [
            p
            for p in services_root.iterdir()
            if p.is_dir()
            and not p.name.startswith(("__", "."))
            and any(p.rglob("*.py"))
        ]
    )
    assert int(match.group(1)) == real, f"claimed {match.group(1)}, disk has {real}"

    # The table count is disk truth too: count the models' __tablename__s rather
    # than pinning a historical literal.
    models_root = REPO / "services" / "shared" / "mike_common" / "db" / "models"
    tables = {
        name
        for path in models_root.glob("*.py")
        for name in re.findall(r'__tablename__\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8"))
    }
    assert re.search(rf"\b{len(tables)}\b\s+SQLAlchemy tables", TEXT), (
        f"the map must state the real {len(tables)}-table schema"
    )
