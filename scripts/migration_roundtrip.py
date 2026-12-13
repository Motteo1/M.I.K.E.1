"""P4-T06 executable round-trip probe (also used as the acceptance evidence).

Fresh DB -> upgrade head (43 tables: 34 spec + scheduled_activity +
seven Phase-7 agent tables + telegram_link_code; head telegram_link_code_01
stamped) -> downgrade base (schema fully removed) -> re-upgrade
(byte-identical table inventory).
Run: .venv/bin/python scripts/migration_roundtrip.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from alembic.config import Config  # noqa: E402

from alembic import command  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp()) / "p4t06.db"
    os.environ["ALEMBIC_DATABASE_URL"] = f"sqlite:///{tmp}"
    os.environ.pop("DATABASE_URL", None)

    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))

    command.upgrade(cfg, "head")
    con = sqlite3.connect(tmp)
    tables = sorted(
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE"
            " 'sqlite_%' AND name != 'alembic_version'"
        )
    )
    ver = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    con.close()
    print(f"upgrade head: {len(tables)} tables, version={ver}")
    assert len(tables) == 43, f"expected 43 tables, got {len(tables)}"
    assert ver == "telegram_link_code_01", f"unexpected stamp {ver}"

    command.downgrade(cfg, "base")
    con = sqlite3.connect(tmp)
    left = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    con.close()
    print(f"downgrade base: remaining tables = {left}")
    assert left == [], f"downgrade left tables behind: {left}"

    command.upgrade(cfg, "head")
    con = sqlite3.connect(tmp)
    tables2 = sorted(
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE"
            " 'sqlite_%' AND name != 'alembic_version'"
        )
    )
    con.close()
    print(f"re-upgrade: {len(tables2)} tables, identical={tables2 == tables}")
    assert tables2 == tables
    print("ROUND-TRIP CLEAN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
