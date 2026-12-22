import json, collections
def rd(p): return {r["t"]: r for r in map(json.loads, open(p))}
B, N = rd("/home/eta/dev/tmp/oref/base.jsonl"), rd("/home/eta/dev/tmp/oref23/new23.jsonl")
K = ("st", "form", "route", "fs", "ing", "err")
ch = [t for t in N if t in B and any(B[t].get(k) != N[t].get(k) for k in K)]
print("lines", len(N), "both", len(set(B) & set(N)), "changed", len(ch))
by = collections.Counter((N[t]["src"], "spray" if "spray" in t.lower() else "gel" if "gel" in t.lower() else "other") for t in ch)
print("by src/word", dict(by))
real = [t for t in ch if N[t]["src"] != "built"]
print("changed real", len(real), "built", len(ch) - len(real))
print("changed and NOT gated:", [t for t in ch if not N[t].get("gated")])
print("gated lines total", sum(1 for r in N.values() if r.get("gated")))
kinds = collections.Counter((B[t]["st"], B[t]["route"], B[t]["form"] if B[t]["form"] in ("spray", "gel") else "x", "->", N[t]["st"], N[t]["route"], N[t]["form"]) for t in ch)
for k, v in kinds.most_common(): print(v, k)
other = [t for t in ch if B[t]["ing"] != N[t]["ing"] or B[t]["st"] != N[t]["st"]]
print("ingredient/status changes:", other[:20])
with open("/home/eta/wt/ddi-704-r1/.bc/fix23/changed23.txt", "w") as f:
    for t in sorted(ch): f.write(t + "\n")
