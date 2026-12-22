"""usage: enum.py <repo> <pop.txt> <out.jsonl> [--build-pop]
Resolves each line of pop.txt with the resolver of <repo>; writes one JSON per line."""
import sys, os, json, time, sqlite3
repo, pop, out = [os.path.abspath(x) if i else x for i, x in enumerate(sys.argv[1:4])]
sys.path.insert(0, repo); os.chdir(repo)
from pathlib import Path
from resolver.core import load, _LOCAL_WORDS, _SKIN_LINE_WORDS
import resolver.core as RC
open("/proc/self/oom_score_adj", "w").write("800")
t0 = time.time()
from api.lib import open_checker
C = open_checker(os.environ["OREF_TABLE"])
R = C.service.resolver
R.warm()
GATE = {"g": None}
import inspect
if "gated" in inspect.signature(R._skin_brand).parameters:
    _sb = R._skin_brand
    def _wrap(text, r, gated=False):
        if gated: GATE["g"] = True
        return _sb(text, r, gated)
    R._skin_brand = _wrap
print("loaded", round(time.time() - t0), "s", file=sys.stderr)
if "--build-pop" in sys.argv:
    W = set(_SKIN_LINE_WORDS)
    def skin(s):
        return bool(set(RC.N.light(RC.N.fold(s)).split()) & W)
    src = {}
    def add(s, tag):
        s = " ".join((s or "").split())
        if s and skin(s):
            src.setdefault(s, tag)
    for k in R._bkey: add(k, "bkey")
    for it in R.item_code.values(): add(it.text, "item")
    db = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.environ["DDI_DR_CONSTITUENTS"], uri=True)
    for (n,) in db.execute("select name from product"): add(n, "dr")
    real = len(src)
    # constructed: every brand key + spray / gel (the gate's own population)
    for k in set(R._bkey):
        if not skin(k):
            for w in ("gel", "spray"):
                src.setdefault(k + " " + w, "built")
    with open(pop, "w") as f:
        for s, t in sorted(src.items()):
            f.write(t + "\t" + s + "\n")
    print("pop real", real, "total", len(src), file=sys.stderr)
lines = [l.rstrip("\n").split("\t", 1) for l in open(pop)]
n = 0
with open(out, "w") as f:
    for tag, s in lines:
        try:
            GATE["g"] = None
            r = R.resolve(s)
            rec = {"t": s, "src": tag, "st": r.get("status"), "form": r.get("form"), "route": r.get("route"), "fs": r.get("form_source"),
                   "gated": GATE["g"], "ing": sorted((i.get("name"), i.get("match")) for i in r.get("ingredients") or [])}
        except Exception as e:
            rec = {"t": s, "src": tag, "err": repr(e)}
        f.write(json.dumps(rec, sort_keys=True) + "\n")
        n += 1
        if n % 20000 == 0:
            print(n, round(time.time() - t0), "s", file=sys.stderr, flush=True)
print("done", n, round(time.time() - t0), "s", file=sys.stderr)
