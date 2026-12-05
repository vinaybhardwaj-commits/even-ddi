"""Shared helpers for tests/test_resolver_*.py (not itself a test module)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "resolver_table"


def codes_of(R, name):
    """Item codes of the formulary items whose text is `name`, sorted; [] when the table has none.  Tests look items
    up by product name and never write an item code.  A table that writes item texts as "<generic>-<name>" (v1.1) is
    searched by that ending when no text is the bare name."""
    got = sorted(i.code for i in R.item_text.get(name.lower(), ()) if i.code)
    return got or sorted(i.code for i in R.item_code.values() if i.code and i.text.lower().endswith("-" + name.lower()))


def code_of(R, name):
    """The first of codes_of(R, name), else None."""
    c = codes_of(R, name)
    return c[0] if c else None


def confirmed_fix(R, key):
    """The molecules a confirmed name fix of this table gives the light key `key`, else None."""
    a = R.alias.get(key)
    return a[0] if a and a[1] == "confirmed_fix" else None


def listed_sets(r):
    """The molecule-name lists of a result's candidate_sets (every could-not-check result carries them)."""
    return [c["names"] for c in r.get("candidate_sets", ())]


def bare_brands(R):
    """Every brand key of this table whose rows list NO ingredients and whose first word is a molecule alias that is
    neither the molecule's own INN ('Oxytocin Injection' is oxytocin) nor a confirmed name fix: a word the brand merely
    shares with a molecule ('Elm 0.5mg Tablet').  Sorted."""
    return [k for k in sorted(R.brand_idx)
            if len(k.split()) > 1 and k.split()[0] in R.alias and k.split()[0] not in R._inn
            and not confirmed_fix(R, k.split()[0]) and k not in R.item_text and k not in R.alias and not R._brand_sets(k)]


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


def named_table_dir(name):
    """data/tables/<name> if unpacked there; else the DDI_TABLE_DIR folder when its RELEASE.json is that table (a .ddipack
    given to DDI_TABLE_DIR is unpacked into a temp folder by tests/__init__); else a path that does not exist."""
    d = ROOT / "data" / "tables" / name
    if (d / "RELEASE.json").is_file():
        return str(d)
    env = os.environ.get("DDI_TABLE_DIR")
    if env and (Path(env) / "RELEASE.json").is_file():
        try:
            import json
            if json.loads((Path(env) / "RELEASE.json").read_text(encoding="utf-8")).get("table_id") == name:
                return env
        except (OSError, ValueError):
            pass
    return str(d)


def shared_only(case, R, text):
    """r15g: `text` is could-not-check, or reads only what every candidate holds and lists the rest."""
    full, x = R._resolve(text), R.resolve(text)
    if full["ingredients"]:
        return x
    got = {i["name"] for i in x["ingredients"]}
    if not got:
        case.assertEqual(x["status"], "unresolved", (text, x))
        return x
    listed = {u["text"] for u in x.get("unchecked_parts", ())}
    case.assertTrue(listed and full["candidate_sets"], (text, x))
    for c in full["candidate_sets"]:
        case.assertTrue(got <= set(c["names"]) and set(c["names"]) - got <= listed, (text, c, x))
    return x
