"""Independent model of the V1 local-form rule. Written ONLY from decision text, never from engine code:

 (1) the signed local-form decision, item a (the rule, "whole and final"): an item is silenced as local only when its local kind is KNOWN and
     "(2) EVERY ingredient of the item is in the ATC local set for that kind, with the systemic subgroups removed (R01B, D01B, oral forms of D01AC and the like)".
 (2) finding F1 (the systemic-use ATC list, which the decision calls "the systemic subgroups"):
     D05B, D10B, D11AH05, D11AH07, D11AH08, D11AH10, S01EC01, S01EC05, S01LA01, G02AB, G02CB, G02CX02; "plus R01B and D01B always removed".

The per-kind ATC prefix sets are the "ATC local set for that kind" that item (2) refers to but does not enumerate. They are taken from the engine's written
decision (quoted in LOCAL_ATC below), which is documentation of the signed rule, not engine code. The nose/mouth
"systemic group" logic of that decision is NOT modelled: the engine does not contain it. Where this model and the engine disagree the cell is a
finding for the engine, not a reason to change this file. "Oral forms of D01AC" cannot be decided from an ATC code
and is not modelled (no molecule data carries the form).

T2 only asks about molecules that no local_form_exceptions rule names (named molecules are decided by the signed exception, not by ATC)."""

LOCAL_ATC = {"skin": ("D", "M02A"), "eye": ("S01", "S03"), "ear": ("S02", "S03"), "vaginal": ("G01", "G02"), "wound": ("D",),
             "nose": ("R01A", "D06", "D08", "S01A", "S02A", "S03A", "B05XA03", "B05CB01"),
             "mouth_throat": ("A01", "R02", "A07AA", "A07AC", "D01AA", "D06", "D08", "N01B")}
SYSTEMIC_USE_SUBGROUPS = ("R01B", "D01B", "D05B", "D10B", "D11AH05", "D11AH07", "D11AH08", "D11AH10", "S01EC01", "S01EC05", "S01LA01",
                          "G02AB", "G02CB", "G02CX02")


class Rule:
    """local(kind, mol): True iff the molecule is in the ATC local set of the kind (any of its codes) and has NO code in a systemic-use subgroup."""
    def __init__(self, table):
        self.names = table.names
        self.atc = {int(r["mol_id"]): [c for c in (r.get("atc_codes") or "").split(";") if c] for r in table.molecules}

    def local(self, kind, mol):
        codes = self.atc.get(mol, ())
        if any(c.startswith(SYSTEMIC_USE_SUBGROUPS) for c in codes):
            return False
        return any(c.startswith(LOCAL_ATC[kind]) for c in codes)


# ---------------------------------------------------------------------------------------------------------------------------------------------
# OPTIONAL, SEPARATE (lead decision logged for V): the engine's extra nose/mouth_throat "systemic group" rule, cited from
# docs/product/engine-notes.md lines 99 and 116 (documentation, not engine code): on a nose or mouth_throat line a molecule with ANY code in a systemic group
# (A other than A01/A07AA/A07AC, B01, C other than C05A, H, J, L, M01, N other than N01B, P, R03, R06, V03) is not locally acting. 089a does not contain it.
# It is NEVER used to make the 089a model above agree with the engine. It is used for (1) the over-alert EXPLANATION column (model says local, engine alerts,
# and this rule says why), and (2) two separate properties in T2 that exist so a silently dropped documented alert, or a wholesale systemic reading, is still caught.
DOC_SYSTEMIC_GROUPS = ("A", "B01", "C", "H", "J", "L", "M01", "N", "P", "R03", "R06", "V03")
DOC_SYSTEMIC_EXEMPT = ("A01", "A07AA", "A07AC", "C05A", "N01B")


def documented_systemic(rule, kind, mol):
    """-> the first systemic-group ATC code that the engine-notes rule would use to alert this molecule on a nose/mouth_throat line, else None."""
    if kind not in ("nose", "mouth_throat"):
        return None
    for c in rule.atc.get(mol, ()):
        if c.startswith(DOC_SYSTEMIC_GROUPS) and not c.startswith(DOC_SYSTEMIC_EXEMPT):
            return c
    return None
