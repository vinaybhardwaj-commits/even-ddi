# live-week check: code + text, HEAD :18410 vs 7.0.2 :18411. usage live15.py lines.jsonl out.json
import json,sys,concurrent.futures as cf
sys.path.insert(0,"/tmp/r4")
from q13 import ask
RN={"vitamin K2":"vitamin K","vitamin MK7":"vitamin K","vitamin B6":"pyridoxine","fish oils":"omega-3 fatty acids","D-biotin":"biotin","Korean ginseng root extract":"ginseng preparation"}
def summ(o):
    if o.get("not_medicine"): return ("notmed",frozenset())
    ings=frozenset(RN.get(i["name"],i["name"]) for r in o.get("resolved") or [] for i in r.get("ingredients",[]))
    if not ings: return ("unread",ings)
    return ("partly" if o.get("unresolved") else "read",ings)
rank={"unread":0,"notmed":0,"partly":1,"read":2}
items=[json.loads(l) for l in open(sys.argv[1])]
def one(l):
    it={"text":l["text"]}
    if l.get("uid"): it["uid"]=l["uid"]
    return l,summ(ask("18410",it)),summ(ask("18411",it))
bad=[]
with cf.ThreadPoolExecutor(6) as ex:
    for l,h,o in ex.map(one,items):
        if rank[h[0]]<rank[o[0]] or (o[1]-h[1]): bad.append({"uid":l.get("uid"),"text":l["text"],"uses":l.get("uses"),"head":[h[0],sorted(h[1])],"v702":[o[0],sorted(o[1])],"lost":sorted(o[1]-h[1])})
json.dump(bad,open(sys.argv[2],"w"))
print("lines",len(items),"read-less",len(bad))
for b in bad: print(b["text"][:50],"|",b["head"][0],b["v702"][0],b["lost"][:4])
