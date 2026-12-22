import sys,os
sys.path.insert(0,'/home/eta/wt/ddi-704-r1'); os.chdir('/home/eta/wt/ddi-704-r1')
open("/proc/self/oom_score_adj","w").write("800")
from api.lib import open_checker
import resolver.core as RC
C=open_checker(os.environ["DDI_TABLE_DIR"]); R=C.service.resolver
for t in [l.strip() for l in open('.bc/fix23/unmarked.txt') if l.strip()]:
    line=RC.N.fold(t); mols=R._dr_exact_mols(line); rec,_=R._drc_file.match(" ".join(RC._PACK_SIZE.sub(" ",line).split()))
    why=[]
    if not rec.get("exact_key"): why.append("4 (shortened key)")
    if rec["product_form"].lower() not in RC._DR_SKIN_FORMS: why.append("1 form="+rec["product_form"])
    am=[(c["name"][:20],c["amount_value"],c["amount_unit"]) for c in rec["constituents"] if c["amount_value"] is not None and "%" not in (c["amount_unit"] or "") and "/" not in (c["amount_unit"] or "")]
    if am: why.append("2 absolute %s"%am)
    for m in mols:
        cs=R.atc.get(m,())
        if any(c.startswith(RC._DR_NOT_SKIN_ATC) for c in cs): why.append("3 %s %s"%(R.names[m],[c for c in cs if c.startswith(RC._DR_NOT_SKIN_ATC)][:2]))
        elif any(c.startswith("A01") for c in cs) and not any(c.startswith("D") for c in cs): why.append("3 dental-only %s"%R.names[m])
    print(t,"|",rec["product_form"],"|","; ".join(why))
