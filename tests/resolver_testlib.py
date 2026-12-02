"""Shared helpers for tests/test_resolver_*.py (not itself a test module)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "resolver_table"


def discover_table():
    """DDI_TABLE_DIR, else data/tables/CURRENT, else data/tables/STAGING, else newest data/tables/ddi-table-v0.9-*; None if absent."""
    env = os.environ.get("DDI_TABLE_DIR")
    if env and (Path(env) / "RELEASE.json").exists():
        return Path(env)
    base = ROOT / "data" / "tables"
    for pointer in ("CURRENT", "STAGING"):
        cur = base / pointer
        if cur.is_file():
            d = base / cur.read_text(encoding="utf-8").strip().splitlines()[0].strip()
            if (d / "RELEASE.json").exists():
                return d
    cands = sorted(p for p in base.glob("ddi-table-v0.9-*") if (p / "RELEASE.json").exists()) \
        if base.is_dir() else []
    return cands[-1] if cands else None
