#!/usr/bin/env python3
"""build_drindex.py: build ddi-drindex-<hash8>.sqlite (+ .sha256 sidecar) for one DR pack, at pack-build time.

Usage: python3 -I build_drindex.py OUT_DIR   (env DDI_DR_PACK, DDI_DR_CONTENT_SHA256; the table/V4/V5/V6 packs as for the server: --table etc.)
Boots the same objects the server boots, builds the monograph state once, and writes it (no fuzzy index).
"""
import argparse, hashlib, json, os, pickle, sqlite3, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--table", required=True, help="table pack path")
    ap.add_argument("--v4"), ap.add_argument("--v5"), ap.add_argument("--v6")
    ap.add_argument("--dr", required=True)
    a = ap.parse_args()
    from api import serve, dridx
    from api.monograph import Monograph
    import engine, resolver
    t0 = time.time()
    tdir, info = serve.open_table(a.table, None, None, True)
    v4, v5, v6 = serve.open_v4(a.v4, None, True), serve.open_v5(a.v5, None, True), serve.open_v6(a.v6, None, True)
    dr = serve.open_dr(a.dr, None, True)
    r, e = resolver.load(tdir), engine.load(tdir)
    m = Monograph(dr, r, e, v4, v5, v6, say=lambda s: print(s, flush=True))
    state = pickle.dumps(m.export_state(), protocol=4)
    st_sha = hashlib.sha256(state).hexdigest()
    rows = []
    dg = hashlib.sha256()
    for r_ in rows:
        dg.update(repr(r_).encode())
    ident = hashlib.sha256(("%s|%s|%s|%s" % (dr.content_sha256, m.fingerprint(), st_sha, dg.hexdigest())).encode()).hexdigest()
    hash8 = ident[:8]
    os.makedirs(a.out_dir, exist_ok=True)
    final = os.path.join(a.out_dir, "ddi-drindex-%s.sqlite" % hash8)
    tmp = final + ".tmp"
    for p in (tmp, final):
        if os.path.exists(p):
            os.chmod(p, 0o644); os.remove(p)
    db = sqlite3.connect(tmp)
    db.execute("PRAGMA journal_mode=OFF"); db.execute("PRAGMA synchronous=OFF")
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("CREATE TABLE state (part INTEGER PRIMARY KEY, data BLOB NOT NULL)")
    CH = 1 << 26
    db.executemany("INSERT INTO state VALUES (?,?)", ((i, state[o:o + CH]) for i, o in enumerate(range(0, len(state), CH))))
    meta = {"format": "ddidrindex-1", "hash8": hash8, "ident_sha256": ident, "dr_content_sha256": dr.content_sha256, "state_sha256": st_sha,
            "checker_fingerprint": m.fingerprint(), "table_id": str(e.table_id), "n_entries": str(len(m.e_name))}
    db.executemany("INSERT INTO meta VALUES (?,?)", sorted(meta.items()))
    db.commit(); db.execute("VACUUM"); db.close()
    os.replace(tmp, final); os.chmod(final, 0o444)
    fs = dridx.sha256_file(final)
    with open(final + ".sha256", "w", newline="\n") as f:
        f.write("file_sha256 %s\ndr_content_sha256 %s\nident_sha256 %s\n" % (fs, dr.content_sha256, ident))
    print(json.dumps({"index": final, "file_sha256": fs, "size": os.path.getsize(final), "state_bytes": len(state), "seconds": round(time.time() - t0, 1)}, indent=1))


if __name__ == "__main__":
    main()
