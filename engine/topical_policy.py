"""Topical / local-product policy (Veda upgrade data, approved 14 Dec 2026). Used by engine.core.Engine.check."""
import re

from . import grading as G


def _tp():
    return G.policy()["topical"]


def sets(engine):
    s = getattr(engine, "_grading_topical", None)
    if s is None:
        nm = G.names(engine)
        tp = _tp()
        rc = tp["reclassify_systemic"]
        s = {
            "excipient": nm.many(tp["excipients"]),
            "allow": {k: nm.many(v) for k, v in tp["allowlist"].items()},
            "transdermal": nm.many(rc["transdermal_drugs"]),
            "rectal": nm.many(rc["rectal_drugs"]),
            "nasal": nm.many(rc["nasal_drugs"]),
            "oromucosal": nm.many(rc["oromucosal_drugs"]),
            "lx": [],
        }
        for lid, d in tp["lx_members"].items():
            s["lx"].append((lid, frozenset(d["kinds"]), nm.many(d["local"]), nm.many(d["partners"]) | nm.atc(d.get("partner_atc")),
                            d.get("display_grade"), d.get("condition")))
        engine._grading_topical = s
    return s


def actives(engine, ings):
    """Ingredients that decide the local rule: excipients and ingredients with no ATC code are left out."""
    if not G.on("topical_active_ingredients_only"):
        return list(ings)
    s = sets(engine)
    return [m for m in ings if m not in s["excipient"] and engine.mol_atc.get(m)]


def allowlisted(engine, mol, kind):
    return G.on("topical_active_ingredients_only") and mol in sets(engine)["allow"].get(kind, frozenset())


def _words(texts):
    return " ".join(str(x) for x in texts if x).lower()


def reclassified_systemic(engine, kind, ings, texts, route):
    """True when the line is a systemic-by-design product of a listed drug (transdermal, rectal, nasal-systemic,
    sublingual/buccal, oromucosal miconazole): never local."""
    if not G.on("topical_reclassify_systemic"):
        return False
    s = sets(engine)
    rc = _tp()["reclassify_systemic"]
    t = _words(list(texts) + [route])
    ms = set(ings)

    def has(ws):
        return any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t) for w in ws)
    if has(rc["transdermal_words"]) and ms & s["transdermal"]:
        return True
    if has(rc["rectal_words"]) and ms & s["rectal"]:
        return True
    if kind == "nose" and ms & s["nasal"]:
        return True
    if has(rc["sublingual_words"]):
        return True
    if kind == "mouth_throat" and ms & s["oromucosal"]:
        return True
    return False


def lx_rule(engine, kind, local_mol, partner_mol):
    """The local-product exception that keeps this pair, or None. -> (id, display_grade)."""
    if not G.on("topical_local_exceptions"):
        return None
    for lid, kinds, local, partners, disp, cond in sets(engine)["lx"]:
        if cond:
            continue
        if kind in kinds and local_mol in local and partner_mol in partners:
            return lid, disp
    return None
