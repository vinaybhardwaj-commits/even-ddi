"""The data of the V4 layers as a ddipack-1 file: shipped, checked and pinned the way the interaction table is.

    <table_id>.ddipack + <table_id>.ddipack.sha256 ("file_sha256 <hex>" and "content_sha256 <hex>")

Each row holds one entry as compact JSON text, in stored order, so what is read back is what was written.
"""
import csv
import hashlib
import json
import os
import tempfile

from .build import build
from .pack import Pack, PackError, VerifyError, sha256_file

KIND = "v4-layer-data"
PREFIX = "ddi-v4data-1-"
REQUIRED = ("geri_concepts", "geri_rules", "allergy_members", "allergy_facts", "allergy_held", "allergy_names",
            "inputs")
POPULATION = "population"


def _text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _tables(geri, allergy, population):
    t = {"geri_concepts": list(geri["concepts"].items()),
         "geri_rules": [(r["id"], r) for r in geri["rules"]],
         "allergy_members": list(allergy["members"].items()),
         "allergy_facts": [(m, f) for m, fs in allergy["facts"].items() for f in fs],
         "allergy_held": [(str(h["mol_id"]), h) for h in allergy.get("held") or ()],
         "allergy_names": list(allergy["names"].items()),
         "inputs": [("geri", geri["input_sha256"]), ("allergy", allergy["input_sha256"])]}
    if population is not None:
        t[POPULATION] = [(m, s) for m, ss in population["statements"].items() for s in ss]
        t["inputs"].append((POPULATION, population["input_sha256"]))
    return t


def write(geri, allergy, population, out_dir):
    """The three compiled objects -> a pack in out_dir. Deterministic. -> the build report of ddipack.build."""
    tables = _tables(geri, allergy, population)
    with tempfile.TemporaryDirectory() as t:
        sums = {}
        for name, rows in tables.items():
            p = os.path.join(t, name + ".csv")
            with open(p, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(("key", "json"))
                w.writerows((k, _text(v)) for k, v in rows)
            sums[name + ".csv"] = sha256_file(p)
        ident = hashlib.sha256(_text(sorted(sums.items())).encode("utf-8")).hexdigest()
        table_id = PREFIX + ident[:8]
        folder = os.path.join(t, table_id)
        os.mkdir(folder)
        for fn in sums:
            os.rename(os.path.join(t, fn), os.path.join(folder, fn))
        with open(os.path.join(folder, "RELEASE.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(_text({"table_id": table_id, "kind": KIND, "refuted": False, "sha256": sums}) + "\n")
        return build(folder, os.path.join(out_dir, table_id + ".ddipack"), commit="unknown")


def read(pack):
    """An open Pack -> {"geri": ..., "allergy": ..., "population": ... or None}."""
    if pack.release.get("kind") != KIND:
        raise PackError("not a V4 data pack: %s" % pack.path)
    held = {n[:-4] for n in pack.names()}
    missing = [n for n in REQUIRED if n not in held]
    if missing:
        raise PackError("V4 data pack lacks: %s" % ", ".join(missing))

    def rows(name):
        return [(r["key"], json.loads(r["json"])) for r in pack.rows(name)]

    def grouped(name):
        out = {}
        for k, v in rows(name):
            out.setdefault(k, []).append(v)
        return out

    sums = dict(rows("inputs"))
    population = None
    if POPULATION in held:
        population = {"input_sha256": sums[POPULATION], "statements": grouped(POPULATION)}
    return {"geri": {"input_sha256": sums["geri"], "concepts": dict(rows("geri_concepts")),
                     "rules": [v for _, v in rows("geri_rules")]},
            "allergy": {"input_sha256": sums["allergy"], "members": dict(rows("allergy_members")),
                        "facts": grouped("allergy_facts"), "held": [v for _, v in rows("allergy_held")],
                        "names": dict(rows("allergy_names"))},
            "population": population}


def load(path, expect_content_sha256=None, expect_file_sha256=None):
    """Open, check against the sidecar (and the pins, if given) and read a V4 data pack. Raises on any mismatch.
    Same checks as the table: file sha256 against the sidecar; with a pin, a full recompute of the content digest."""
    pack = Pack(path)
    try:
        fsha = sha256_file(pack.path)
        if expect_file_sha256 and fsha != expect_file_sha256:
            raise VerifyError("file sha256 %s is not the expected %s" % (fsha, expect_file_sha256))
        pack.verify(full=bool(expect_content_sha256 or expect_file_sha256),
                    expected_content_sha256=expect_content_sha256)
        data = read(pack)
        data["table_id"], data["content_sha256"] = pack.table_id, pack.content_sha256
        return data
    finally:
        pack.close()
