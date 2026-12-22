"""usage: oref_ab.py <repo> <lines.txt> <out.jsonl>: each line x each partner through the checker; alerts per case."""
import sys, os, json, time
repo, lines, out = sys.argv[1:4]
sys.path.insert(0, repo); os.chdir(repo)
open("/proc/self/oom_score_adj", "w").write("800")
from api.lib import open_checker
C = open_checker(os.environ["OREF_TABLE"])
P = [l.strip() for l in open(os.environ.get("OREF_PARTNERS", "/home/eta/dev/tmp/oref/partners.txt")) if l.strip()]
L = [l.rstrip("\n") for l in open(lines) if l.strip()]
t0 = time.time()
with open(out, "w") as f:
    for t in L:
        for p in P:
            try:
                o = C.check({"items": [{"text": t, "line_id": "L0"}, {"text": p, "line_id": "L1"}]})
                l0 = o["resolved"][0]
                al = sorted({(a.get("grade"), " + ".join(sorted(str(x) for x in (a.get("pair") or a.get("molecules") or a.get("names") or [])))
                              or json.dumps(a, sort_keys=True)[:200]) for a in o.get("alerts", [])})
                rec = {"t": t, "p": p, "route": l0.get("route"), "form": l0.get("form"), "st": l0.get("status"),
                       "ing": sorted(i.get("name") for i in l0.get("ingredients") or []), "alerts": al}
            except Exception as e:
                rec = {"t": t, "p": p, "err": repr(e)}
            f.write(json.dumps(rec) + "\n")
print("done", len(L) * len(P), round(time.time() - t0), "s", file=sys.stderr)
