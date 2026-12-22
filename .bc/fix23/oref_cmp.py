import json, re, collections
def ld(p):
    out = {}
    for r in map(json.loads, open(p)):
        al = set()
        for g, k in r.get("alerts", []):
            m = re.search(r'"alert_id": "([^"]+)"', k)
            al.add((g, m.group(1) if m else k[:80]))
        out[(r["t"], r["p"])] = (al, r)
    return out
B, N = ld("/home/eta/dev/tmp/oref/ab_base.jsonl"), ld("/home/eta/dev/tmp/oref/ab_new.jsonl")
diff = [(k, B[k][0] - N[k][0], N[k][0] - B[k][0]) for k in N if k in B and B[k][0] != N[k][0]]
print("cases", len(N), "differ", len(diff), "lines", len({k[0] for k, *_ in diff}))
added = [d for d in diff if d[2]]
print("cases with an alert ADDED or regraded up:", len(added))
for (t, p), rem, add in sorted(diff):
    print("%-28s | %-26s | removed %s | added %s | ing %s" % (t, p, sorted(g for g, _ in rem), sorted(g for g, _ in add), N[(t, p)][1].get("ing")))
