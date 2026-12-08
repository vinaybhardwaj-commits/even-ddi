"""Salts and esters of a V6 key moiety.

A resolver molecule whose name is a V6 key plus salt, ester or hydrate words ("lithium carbonate", "dabigatran etexilate") reaches the rows of the moiety
key. The reading is by name only and is the same one the build uses to write out/salt_map.csv. A molecule that is itself a key is never mapped, and a
row that names a salt or product is still read for that product only."""
import re

ANIONS = {
    "hydrochloride", "dihydrochloride", "hcl", "hydrobromide", "hydroiodide", "sulfate", "sulphate", "bisulfate", "phosphate", "diphosphate", "citrate",
    "tartrate", "bitartrate", "succinate", "fumarate", "maleate", "mesylate", "mesilate", "besylate", "besilate", "tosylate", "acetate", "carbonate",
    "bicarbonate", "lactate", "gluconate", "nitrate", "oxalate", "malate", "pamoate", "napsylate", "edisylate", "estolate", "stearate", "palmitate",
    "propionate", "valerate", "cypionate", "enanthate", "decanoate", "undecanoate", "benzoate", "hydrate", "monohydrate", "dihydrate", "trihydrate",
    "anhydrous", "bromide", "chloride", "iodide", "oxide", "hydroxide", "orotate", "aspartate", "glycinate", "tromethamine", "hemihydrate",
    "sesquihydrate", "ethylsuccinate", "dipropionate", "hemifumarate", "mononitrate", "dinitrate", "lysine", "arginine", "trometamol", "xinafoate",
    "furoate", "pivalate", "caproate", "sodium", "potassium", "calcium", "magnesium", "zinc", "aluminium", "aluminum", "lithium", "meglumine",
    "cation", "olamine", "diethylamine", "dimeglumine", "disodium", "dipotassium", "hemisulfate", "sulfite", "fosfate", "monophosphate"}
ESTERS = {"lauroxil", "dicaprylate", "etexilate", "medoxomil", "proxetil", "axetil", "pivoxil", "mofetil", "disoproxil", "dipivoxil", "cilexetil", "hexetil", "marboxil",
          "axetil", "dimesylate", "tetrahydrate", "acetonide", "hexacetonide", "dibutyrate", "butyrate", "buteprate", "probutate", "aceponate"}
FORMS = {"prolonged", "delayed", "extended", "release", "modified", "sustained", "retard", "slow", "controlled"}
CATIONS_ONLY = {"sodium", "potassium", "calcium", "magnesium", "zinc", "aluminium", "aluminum"}
# distinct drugs that only share a stem with a key: never read as a salt of it
NOT_SALTS = {"isosorbide dinitrate", "isosorbide mononitrate", "isosorbide dicaprylate"}
SALT_WORDS = ANIONS | ESTERS | FORMS
# a few forms that are one word and the same active moiety
SYNONYMS = {"valproate": "valproic acid", "sodium valproate": "valproic acid", "divalproex": "valproic acid", "divalproex sodium": "valproic acid",
            "valproate sodium": "valproic acid", "levothyroxine sodium": "levothyroxine", "liothyronine sodium": "liothyronine"}


def moiety(name, keys):
    """-> (key, reason) when name is a salt, ester or hydrate of a key, else None. keys: the set of V6 key names (lower case)."""
    n = " ".join((name or "").lower().replace("-", " ").replace(",", " ").split())
    if not n or n in NOT_SALTS:
        return None
    if n in SYNONYMS and SYNONYMS[n] in keys:
        return SYNONYMS[n], "same active moiety written as %s" % n
    toks = n.split()
    lo, hi = 0, len(toks)
    while hi - lo > 1 and toks[hi - 1] in SALT_WORDS:
        hi -= 1
    while hi - lo > 1 and toks[lo] in SALT_WORDS and " ".join(toks[lo + 1:hi]) not in ():
        # a cation written first ("sodium valproate") is a salt word only when what is left is a key
        if " ".join(toks[lo + 1:hi]) in keys or " ".join(toks[lo + 1:hi]) in SYNONYMS:
            lo += 1
        else:
            break
    rest = " ".join(toks[lo:hi])
    if rest in SYNONYMS and SYNONYMS[rest] in keys:
        rest = SYNONYMS[rest]
    if rest != n and rest in keys and len(rest) >= 3 and rest not in CATIONS_ONLY:
        words = [t for t in toks if t not in rest.split()]
        kind = "ester" if any(t in ESTERS for t in words) else ("formulation word" if all(t in FORMS for t in words) else "salt or hydrate")
        return rest, "%s of %s (%s)" % (kind, rest, " ".join(words))
    return None


def v6_keys(d):
    """Every molecule name the V6 data rows are keyed by (lower case)."""
    k = set()
    for sec in ("exposure", "role", "renal", "hepatic", "pregnancy", "lactation", "acb", "qt"):
        k |= {x.lower() for x in (d.get(sec) or {})}
    for key in d.get("pgx_rules") or {}:
        k.add(key.split("|", 1)[1].lower())
    for rows in (d.get("exposure") or {}).values():
        for r in rows:
            k.add((r.get("victim") or "").lower())
            k |= {x.lower() for x in r.get("names") or []}
    for b in d.get("beers") or []:
        for m in b.get("members") or []:
            k.add((m.get("mol") or "").lower())
    for c, ms in (d.get("classes") or {}).items():
        k |= {x.lower() for x in ms}
    T = d.get("timing") or {}
    for r in T.get("washout") or []:
        k.add(r["a"].lower())
        k.add(r["b"].lower())
    for sec in ("persistence", "induction", "half_life"):
        k |= {x.lower() for x in (T.get(sec) or {})}
    for st in (d.get("stack_rules") or {}).values() if isinstance(d.get("stack_rules"), dict) else []:
        pass
    k.discard("")
    return k
