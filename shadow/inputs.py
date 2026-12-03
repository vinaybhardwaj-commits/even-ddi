"""Readers for the two shadow input forms (DDI-SHADOW-INPUT-FORMAT v1). No PHI is kept or echoed."""
import csv
import hashlib
import json
import os

N_ALIASES = ("n", "n_prescriptions_12m", "n_prescriptions_30d", "count")


class InputError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_form(path):
    """Return 'A' (JSON Lines), 'B' (pair CSV) or 'C' (reference-checker TSV) from the first non-empty line."""
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            if s.startswith("{"):
                return "A"
            tcols = [c.strip().lower() for c in s.split("\t")]
            if {"ref_grade", "item_a", "item_b", "n"} <= set(tcols):
                return "C"
            cols = [c.strip().lower() for c in next(csv.reader([s]))]
            if "drug_a" in cols and "drug_b" in cols and any(c in N_ALIASES for c in cols):
                return "B"
            raise InputError("cannot detect input form from the first line (need JSON object or header drug_a,drug_b,n)")
    raise InputError("input file is empty")


def read_form_b(path):
    """-> (rows, rejected, n_header, sidecar). rows = [{'line','drug_a','drug_b','n'}]."""
    rows, rejected = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        header = None
        for i, rec in enumerate(rd, start=1):
            if not rec or not any(c.strip() for c in rec):
                continue
            if header is None:
                header = [c.strip().lower() for c in rec]
                try:
                    ia, ib = header.index("drug_a"), header.index("drug_b")
                    in_ = next(header.index(a) for a in N_ALIASES if a in header)
                except (ValueError, StopIteration):
                    raise InputError("Form B header must have drug_a, drug_b and one of " + ", ".join(N_ALIASES))
                n_header = header[in_]
                continue
            try:
                a, b, n = rec[ia].strip(), rec[ib].strip(), int(rec[in_].strip())
                if not a or not b or n < 0:
                    raise ValueError
            except (ValueError, IndexError):
                rejected.append(i)
                continue
            rows.append({"line": i, "drug_a": a, "drug_b": b, "n": n})
    sidecar = None
    sc = path + ".totals.json"
    if os.path.exists(sc):
        with open(sc, encoding="utf-8") as f:
            sidecar = json.load(f)
    return rows, rejected, n_header, sidecar


def read_form_a(path):
    """-> (rxs, rejected). rxs = [{'rx_id','date','items':[...]}]; rejected = [(line_no, reason)]."""
    rxs, rejected, seen = [], [], set()
    with open(path, encoding="utf-8-sig") as f:
        for i, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except ValueError:
                rejected.append((i, "invalid json"))
                continue
            reason = None
            if not isinstance(o, dict):
                reason = "not an object"
            elif not isinstance(o.get("rx_id"), str) or not o["rx_id"]:
                reason = "rx_id missing"
            elif o["rx_id"] in seen:
                reason = "duplicate rx_id"
            elif not isinstance(o.get("date"), str) or len(o["date"]) != 10:
                reason = "date missing or not YYYY-MM-DD"
            elif not isinstance(o.get("items"), list) or not o["items"]:
                reason = "items missing or empty"
            elif not all(isinstance(it, dict) and isinstance(it.get("text"), str) and it["text"].strip() for it in o["items"]):
                reason = "item without text"
            if reason:
                rejected.append((i, reason))
                continue
            seen.add(o["rx_id"])
            rxs.append({"rx_id": o["rx_id"], "date": o["date"], "items": o["items"]})
    return rxs, rejected


def read_form_c(path):
    """Form C: TSV ref_grade, item_a, item_b, n. -> (rows, rejected line numbers)."""
    from .core import RANK
    rows, rejected, ix = [], [], None
    with open(path, encoding="utf-8-sig", newline="") as f:
        for i, line in enumerate(f, start=1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            rec = line.split("\t")
            if ix is None:
                h = [c.strip().lower() for c in rec]
                try:
                    ix = [h.index(k) for k in ("ref_grade", "item_a", "item_b", "n")]
                except ValueError:
                    raise InputError("Form C header must have ref_grade, item_a, item_b, n")
                continue
            try:
                g, a, b, n = (rec[k].strip() for k in ix)
                n = int(n)
                if g.lower() not in RANK or not a or not b or n < 0:
                    raise ValueError
            except (ValueError, IndexError):
                rejected.append(i)
                continue
            rows.append({"line": i, "ref_grade": g.lower(), "item_a": a, "item_b": b, "n": n})
    return rows, rejected
