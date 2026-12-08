"""The V6 layer: patient- and dose-aware checks (exposure, patient, stacks, pharmacogenomics, timing).

Deterministic: every item comes from a row of the V6 data pack and keeps that row's source url, quote and evidence
level. A rule whose input is missing returns the inputs it needs, never silence. The layer is advisory, and it never
changes an alert or a grade of the interaction table; where it meets a table alert on the same pair it shows one row
with the higher grade and both sources.
"""
import json
import re
from datetime import date, datetime, timezone

from . import dosing

GRADES = ("contraindicated", "major", "moderate", "minor")
RANK = {g: i for i, g in enumerate(GRADES)}
ADVISORY = ("Advisory only: these checks support, and do not replace, the judgement of the prescriber and the "
            "pharmacist. Each item carries the wording and the source it comes from.")
LIMITS = [
    "V6.0 does not compute an exposure change (no AUC band or fold change). The exposure section shows label statements: "
    "rows checked independently against the label carry their action and grade; rows that check did not confirm are mechanism only "
    "(review, grade at most minor); rows that were not individually checked (dose changes, monitoring) are capped at moderate; "
    "pharmacology-only rows are review only. A row with a condition (kidney or liver function, metabolizer status, dose, "
    "combination) applies only when the condition is met; when the input is missing the item is a review item that names it "
    "and carries no grade of its own (a table alert on the same pair is shown beside it as base_alert). "
    "In every section, a contraindicated, major, avoid or not-recommended output is given only for a statement that an independent check "
    "confirmed against the source for that exact row; any other statement is shown for review with its quote, at most minor.",
    "A row applies only to the route and the product it was read for: a row written from a systemic label gives nothing for a line read as skin, "
    "eye, ear, nose, inhaled, vaginal, mouth or local rectal, and a row read for one salt or product (an ester, a radiolabelled or colloidal form, a "
    "co-formulation) gives nothing for another. A condition written in a row (indication, formulation, route) that the request cannot decide gives a "
    "review item that names it, never a grade.",
    "The AGS Beers anticholinergic table (Table 7) is not included.",
    "The Tisdale QTc risk score was validated in a cardiac intensive care population only; it is a monitoring score "
    "and its grade is capped at moderate.",
    "Warfarin dosing by genotype (CYP2C9, VKORC1, CYP4F2) is not included.",
    "Outcome learning is not included.",
]
BASAL_INSULINS = ("insulin glargine", "insulin detemir", "insulin degludec", "insulin isophane", "insulin nph", "nph insulin", "insulin human isophane")
MAOI_PSY = ("phenelzine", "tranylcypromine", "isocarboxazid", "selegiline", "moclobemide")
LOOP_DIURETICS = ("furosemide", "torsemide", "torasemide", "bumetanide", "ethacrynic acid")
STRENGTH_IDX = {"strong": 0, "moderate": 1, "weak": 2}
AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|mcg|microgram|micrograms|ug|g|gm)\b", re.I)
FREQ = (("qid", 4), ("four times", 4), ("q6h", 4), ("q4h", 6), ("tid", 3), ("three times", 3), ("q8h", 3),
        ("bid", 2), ("twice", 2), ("q12h", 2), ("every 12", 2), ("every 8", 3), ("every 6", 4), ("q24h", 1),
        ("once", 1), ("daily", 1), ("qd", 1), ("od", 1), ("nocte", 1), ("at night", 1), ("every day", 1),
        ("weekly", 1 / 7.0), ("once a week", 1 / 7.0))
EXPOSURE_MAX = 400
PREVIEW_VERSION = "6.0.0-preview.1"
# sections that are off in the preview
PREVIEW_OFF = {"pgx": "Pharmacogenomics", "dose": "Dose-based checking", "timing": "Timing and washout checking"}
TIMING_NEEDS = ("timing", "order of starting", "time on ")
PREVIEW_LABEL = "For testing, not for patient care."
PREVIEW_LIMITS = [
    "Preview: " + PREVIEW_LABEL + " Show this label on every screen that shows V6 output.",
    "Preview version %s: pharmacogenomics (genotypes and HLA), every row that needs a dose, a daily dose or a frequency to apply, and timing and "
    "washout items are not checked. When a request asks for them (genotypes or HLA sent, or a medicine that has such a row) the answer carries one "
    "note for the section and no item or grade comes from it." % PREVIEW_VERSION,
    "Preview: salt names such as lithium carbonate and dabigatran etexilate may not reach the V6 rows.",
    "Preview: patients under 18 are not validated.",
    "Preview: a row is off, with one note and no item, when ANY of its text fields (action, condition, quote, cond, context) holds a number with a "
    "dose unit (mg, mcg, g, IU, units, mL, MBq, mg per kg, mg per m2), a fraction or proportion of a dose (half, one-half, halve, one-third, quarter, one-sixth, %, "
    "x-fold) or the words dose, dosage, dosing, high-dose, low-dose, maximum or 'do not exceed'. This holds in every table (kidney, liver, pregnancy, "
    "breastfeeding label, LactMed, QT, Beers, exposure, stacks). It over-suppresses on purpose: contraindication and avoid rows whose label sentence merely "
    "mentions a dose or a percentage are off too (for example the metformin kidney rows, the maraviroc with ketoconazole row, the clopidogrel with "
    "omeprazole row). The table alert stays. Real items are lost; a leak is not accepted.",
    "Preview: a medicine can land on another one: 'nitrogen, liquid' gets the mineral oil Beers row, cefoxitin injection gets the cefepime "
    "kidney row, and palopegteriparatide gets the teriparatide LactMed row.",
    "Preview: lines the resolver does not read get no V6 check: 'fentanyl patch 25 mcg', 'Sprix nasal spray', 'DT', 'MD tab', 'oral strip'.",
    "Preview: valproate in pregnancy for epilepsy gives only 'read the label', and gives no pregnancy item when sex is missing"
    ".",
    "Preview: five opioid pregnancy rows scoped to prolonged use grade moderate with no need listed.",
    "Preview: a context field of the wrong JSON type refuses the whole request with HTTP 400, as v5.0.1 does. Unreadable text in a "
    "field is handled by notes.",
    "Preview: a line is systemic only when its route field and form words are on the systemic canon (oral, PO, by mouth, tablet, capsule, syrup, "
    "suspension, sachet, granules, IV, IM, SC, injection, infusion, sublingual, buccal, transdermal patch, rectal, and the oral forms the resolver knows), or "
    "when the route is empty and the form is systemic. Any other non-empty route value (after folding case, accents and full-width letters, splitting on all "
    "punctuation and removing frequency and quantity words) gives the review item 'check route: <value>' and the line is never graded; this includes nasal, "
    "enema, epidural, irrigation, intravesical and intravitreal values, and values the service has never seen, so some valid but unusual routes (ng, tube, "
    "iv push) ask. A route field that holds only a frequency word names no route (a bare OD is asked: it may be the right eye).",
    "Preview: a context or item key the service does not read is named in a note and not used. The aliases pregnancy, is_pregnant, breast_feeding, "
    "nursing, egfr_ml_min, creatinine_clearance, childpugh, age and gestational_age_weeks (read as a trimester) are read, with a note. age_months and dob "
    "are not read.",
    "Preview: a hepatic row filed as avoid that carries dose targets gives no item and no dose note at its class (tofacitinib, Child-Pugh A and B). "
    "doxepin is not read by the resolver.",
    "Preview: with a V6 pack loaded, engine_version reads 6.0.0-preview.1 even when options.v6 is absent; options.v6 false gives 200 where v5.0.1 gives 400 "
    "(open for a decision). A brand name alone for an eye or ear drop (Acular) with no route, form word or percentage strength is graded as "
    "systemic; age_years sent as text is not read.",
    "Preview: age_months and dob are not read as an age; send age_years.",
]


def _cut(t, n):
    """t cut at a word boundary to about n characters (no trailing full stop)."""
    t = " ".join((t or "").split())
    if len(t) <= n:
        return t.rstrip(".")
    return t[:n].rsplit(" ", 1)[0].rstrip(".,;:") + " ..."


def _g_cap(g, top):
    """The grade g, but no more severe than top."""
    if g is None:
        return None
    return top if RANK[g] < RANK[top] else g


def _g_max(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return a if RANK[a] <= RANK[b] else b


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if x == x and abs(x) < 1e9 else None


def _to_mg(amount, unit):
    u = unit.lower()
    return amount / 1000.0 if u in ("mcg", "microgram", "micrograms", "ug") else amount * 1000.0 if u in ("g", "gm") else amount


def parse_dose(item):
    """-> {"dose_mg": per administration or None, "per_day_mg": or None, "doses_per_day": or None}."""
    dose_mg = per_day = None
    freq_n = None
    text = " ".join(str(item.get(k) or "") for k in ("dose", "frequency")).lower()
    m = AMOUNT.search(text)
    if m:
        dose_mg = _to_mg(float(m.group(1)), m.group(2))
    for key, n in FREQ:
        if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", text):
            freq_n = n
            break
    if item.get("daily_dose") is not None and item.get("dose_unit") in ("mg", "microgram"):
        per_day = item["daily_dose"] / (1000.0 if item["dose_unit"] == "microgram" else 1.0)
    elif dose_mg is not None and freq_n is not None:
        per_day = dose_mg * freq_n
    elif dose_mg is not None and re.search(r"/\s*day|per day|a day", text):
        per_day = dose_mg
    return {"dose_mg": dose_mg, "per_day_mg": per_day, "doses_per_day": freq_n}


def _date(v):
    if isinstance(v, str) and len(v) >= 10:
        try:
            return date(int(v[:4]), int(v[5:7]), int(v[8:10]))
        except ValueError:
            return None
    return None


def src(row, **extra):
    d = {"source_url": row.get("source_url", ""), "quote": row.get("quote", ""),
         "evidence_level": row.get("evidence_level", ""), "fetched": row.get("fetched", "")}
    d.update(extra)
    return d


def item(section, drugs, grade, action, why, row=None, needs=(), **extra):
    d = {"section": section, "drugs": list(drugs), "grade": grade, "action": action, "why": why,
         "needs": sorted(set(needs))}
    if row is not None:
        d.update(src(row))
        if row.get("cv") is not None:
            d["independent_check"] = row["cv"]
        if row.get("route") is not None:
            d["row_route"] = list(row["route"])
        if row.get("rid") is not None or row.get("row") is not None:
            d["rows_used"] = [{"row": row.get("rid") if row.get("rid") is not None else "exposure:%s" % row.get("row"),
                               "verdict": row.get("cv", row.get("verdict"))}]
    d.update(extra)
    return d


def crit_gate(grade, row):
    """A grade outside the exposure rows: contraindicated or major only when an independent check agreed with this exact row
    (cv == "agreed"). A row that was checked and not agreed, or that has no verdict, is review at most minor.
    -> (grade, capped)."""
    cv = row.get("cv")
    if cv == "agreed":
        return grade, False
    if cv is not None:
        return (grade if grade in (None, "minor") else "minor"), grade in ("contraindicated", "major", "moderate")
    if grade in ("contraindicated", "major"):
        return "minor", True
    return grade, False


def _unch(why):
    return why.rstrip(". ") + "." + UNCHECKED


UNCHECKED = " This statement was not confirmed by an independent check against the source, so it is shown for review and not graded."


BAD_ACT = re.compile(r"\b(contraindicated|avoid|not recommended|do not (use|start|prescribe|give|take|co-?administer)|should not)\b", re.I)
PRODRUG_ENZ = {"clopidogrel": ("CYP2C19",), "codeine": ("CYP2D6",), "tramadol": ("CYP2D6",), "tamoxifen": ("CYP2D6",),
               "prasugrel": ("CYP3A", "CYP2B6")}
LOCAL_WORDS = re.compile(r"ophthalm|\beye\b|eyedrop|ocular|restasis|ikervis|cequa|topical|intravitreal|\bcream\b|\bointment\b|\bgel\b|vaginal|otic|\bear\b", re.I)

# ---- route of a line. A V6 row written from a systemic label applies only to a line whose route or form is systemic
# (oral, IV, IM, SC, sublingual, buccal, transdermal patch, systemic rectal). A line read as skin, eye, ear, nose, inhaled, vaginal,
# mouth paint or local rectal is local; its kind names the route a row must carry (row["route"]) to apply to it.
ROUTE_WORDS = (
    ("eye", r"ophthalm|\bophth\b|\bopthalm|\beyes?\b|eye ?drops?|eye ?oint|eye ?gel|\bocular|intravitreal|intraocular|conjunctiv|\bopht\b|\be/d\b|\bgtts?\b|\bo\.?u\.?\b"),
    ("ear", r"\botic\b|\bears?\b|ear ?drops?|auricular"),
    ("nose", r"\bnasal|intranasal|\bnose\b|nasal ?(spray|drops?)"),
    ("inhaled", r"inhal|nebuli[sz]|respules?|\brespir|aerosol|\binhaler|\bpuffers?\b|\bmdi\b|\bdpi\b|turbuhaler|accuhaler|evohaler|rotacaps?|"
                r"respimat|handihaler|breezhaler|\bpmdi\b|\bnebs?\b|\binh\b|\bresp\b"),
    ("vaginal", r"vagin|pessar|\bpv\b|\bp\.v\b|\bper vag|\bvag\b|\bvag ?(tab|cream|gel|insert|supp)"),
    ("mouth", r"mouth ?(wash|paint|gel|rinse|spray)|\bgargle|oromucosal|oropharyngeal|\boral (gel|paste|paint|rinse)|dental (gel|paste)|gum (gel|paint)|"
              r"teething|\bpaint\b|\bbuccal (gel|paste)"),
    ("rectal", r"\benema|rectal (foam|cream|ointment|gel)|\bhaemorrhoid|\bhemorrhoid|\bproct"),
    ("skin", r"\btopical|\bcutaneous|\bdermal\b|\bskin\b|\bcreams?\b|\boint(ment)?\b|\bointments?\b|\blotions?\b|shampoo|\bemulgel|"
             r"\bgels?\b|\bfoams?\b|\bpaste\b|\bliniment|\bscalp|\bwash\b|\bemollient|\bexternal\b|\bspray\b|\bpowder\b|"
             r"\bcrm\b|\boint\b|\bdusting|\bsoap\b|\bcleanser\b|\bscrub\b|\bsunscreen|\bsun ?block|\bspf\b|\bserum\b|\bshaving\b|\broll[- ]?on\b|\bbath\b|\bbar\b|\bpaint\b"),
)
ROUTE_RX = tuple((k, re.compile(v, re.I)) for k, v in ROUTE_WORDS)
SYSTEMIC_ROUTE = re.compile(r"\b(oral(ly)?|po|by mouth|iv|i\.v\.|intravenous|im|i\.m\.|intramuscular|sc|s\.c\.|subcut\w*|sublingual|sl|buccal|"
                            r"transdermal|parenteral|injection|infusion|suppositor\w*|systemic|tablets?|capsules?|syrup|elixir)\b", re.I)
LOCAL_PATCH_MOLS = ("lidocaine", "diclofenac", "capsaicin", "ketoprofen", "methyl salicylate", "menthol", "flurbiprofen", "loxoprofen", "felbinac",
                    "etofenamate", "salicylic acid", "lignocaine")
TOPICAL_SPRAY_MOLS = LOCAL_PATCH_MOLS + ("ketoconazole", "clotrimazole", "miconazole", "terbinafine", "econazole", "luliconazole", "nystatin", "betamethasone",
                                         "clobetasol", "mometasone", "benzocaine", "minoxidil", "povidone", "silver sulfadiazine", "cyclobenzaprine",
                                         "linseed oil", "zinc oxide", "tolnaftate", "amorolfine", "sertaconazole")
SYSTEMIC_GEL_MOLS = ("testosterone", "estradiol", "progesterone", "nicotine", "fentanyl", "rotigotine", "nitroglycerin", "glyceryl trinitrate",
                     "buprenorphine", "oxybutynin", "clonidine", "granisetron", "selegiline", "rivastigmine", "scopolamine", "methylphenidate")
ROUTE_CANON = {"ophthalmic": "eye", "eye": "eye", "intraocular": "eye", "intravitreal": "eye", "otic": "ear", "ear": "ear", "auricular": "ear",
               "nasal": "nose", "intranasal": "nose", "nose": "nose", "inhalation": "inhaled", "inhaled": "inhaled", "respiratory": "inhaled",
               "nebulised": "inhaled", "nebulized": "inhaled", "vaginal": "vaginal", "intravaginal": "vaginal", "topical": "skin", "cutaneous": "skin",
               "skin": "skin", "external": "skin", "dermal": "skin", "mouthwash": "mouth", "oromucosal": "mouth", "oropharyngeal": "mouth"}
LOCAL_KINDS = ("eye", "ear", "nose", "inhaled", "vaginal", "mouth", "rectal", "skin")
# the words and abbreviations of the route field, read as the form words are read (Indian prescription shapes included).
# A whole route-field value (punctuation and case ignored) that names a local route; checked in this order.
ROUTE_FIELD_LOCAL = (
    ("eye", r"ophthalm\w*|opthalm\w*|opthal\w*|eyes?|(both|left|right|each|the) eyes?|o\.?u\.?|ocular|intra-?ocular|intra-?vitreal|eye ?drops?|eye ?oint\w*|"
            r"e/?d|gtts?|conjunctival|periocular|subconjunctival"),
    ("ear", r"otic|ears?|(both|left|right) ears?|auricular|ear ?drops?|a\.?u\.?|intra-?aural"),
    ("nose", r"nasal|intra-?nasal|nose|nasal (spray|drops?)|per nasal|p/?n|nasally"),
    ("inhaled", r"inh|inhal\w*|inhalation|inhaled|resp|respiratory|nebuli[sz]\w*|neb|nebs|puffs?|mdi|dpi|aerosol|rotacaps?|respules?|by inhalation|per inhalation"),
    ("vaginal", r"pv|p\.?v\.?|p/v|vag|vaginal\w*|per ?vaginal(ly)?|per vagina|intra-?vaginal|pessary|intra ?vaginal"),
    ("mouth", r"mouthwash|mouth ?(wash|paint|rinse|gel)|oromucosal|oropharyngeal|gargle|gum ?paint|gingival|dental|oral (gel|paste|paint|rinse)"),
    ("skin", r"topical\w*|cutaneous|skin|external\w*|dermal|(local|loc|topical) ?(application|appl\w*|use)|local|locally|"
             r"externally|on skin|scalp|spray|dusting powder|powder|cream|oint\w*|lotion|gel"),
)
ROUTE_FIELD_LOCAL = tuple((k, re.compile(r"(?:" + v + r")", re.I)) for k, v in ROUTE_FIELD_LOCAL)
ROUTE_FIELD_SYSTEMIC = re.compile(r"(oral(ly)?|p\.?o\.?|per ?os|by mouth|iv|i\.v\.|intravenous\w*|im|i\.m\.|intramuscular\w*|sc|s\.c\.|subcut\w*|sublingual|sl|"
                                  r"buccal|transdermal|parenteral|enteral|systemic|injection|infusion|inj|tab|tablets?|caps?|capsules?)", re.I)
# systemic-by-design nasal and inhaled products : their label rows are about the systemic exposure
SYSTEMIC_NASAL_MOLS = ("fentanyl", "midazolam", "ketorolac", "sumatriptan", "zolmitriptan", "desmopressin", "butorphanol", "naloxone", "nalmefene",
                       "diazepam", "glucagon", "esketamine", "dihydroergotamine", "calcitonin", "cyanocobalamin", "testosterone", "estradiol",
                       "oxytocin")
SYSTEMIC_INHALED_MOLS = ("insulin", "loxapine", "nicotine", "treprostinil", "levodopa", "mannitol", "zanamivir", "amikacin", "tobramycin", "colistimethate")
# note: zanamivir/amikacin/tobramycin/colistimethate/mannitol/treprostinil inhaled act locally or are given for lung disease; they stay local.
SYSTEMIC_INHALED_MOLS = ("insulin", "loxapine", "nicotine", "levodopa")
ROUTE_NOTE = "the route field and the form words of this line disagree ({a} against {b}); the line was read as systemic, which checks more"


# a route-field value that looks local but names no one local route (Indian eye/ear abbreviations, TOP, L/A, "ext. use", "to affected
# area", intravag, LA alone): the line is not graded and not dropped; the item is "review, needs route".
ROUTE_ASK = re.compile(r"in|i\.?/?n\.?|o\.?s\.?|a\.?d\.?|a\.?s\.?|rt\.? ?eye|ophth\.?|inst(il|\.)\w*( in)?( the)? (eyes?|ears?)|[bler]\.? ?/? ?\.?e\.?|top\.?|tp|l\.? ?/? ?\.?a\.?|ext\.?( use| appl\w*)?|(for )?ext(ernal)? use|(to|on|over) (the )?affected( area| part| site| skin)?|"
                       r"affected (area|part|site|skin)|intra-?vag\w*|ivag|i/vag|vag\.?|local\.? ?(use)?|loc\.? ?(use|appl\w*)?|appl(y|ication)|apply (locally|to)\b.*", re.I)
ROUTE_LOOKS_LOCAL = re.compile(r"\b(eye|eyes|ear|ears|nose|nostril|nasal|vagin\w*|vag|rect\w*|skin|topic\w*|ext\w*|affected|area|apply|appl\w*|local\w*|"
                               r"derm\w*|scalp|gargle|wash|drops?|spray|inhal\w*|puffs?|neb\w*|patch|cream|oint\w*|gel|lotion|pessar\w*|"
                               r"supp\w*|mouth|oral gel|lips?|gums?|throat|ocul\w*|aur\w*)\b", re.I)


# the route field is read by its words. Frequency, quantity and timing words are stripped first (BD, TDS, HS, SOS, "1 drop", "at night",
# numbers); then every remaining token is matched against the local, the ask and the systemic sets, so "TOP BD" reads as "TOP".
ROUTE_FREQ_PHRASES = re.compile(r"\b(as|when|if) (needed|directed|required|necessary|advised)\b|\bas per (physician|doctor|advice|instructions?)\b|\bat (night|bed ?time)\b|"
                                r"\b(once|twice|thrice|\d+ times?|one|two|three|four) (a |per |every |each )?(day|daily|week|weekly|night|hour)\b|"
                                r"\b(after|before|with|between) (food|meals?|water|breakfast|lunch|dinner)\b|\bempty stomach\b|\bevery \d+ ?(h|hrs?|hours?|days?|weeks?)\b", re.I)
ROUTE_QTY = re.compile(r"(?<![a-z\d])\d+(\.\d+)?\s*(drops?|puffs?|sprays?|applications?|applns?|ml|mg|mcg|g|units?|times?|x|cm|%|inch|fingertips?)(?![a-z])", re.I)
ROUTE_FREQ_TOK = re.compile(r"(bd|bid|bds|tds|tid|qid|qds|qd|od|hs|sos|prn|stat|nocte|mane|om|daily|once|twice|thrice|weekly|hourly|hrly|night|morning|evening|bedtime|"
                            r"times?|day|days|x|q\d+h|\d+x|x\d+|\d+(\.\d+)?|[0-9]+(-[0-9]+)+|pc|ac|hr|hrs|hours?|dose|doses|single|extra|needed|directed|required)")
ROUTE_STOP = {"of", "the", "to", "for", "and", "in", "on", "only", "per", "by", "use", "at", "a", "an", "with", "or", "left", "right", "both", "bilateral", "each",
              "upper", "lower", "into", "over", "via", "route", "side", "area", "part", "site", "being", "is", "from", "-", "?"}
# local words that name no one local kind: the line is "ask" (review, needs route), never graded and never dropped
ROUTE_ASK_TOK = re.compile(r"(ea|e/a|b/l|conj|ivt|ungt|ung|crm|intra(articular|lesional|uterine|vesical|thecal|dermal|aural|peritoneal|pleural|cavernosal|synovial|oral)|"
                           r"articular|lesional|uterine|vesical|bladder|urethra\w*|periurethral|perianal|anal|perineal|piles|haemorrhoids?|hemorrhoids?|wound|wounds|"
                           r"dressing|nail|nails|paint|soak|soaks|app|appln|applic\w*|apply|applied|massage|rub|burns?|face|knee|back|lips?|feet|foot|hands?|limb|joint|"
                           r"ulcers?|lesions?|sole|mucosa\w*|bath|compress|plaster|dental|gum|gums|teeth|tooth|oc|oculus|dexter|sinister|sac|lid|eyelids?|eyelid|"
                           r"vulva\w*|vulval|ocular|spacer|rota|rotahaler|spray|sprays|puff|puffs|drop|drops|gtt|gtts|each|lotion|shampoo|liniment|tape|film|strip|"
                           r"locally|locale?|topic|topically|externally|externa\w*|surface|cutaneous|subcut\w*local|infiltrat\w*|block|nerve)", re.I)
ROUTE_SYS_TOK = re.compile(r"(oral(ly)?|p\.?o\.?|po|swallow\w*|iv|i\.v\.|intravenous\w*|im|i\.m\.|intramuscular\w*|sc|s\.c\.|sq|subcut\w*|sublingual|sl|"
                           r"buccal|transdermal|parenteral|enteral|systemic|injection|inj|infusion|tab|tabs|tablets?|caps?|capsules?|ng|ngt|peg|tube|ryles|g-?tube|"
                           r"ij|id|ia|im/iv|iv/im)", re.I)


def _route_clean(r):
    """The route-field value with frequency, quantity and timing words removed: a list of tokens (dots and case ignored)."""
    r = re.sub(r"\s+", " ", r.lower())
    r = ROUTE_FREQ_PHRASES.sub(" ", r)
    r = ROUTE_QTY.sub(" ", r)
    r = re.sub(r"\bintra[- ]?(\w+)", r"intra\1", r)
    r = re.sub(r"\bper[- ](urethra|vaginum|vagina|rectum|nasal|oral|os)\b", r"per \1", r)
    toks = []
    for t in re.split(r"[\s,;+&()_:]+|(?<=[a-z])-(?=[a-z])|(?<=[a-z])-|-(?=[a-z])", r):
        t = t.strip(" .?!'\"")
        if not t:
            continue
        t2 = t.replace(".", "")
        parts = [t2] if t2 else []
        if "/" in t2 and not _route_known(t2):
            segs, parts, i = [x for x in t2.split("/") if x], [], 0
            while i < len(segs):  # the longest run of segments that names a route by itself (e/d/bd -> e/d, bd)
                for j in range(min(len(segs), i + 3), i, -1):
                    if j == i + 1 or _route_known("/".join(segs[i:j])):
                        parts.append("/".join(segs[i:j]))
                        i = j
                        break
        for x in parts:
            x = x.strip(".")
            if not x or ROUTE_FREQ_TOK.fullmatch(x):
                continue
            toks.append(x)
    return toks


def _route_known(t):
    """A whole token that names a route by itself (b/e, e/a, p/n, p/v ...), so it is not cut at its slash."""
    return bool(ROUTE_ASK.fullmatch(t) or ROUTE_ASK_TOK.fullmatch(t) or ROUTE_SYS_TOK.fullmatch(t) or ROUTE_FIELD_SYSTEMIC.fullmatch(t) or
                any(rx.fullmatch(t) for _, rx in ROUTE_FIELD_LOCAL))


def _route_field_kind(r):
    """-> (kind | None | "systemic", ...): a route-field value read to its local kind, "systemic", "ask", or None when it is not read."""
    r = re.sub(r"[\s.]+$", "", re.sub(r"^[\s.]+", "", r.lower()))
    r = re.sub(r"\s+", " ", r)
    if not r:
        return None
    if r in ROUTE_CANON:
        return ROUTE_CANON[r]
    if r in ("rectal", "per rectal", "per rectum", "rectum", "pr", "p/r", "p.r", "p.r.", "per r", "supp", "suppository", "rectally"):
        return "rectal"
    if ROUTE_ASK.fullmatch(r):
        return "ask"
    if ROUTE_FIELD_SYSTEMIC.fullmatch(r):
        return "systemic"
    for kind, rx in ROUTE_FIELD_LOCAL:
        if rx.fullmatch(r):
            return kind
    toks = _route_clean(r)
    if not toks:
        # only frequency, quantity or timing words: the field names no route, except a quantity of drops, puffs, sprays or applications,
        # which is a quantity of a local or inhaled product
        return "ask" if re.search(r"\d\s*(drops?|puffs?|sprays?|applications?|applns?|fingertips?)\b", r) else None
    joined = " ".join(toks)
    if joined != r:  # the stripped value may be a whole value of its own ("top", "b/e", "per os", "oral")
        if joined in ROUTE_CANON:
            return ROUTE_CANON[joined]
        if joined in ("per rectal", "per rectum", "pr", "p/r", "pr", "supp", "rectally", "rectal", "rectum", "suppository"):
            return "rectal"
        if ROUTE_ASK.fullmatch(joined):
            return "ask"
        if ROUTE_FIELD_SYSTEMIC.fullmatch(joined):
            return "systemic"
        for kind, rx in ROUTE_FIELD_LOCAL:
            if rx.fullmatch(joined):
                return kind
    kinds, ask, sysm, unk = set(), False, False, False
    for w in toks:
        if w in ROUTE_STOP:
            continue
        if w == "per" or w == "p":
            continue
        if ROUTE_SYS_TOK.fullmatch(w) or ROUTE_FIELD_SYSTEMIC.fullmatch(w):
            sysm = True
            continue
        if w in ("pr", "supp", "rectal", "rectally", "rectum", "suppository"):
            kinds.add("rectal")
            continue
        if ROUTE_ASK.fullmatch(w) or ROUTE_ASK_TOK.fullmatch(w) or ROUTE_LOOKS_LOCAL.fullmatch(w):
            hit = next((k for k, rx in ROUTE_FIELD_LOCAL if rx.fullmatch(w)), None)
            if hit is not None and not ROUTE_ASK.fullmatch(w) and not ROUTE_ASK_TOK.fullmatch(w):
                kinds.add(hit)
            else:
                ask = True
            continue
        hit = next((k for k, rx in ROUTE_FIELD_LOCAL if rx.fullmatch(w)), None)
        if hit is not None:
            kinds.add(hit)
        elif ROUTE_LOOKS_LOCAL.search(w):
            ask = True
        else:
            unk = True
    if ask:
        return "ask"
    if kinds and (sysm or unk):
        return "ask"  # a local word beside a systemic word or a word that is not read: not decided, never graded as systemic
    if len(kinds) == 1:
        return kinds.pop()
    if len(kinds) > 1:
        return "skin" if "skin" in kinds else sorted(kinds)[0]
    if sysm:
        return "systemic"
    return None


# default-deny. A route field is systemic only when every word of it is on the systemic canon; any other non-empty value
# gives "review: check route <value>" (never graded, never dropped). The local-word lists above only word the note.
ROUTE_CANON_SYS = frozenset((
    "oral orally po tablet tablets tab tabs capsule capsules cap caps syrup syrups suspension suspensions susp sachet sachets granule granules "
    "iv intravenous intravenously im intramuscular intramuscularly sc sq subcut subcutaneous subcutaneously injection injections inj infusion infusions "
    "sublingual sl buccal transdermal chewable chewables odt dt dispersible orodispersible softgel softgels gelcap gelcaps caplet caplets elixir syp syr "
    "linctus wafer wafers parenteral injectable enteral").split())
ROUTE_GLUE = frozenset("by via route the and or with only as a an of".split())


def _route_fold(r):
    """Case, accents, full-width letters folded; dotted single-letter abbreviations joined (p.o. -> po); p/o, s/c, i/m, i/v joined."""
    import unicodedata
    r = unicodedata.normalize("NFKC", str(r))
    r = "".join(c for c in unicodedata.normalize("NFKD", r) if not unicodedata.combining(c)).casefold()
    r = re.sub(r"(?<![a-z])([a-z])\.(?=[a-z](?![a-z]))", r"\1", r)
    r = re.sub(r"(?<![a-z])([a-z])\s?/\s?([a-z])(?![a-z])", lambda m: m.group(1) + m.group(2) if m.group(1) + m.group(2) in ("po", "sc", "im", "iv", "sl", "sq") else m.group(0), r)
    return r


def _route_words(r):
    """The words of a route-field value, after folding, splitting on all punctuation and stripping frequency and quantity words."""
    r = _route_fold(r)
    r = ROUTE_FREQ_PHRASES.sub(" ", r)
    r = ROUTE_QTY.sub(" ", r)
    return [w for w in re.split(r"[^a-z0-9]+", r) if w and not ROUTE_FREQ_TOK.fullmatch(w)]


def _route_is_canon_systemic(r):
    """True when the route field has at least one word and every word is on the systemic canon (or is a joining word)."""
    ws = _route_words(r)
    if not ws:
        return False
    seen = False
    for i, w in enumerate(ws):
        prev = ws[i - 1] if i else ""
        if w in ROUTE_CANON_SYS:
            seen = True
        elif w in ROUTE_GLUE:
            continue
        elif w == "mouth" and prev in ("by", "per"):
            seen = True
        elif w == "os" and prev == "per":
            seen = True
        elif w == "per" or (w == "patch" and "transdermal" in ws):
            continue
        else:
            return False
    return seen



def route_kind(texts, route=None, names=(), note=None, sysloc=None, ronly=None):
    """-> None when the line is read as systemic (or nothing in it says otherwise), else the local kind: eye, ear, nose, inhaled, vaginal,
    mouth, rectal or skin. The line is local only when the route field and the form words do not disagree: a local route field with a
    systemic form word (tablet, capsule, injection, oral ...), or a local form word with a systemic route field, reads the line as systemic
    (the safer reading) and adds a note to `note` (a list). A route field that is not read gives the form words alone."""
    r = (route or "").strip().lower()
    t = " ".join(str(x or "") for x in texts).lower()
    mols = " ".join(names).lower()
    fk = _form_kind(t, mols)
    rk = None
    if r:  # default-deny
        if _route_is_canon_systemic(r):
            rk = "systemic"
        elif _route_words(r):
            rk = _route_field_kind(r)
            if rk in (None, "systemic"):
                rk = "ask"
        elif ROUTE_QTY.search(_route_fold(r)) or re.search(r"\d\s*(drops?|puffs?|sprays?|applications?|applns?|fingertips?)", _route_fold(r)):
            rk = "ask"  # a quantity of drops, puffs, sprays or a measure is a quantity of a local or inhaled product, not a frequency
        elif "od" in re.split(r"[^a-z0-9]+", _route_fold(r)) and not _systemic_form(t):
            rk = "ask"  # a bare OD may be oculus dexter (right eye)
        elif not re.search(r"[a-z0-9]", _route_fold(r)):
            rk = "ask"  # a value of punctuation or symbols only is not empty and names no route
    kind = None
    if rk is None:
        kind = fk
        if fk is None and not _systemic_form(t):
            m_ = re.search(r"\d\s*%(\s*(w/v|w/w|v/v))?|\b(w/v|w/w|v/v)\b", t)
            if m_ and not (r and _route_is_canon_systemic(r)):  # a percentage strength with no systemic form and no route is a solution, drops or a cream
                kind = "ask"
                if ronly is not None:
                    ronly.append("strength " + m_.group(0).strip())
    elif rk == "systemic":
        kind = None
        if fk is not None:  # canon route and local form words: not both on the systemic canon
            kind = "ask"
            if note is not None:
                note.append(ROUTE_NOTE.format(a="route " + r, b="form " + fk))
            if ronly is not None:
                ronly.append(route.strip())
    elif rk == "rectal":
        # a rectal route value is not on the systemic canon this service reads: check route, never graded as systemic (rectal rows still apply
        # when the form words say rectal)
        kind = "rectal" if (fk == "rectal" or re.search(r"enema|foam|cream|ointment|gel", t)) else "ask"
        if ronly is not None:
            ronly.append(route.strip())
    elif rk == "ask":
        kind = fk if fk is not None else "ask"
        if ronly is not None:
            ronly.append(route.strip())
    else:
        kind = rk
        if fk is None and _systemic_form(t):
            kind = "ask"  # a local route field and systemic form words disagree: not graded as systemic, checked
            if note is not None:
                note.append(ROUTE_NOTE.format(a="route " + r, b="form systemic"))
        if ronly is not None:
            ronly.append(route.strip())  # the route field alone made this line local or unread
        if kind in ("nose", "inhaled") and any(x in mols for x in (SYSTEMIC_NASAL_MOLS if kind == "nose" else SYSTEMIC_INHALED_MOLS)):
            kind = "ask"  # a nasal or inhaled route value is "check route", also for products that are systemic by design
    if kind in ("nose", "inhaled") and rk is None:
        sysm = SYSTEMIC_NASAL_MOLS if kind == "nose" else SYSTEMIC_INHALED_MOLS
        if any(x in mols for x in sysm):
            if sysloc is not None:
                sysloc.append(kind)  # a systemic line given by a nasal or inhaled product: rows naming that route fit it too
            return None
    return kind


SYS_FORM_WORDS = re.compile(r"\b(tablets?|tabs?|capsules?|caps|caplets?|sachets?|granules?|chewables?|chew|lozenges?|pastilles?|soln|solutions?|odt|dt|"
                            r"dispersible|orodispersible|mouth[- ]dissolving|wafers?|softgels?|gelcaps?|syp|syr|linctus|injection|inj|infusion|syrup|oral(ly)?|po|"
                            r"iv|im|sc|intravenous|intramuscular|subcutaneous|sublingual|suspension|susp|elixir|ampoule|vial|transdermal)\b", re.I)


def _systemic_form(t):
    return bool(SYS_FORM_WORDS.search(t))


def _form_kind(t, mols):
    """The local kind the form words of a line name (None: systemic or nothing local)."""
    for kind, rx in ROUTE_RX[:-1]:
        if rx.search(t):
            return kind
    if re.search(r"\btransdermal\b|\bpatch(es)?\b|\bplasters?\b", t):
        if re.search(r"transdermal", t):
            return None
        if any(x in mols for x in LOCAL_PATCH_MOLS):
            return "skin"
        return None
    if ROUTE_RX[-1][1].search(t):
        if SYSTEMIC_ROUTE.search(t) and not re.search(r"\b(cream|ointment|lotion|gel|foam|paste|topical|shampoo|external)\b", t):
            return None
        if re.search(r"\b(gel|foam|paste)\b", t) and not re.search(r"\b(cream|ointment|lotion|topical|shampoo|external)\b", t) and \
                any(x in mols for x in SYSTEMIC_GEL_MOLS):
            return None
        if re.search(r"\b(spray|powder)\b", t) and not re.search(r"\b(topical|skin|cutaneous|external|dusting|dermal|cream|ointment|lotion)\b", t):
            # a bare spray or powder is local when a molecule of the product is one that is made as a skin spray or dusting powder
            return "skin" if any(x in mols for x in TOPICAL_SPRAY_MOLS) else None
        return "skin"
    return None


def _norm_key(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def is_agreed(it):
    """True when the output joins to a row that an independent check agreed with (exposure verdict agreed, or independent_check agreed)."""
    ru = it.get("rows_used") or []
    if any(u.get("verdict") not in ("agreed", None) for u in ru):
        return False  # every row the item rests on must be agreed, not only the section flag
    if it.get("basis") == "verified exposure row":
        return it.get("verdict") == "agreed"
    return it.get("independent_check") == "agreed"


def universal(it):
    """The one output rule: a contraindicated, major, avoid or not-recommended output needs an agreed row. Anything else is action
    review, grade at most minor, with its quote. -> True when the item was lowered (a backstop: the sections apply the rule first)."""
    high = it.get("grade") in ("contraindicated", "major")
    bad = bool(BAD_ACT.search(it.get("action") or ""))
    if not (high or bad) or is_agreed(it):
        return False
    if it.get("grade") is not None:
        it["grade"] = "minor"
    it["action"] = "review"
    if UNCHECKED.strip() not in (it.get("why") or ""):
        it["why"] = _unch(it.get("why") or "")
    it["lowered_by_rule"] = True
    return True


def _uniq(meds):
    """One medicine per molecule and route kind (the same molecule on two lines gives one item per rule, never two)."""
    seen, out = set(), []
    for m in meds:
        k = (m["name"], m.get("lk"))
        if k not in seen:
            seen.add(k)
            out.append(m)
    return out


def not_loaded():
    return {"status": "not_loaded", "note": "This service was started without the V6 data pack; nothing was checked."}


CTX_ALIASES = (("age", "age_years"), ("gender", "sex"), ("is_pregnant", "pregnant"), ("pregnancy", "pregnant"), ("currently_pregnant", "pregnant"), ("breast_feeding", "breastfeeding"),
               ("nursing", "breastfeeding"), ("is_breastfeeding", "breastfeeding"), ("is_lactating", "lactating"), ("egfr_ml_min", "egfr"),
               ("creatinine_clearance", "crcl"), ("crcl_ml_min", "crcl"), ("childpugh", "child_pugh"), ("child_pugh_score", "child_pugh"))
CTX_FACTS = (("pregnant", ("pregnant", "is_pregnant", "pregnancy", "currently_pregnant")),
             ("breastfeeding", ("breastfeeding", "lactating", "breast_feeding", "nursing", "is_breastfeeding", "is_lactating")),
             ("age_years", ("age_years", "age")), ("sex", ("sex", "gender")), ("egfr", ("egfr", "egfr_ml_min")),
             ("crcl", ("crcl", "creatinine_clearance", "crcl_ml_min")),
             ("child_pugh", ("child_pugh", "childpugh", "child_pugh_score", "child_pugh_class")),
             ("trimester", ("trimester", "pregnancy_trimester", "gestational_age_weeks")))
CTX_KNOWN = frozenset(tuple(dosing._KNOWN) + tuple(dosing._KNOWN_LAYERS) + ("magnesium_mmol_l", "inr", "bilirubin_mg_dl", "albumin_g_dl", "pregnant", "lactating",
                      "breastfeeding", "trimester", "pregnancy_trimester", "genotypes", "hla", "as_of", "child_pugh_class", "gestational_age_weeks"))
# the keys of one item that the engine reads (api.core._ITEM_KEYS and the v4 line facts)
ITEM_KNOWN = frozenset(("line_id", "text", "code", "form", "route", "dose", "status", "start", "stop", "generic_name", "brand_name", "prn", "release",
                        "daily_dose", "dose_unit"))


_NURSE = r"(?:nurs\w*|breast[\s-]?feed\w*|breast[\s-]?fed|lactati\w*|breast[\s-]?milk\s+feed\w*)"
# an instruction or statement to stop or avoid nursing / breastfeeding
STOP_NURSE_PATTERNS = (
    # "nursing should be discontinued", "breastfeeding must be stopped", "lactation should be avoided"
    _NURSE + r"\b[^.;]{0,60}?\b(?:should|must|ought to|needs? to|has to|have to)\b[^.;]{0,20}?\b(?:be\s+)?(?:discontinu\w*|stopp?(?:ed)?\b|cease\w*|avoid\w*|interrupt\w*|withh\w*|suspend\w*)",
    # "discontinue nursing", "stop breastfeeding", "avoid breastfeeding", "interrupt breastfeeding"
    r"\b(?:discontinu(?:e|ing)|stop(?:ping)?|cease|ceasing|avoid(?:ing)?|interrupt(?:ing)?|withh?old(?:ing)?|suspend(?:ing)?|abstain\w*|refrain\w*)\s+(?:from\s+|the\s+)?(?:\w+\s+){0,2}?" + _NURSE,
    # "should not nurse", "do not breastfeed", "not to breastfeed", "must not breast-feed", "women should not nurse", "advise ... not to breastfeed"
    r"\b(?:do not|don't|should not|shouldn't|must not|mustn't|not to|never|cannot|can not|may not|are not to|is not to)\s+(?:(?!appear|seem|pose|affect|cause|require|need|necessarily|expected|likely|considered|be (?:a|an|considered|discouraged)|reason)\w+\s+){0,4}?" + _NURSE,
    # "not be given to nursing mothers", "not be used in breastfeeding women", "contraindicated in nursing"
    r"\bnot\s+be\s+(?:given|used|administered|taken|prescribed|recommended)\b[^.;]{0,40}?\b" + _NURSE,
    r"\bcontraindicat\w*\b[^.;]{0,60}?\b" + _NURSE, _NURSE + r"\b[^.;]{0,60}?\bcontraindicat\w*",
    # "breastfeeding is not recommended", "use is not recommended in nursing mothers", "advise against breastfeeding"
    r"\bnot\s+(?:recommended|advised|advisable|advocated|encouraged|appropriate|permitted|allowed)\b[^.;]{0,50}?\b" + _NURSE,
    _NURSE + r"\b[^.;]{0,40}?\b(?:is|are|be|was)\s+not\s+(?:recommended|advised|advisable|advocated|permitted|allowed)",
    r"\b(?:advis\w*|recommend\w*|counsel\w*|caution\w*|warn\w*)\s+against\b[^.;]{0,40}?\b" + _NURSE,
    r"\bunsafe\b[^.;]{0,30}?\b" + _NURSE, r"\binadvisable\b[^.;]{0,40}?\b" + _NURSE,
)
STOP_NURSE_RX = tuple(re.compile(p, re.I) for p in STOP_NURSE_PATTERNS)
# wording that makes a match a statement that nursing may go on, a past event, a study design or only a decision to be made
STOP_NURSE_NEG = re.compile(r"not (?:be |a |an )?(?:reason|necessary|needed|required|indicated|discouraged|contraindicated)|no need (?:to|for)|need not|does not need|do not need|"
                    r"should not be discouraged|not (?:be )?discouraged|without (?:stopping|interrupting|discontinu\w*)|not (?:to )?(?:interrupt|discontinue|stop)\b|"
                    r"(?:temporarily|permanently)? ?(?:or permanently )?discontinued (?:breast|nurs)\w*\s+\d|who (?:temporarily|permanently)|\bwhether (?:to |or not to )?(?:discontinu\w*|stop|continue)|"
                    r"decision (?:should|must|needs to) be made|have not been conducted|has not been (?:studied|established)|although|\bhowever\b[^.;]{0,40}\bacceptable|"
                    r"some experts|some sources|acceptable (?:during|in|for) (?:breast|nurs)|probably acceptable|generally (?:considered )?acceptable|"
                    r"not expected to (?:cause|require)|no special precautions|not necessarily|not be a contraindication|may not affect|no (?:reason|contraindication)|"
                    r"(?:does|do) not (?:appear|seem|affect|require|recommend|need)|not a contraindication|not contraindicat\w+|no known reason|does not recommend against|"
                    r"if the infant|if an infant|until the (?:cause|infant)|\bif (?:liver|rash)\b", re.I)

def _nurse_sentences(q):
    return [s for s in re.split(r"(?<=[.;!?])\s+(?=[A-Z\[(])", q or "") if s.strip()]

def stop_nursing_sentences(q):
    """-> the sentences of q that tell the reader to stop or avoid nursing (not negated, not a past event or a decision to be made)."""
    out = []
    for s in _nurse_sentences(q):
        if any(rx.search(s) for rx in STOP_NURSE_RX) and not STOP_NURSE_NEG.search(s):
            out.append(s.strip())
    return out


def _key_label(k):
    k = re.sub(r"[^\w.\- ]", "?", str(k))
    return k[:40] + ("..." if len(k) > 40 else "")


class Layer:
    def __init__(self, data):
        self.d = data
        self.table_id = data["table_id"]
        self.content_sha256 = data["content_sha256"]
        self.classes = data["classes"]
        self._wash = {}
        for r in (data.get("timing") or {}).get("washout", []):
            self._wash.setdefault((r["a"], r["b"]), []).append(r)
        self._init_off(data)
        self.class_of = {}
        for c, ms in self.classes.items():
            for m in ms:
                self.class_of.setdefault(m, set()).add(c)

    # ------------------------------------------------------------------ preview: sections that are off
    # a row whose action depends on a dose, a phenotype or a timing phase is off, whichever table it sits in.
    DOSE_TXT = re.compile(r"\b(do not|should not|must not|not to|never|cannot|can not|not be) ?(exceed|go above|be (higher|more|greater))|\bexceed|"
                          r"\bnot (more|higher|greater|above) than\b|\bno more than\b|\bnot above\b|\bmax(imum|\.)? (dose|daily|of|total)|"
                          r"\blimit(ed)? (the )?(dose|dosage|to \d)|\bdepends? (up)?on (the )?dos|\bdose[- ]depend|\bdepending on (the )?dos|"
                          r"\bdoses? (higher|greater|above|over) than", re.I)
    DOSE_COND = re.compile(r"\d\s*(mg|mcg|µg|ug|g|mg/kg|mg/m)\b(?! AUC)|\bexceed|\bmaximum\b|\bnot above\b|\bdose[- ]depend|\bdepends? (up)?on (the )?dos|"
                           r"(?<!not )(reduce|lower|decrease|increase|adjust)\w* (the |\w+ )?dos", re.I)
    DOSE_MG = re.compile(r"\d\s*(mg|mcg|µg)\b(?! AUC)", re.I)
    DOSE_NUM = re.compile(r"^\s*(max|limit|not more|no more|up to|<=|≤)", re.I)
    CTX_OFF = re.compile(r"\bdos(e|age|ing)\b|\bmg\b|\bmcg\b|\bphase\b|phenotype|metaboli[sz]er|genotype|\bCYP\w+ (status|activity)|\btiming\b|"
                         r"order of starting|\btime on\b|steady[- ]state|half-li|\b(first|prior|previous) \d+|\b\d+ (to \d+ )?(days?|weeks?|hours?)\b|"
                         r"\bchronic(ally)?\b|long-term|\bstart(ed|ing)\b|\bstop(ped)? (the )?\w+ \d|treatment history|treatment-(naive|experienced)|"
                         r"\bweigh|\bkg\b", re.I)

    # a quote conditioned on dose, and a dose, frequency or interval target, are dose rows in every table
    HIGH_DOSE = re.compile(r"\bhigh[- ]dos|\blow[- ]dos|\bcontinuous high|\bdose[- ]depend|\bdose[- ]related|\bdosage[- ]depend|\bdose[- ]response|"
                           r"\bmaximum (dos|daily)|\bmax\.? dos|\bdosages? (above|over|higher|greater)", re.I)
    FREQ_TGT = re.compile(r"\b(once|twice|thrice|one|two|three|four|[1-4]) (times? )?(a |per |every |each )?(day|daily|week|weekly)\b|\bonce[- ]daily|\btwice[- ]daily|"
                          r"\bevery \d+(\.\d+)?(\s*(to|-|–)\s*\d+)?\s*(h|hr|hrs|hours?|days?|weeks?)\b|\bq ?\d+(\s*-\s*\d+)? ?h\b|\b(bid|tid|qid|b\.i\.d)\b|"
                          r"\bdos(e|ing|age) (interval|frequency)|\binterval|\bfrequency\b|\bonce a\b|\bevery other day", re.I)
    TARGET_TXT = re.compile(r"\bmax(imum)?\b|\blimit|\bexceed|\bstart(ing)? (with |at |on )?(a |an |the )?(dose|dosage|\d)|\binitial|\bto \d|\d+\s*(%|percent)|"
                            r"\bnot (more|higher|greater) than|\bno more than|\bup to \d|\bat most", re.I)
    # a LactMed statement about a stated maternal dose ("maternal doses of X up to 200 mg daily produce low levels") is conditioned on that dose
    LM_DOSE = re.compile(r"\bdoses? (\w+ ){0,5}?up to \d|\bmaternal (oral )?doses?\b", re.I)
    DOSE_ACTS = ("reduce_dose", "increase_dose", "adjust_dose")

    # a row is off by wording when ANY of its text fields has a number with a dose unit, a fraction or proportion of a dose, or a dose word.
    # Over-suppression is accepted in the preview; a leak is not.
    WORDING = re.compile(r"\d[\d.,]*\s*(mg|mcg|\u00b5g|\u03bcg|ug|g|grams?|milligrams?|micrograms?|iu|units?|ml|mbq)(?![a-z])|\bhalf\b|\bhalv|"
                         r"\b(one|a)[- ](half|third|quarter|fourth|fifth|sixth|eighth|tenth)\b|\bthirds?\b|\bquarters?\b|\bsixths?\b|\bfifths?\b|\beighths?\b|%|\bpercent|fold\b|"
                         r"dos(e|es|ed|age|ages|ing)\b|\bmaxim|\bmax\b|exceed|\bnot more than\b", re.I)
    WORDING_KEYS = ("action", "action_row", "act", "action_stated", "action_sentence", "condition", "cond", "context", "quote", "summary_quote", "detail", "numeric",
                    "class_note", "scope", "rule", "definition", "basis", "harm_basis")

    @classmethod
    def wording_off(cls, row):
        """True when any text field of the row (or a context gate's text) carries dose wording."""
        for k in cls.WORDING_KEYS:
            v = row.get(k)
            if isinstance(v, str) and cls.WORDING.search(v):
                return True
        for g in row.get("gates") or ():
            if isinstance(g, dict) and cls.WORDING.search(str(g.get("needs", "")) + " " + str(g.get("text", ""))):
                return True
        return False

    @classmethod
    def dose_row(cls, row):
        """True when the row's action depends on a dose (an exceed or limit, 'depends on dose', a dose-conditioned context, or a dose,
        frequency or interval target)."""
        act = row.get("action_row") or row.get("act")
        q, det, num = row.get("quote") or "", row.get("detail") or "", row.get("numeric") or ""
        if cls.wording_off(row):
            return True
        if act in cls.DOSE_ACTS:
            if cls.DOSE_MG.search(num + " " + q + " " + det):
                return True  # a dose to reduce to or start at: the label sentence is written in milligrams
            if cls.FREQ_TGT.search(det + " " + num) or cls.TARGET_TXT.search(det + " " + num):
                return True
            if cls.FREQ_TGT.search(q) and not re.search(r"dose not stated", det, re.I):
                return True  # a frequency or interval target in the label sentence ("reduce dosing to once daily")
        if cls.DOSE_NUM.search(num):
            return True
        return bool(cls.DOSE_TXT.search(q) or cls.DOSE_COND.search(row.get("condition") or "") or cls.HIGH_DOSE.search(q)
                    or cls.HIGH_DOSE.search(row.get("condition") or "") or cls.HIGH_DOSE.search(det))

    @classmethod
    def row_off(cls, row):
        """-> "pgx" | "dose" | "timing" | None for an exposure row: the section of the preview that is off and that this row belongs to."""
        for g in row["gates"]:
            if g["k"] == "pheno":
                return "pgx"
        for g in row["gates"]:
            if g["k"] == "context" and re.search(r"phenotype|metaboli[sz]er|genotype", str(g.get("needs", "")), re.I):
                return "pgx"
        for g in row["gates"]:
            if g["k"] == "dose":
                return "dose"
        if cls.dose_row(row):
            return "dose"
        for g in row["gates"]:
            if g["k"] == "stopped" or (g["k"] == "context" and str(g.get("needs", "")).lower().startswith(TIMING_NEEDS)):
                return "timing"
        for g in row["gates"]:
            if g["k"] == "context":
                n = str(g.get("needs", ""))
                if re.search(r"\bdos(e|age|ing)\b|\bmg\b|\bmcg\b|\bkg\b|\bweigh", n, re.I):
                    return "dose"
                if cls.CTX_OFF.search(n):
                    return "timing"
        return None

    def known_names(self):
        """Every medicine name that any V6 table has a row for."""
        kn = getattr(self, "_known", None)
        if kn is None:
            kn = set()
            d = self.d
            for k in ("exposure", "renal", "hepatic", "acb", "qt", "pregnancy", "lactation", "lactmed", "pgx_rules"):
                kn.update(d.get(k) or {})
            for victim, rows in (d.get("exposure") or {}).items():
                for r in rows:
                    kn.update(r["names"])
                    for c in r["combos"]:
                        kn.update(c)
            for r in d.get("beers") or []:
                kn.update(x["mol"] for x in r["members"])
            self._known = kn
        return kn

    def off_asked(self, meds, ctx):
        """The preview sections the request asks for: genotypes or HLA sent, or a medicine that has a row of that kind."""
        ctx = ctx if isinstance(ctx, dict) else {}
        asked = set()
        if ctx.get("genotypes") or ctx.get("hla"):
            asked.add("pgx")
        names = {m["name"] for m in meds}
        for m in meds:
            names.update(m.get("line_names") or [])
        for k, v in self.off_names.items():
            if v & names:
                asked.add(k)
        return asked

    def _init_off(self, data):
        o = {"pgx": set(), "dose": set(), "timing": set()}
        for key in data.get("pgx_rules") or {}:
            o["pgx"].add(key.split("|")[-1].lower())
        for victim, rows in (data.get("exposure") or {}).items():
            for r in rows:
                w = self.row_off(r)
                if w:
                    o[w].add(victim)
                    o[w].update(r["names"])
                    for c in r["combos"]:
                        o[w].update(c)
        for tab in ("renal", "hepatic", "pregnancy", "lactation"):
            for name, rs in (data.get(tab) or {}).items():
                if any(self.dose_row(x) for x in rs):
                    o["dose"].add(name)
        for r in data.get("beers") or []:
            for x in r["members"]:
                if self.beers_dose(x, r):
                    o["dose"].add(x["mol"])
        for name, rs in (data.get("lactmed") or {}).items():
            if any(self.lm_dose(x) for x in rs):
                o["dose"].add(name)
        for name, r in (data.get("qt") or {}).items():
            if self.qt_dose(r):
                o["dose"].add(name)
        for r in (data.get("timing") or {}).get("washout", []):
            o["timing"].update((r["a"], r["b"]))
        for k in ("persistence", "induction"):
            v = (data.get("timing") or {}).get(k)
            if isinstance(v, dict):
                o["timing"].update(v)
        self.off_names = o

    QT_DOSE = re.compile(r"\bdoses? (higher|greater|above|over) than|\bhigher than \d+\s*mg|\bexceed|\d\s*mg/m", re.I)

    @classmethod
    def lm_dose(cls, x):
        """a LactMed record whose statement depends on the dose (no item, a note)."""
        return (cls.wording_off(x) or x.get("action_stated") == "depends on dose" or bool(cls.DOSE_COND.search(x.get("cond") or "")) or
                bool(cls.HIGH_DOSE.search((x.get("cond") or "") + " " + (x.get("quote") or ""))) or bool(cls.DOSE_TXT.search(x.get("quote") or "")) or
                bool(cls.LM_DOSE.search(x.get("quote") or "")))

    @classmethod
    def qt_dose(cls, r):
        """a QT row whose own sentence is about a dose (an overdose, a loading dose, a dose above a stated level)."""
        return (cls.wording_off(r) or r.get("section") == "overdosage" or bool(cls.QT_DOSE.search(r.get("quote") or "")) or bool(cls.HIGH_DOSE.search(r.get("quote") or "")) or
                bool(cls.DOSE_TXT.search(r.get("quote") or "")))

    @classmethod
    def beers_dose(cls, x, row=None):
        if any(q.startswith("dose") for q in x.get("qualifiers", [])):
            return True
        if row is not None and cls.wording_off(dict(row, act=None)):
            return True  # the group row's own text carries dose wording
        if row is not None:  # the row's own sentence is about a dose of this member (low-dose doxepin <= 6 mg/day)
            q = row.get("quote") or ""
            return bool((cls.DOSE_TXT.search(q) or cls.HIGH_DOSE.search(q) or cls.DOSE_MG.search(q)) and x["mol"] in q.lower()) or \
                bool(cls.DOSE_COND.search(row.get("condition") or "") or cls.HIGH_DOSE.search(row.get("condition") or ""))
        return False

    @staticmethod
    def _fact_norm(fact, v):
        """The value of one patient fact in a form that two keys can be compared in; None when it cannot be read (that is noted elsewhere)."""
        if fact in ("pregnant", "breastfeeding"):
            return v if isinstance(v, bool) else None
        if fact == "sex":
            return {"m": "male", "male": "male", "f": "female", "female": "female"}.get(v.strip().lower()) if isinstance(v, str) else None
        if fact == "child_pugh":
            if isinstance(v, str) and v.strip().upper() in ("A", "B", "C"):
                return v.strip().upper()
            if isinstance(v, str) and v.strip().isdigit() and len(v.strip()) <= 2:
                v = int(v.strip())
            n = _num(v)
            return None if n is None or n != int(n) or not 5 <= n <= 15 else ("A" if n <= 6 else "B" if n <= 9 else "C")
        n = _num(v)
        if n is None:
            return None
        if fact == "trimester":
            return int(n) if n in (1.0, 2.0, 3.0) else None
        if fact == "age_years":
            return n if 0 <= n <= 130 else None
        return n if 0 < n < 1e4 else None

    def read_context(self, ctx):
        """-> (patient dict, notes). when two keys for one fact (pregnant / is_pregnant / pregnancy, breastfeeding / lactating /
        nursing, age_years / age, sex / gender, and the other aliases) disagree, no value wins: the note names both keys and values, and
        p["_variants"] holds one patient for every combination of the values, so that check() shows every item any of them would give."""
        ctx = ctx if isinstance(ctx, dict) else {}
        conflicts = []
        for fact, keys in CTX_FACTS:
            seen = []
            for k in keys:
                v = ctx.get(k)
                if v is None:
                    continue
                if k == "gestational_age_weeks":
                    g_ = _num(v)
                    n = (1 if g_ < 14 else 2 if g_ < 28 else 3) if g_ is not None and 0 < g_ <= 42 else None
                else:
                    n = self._fact_norm(fact, v)
                if n is not None:
                    seen.append((k, n, v))
            if len({n for _, n, _ in seen}) > 1:
                conflicts.append((fact, keys, seen))
        if not conflicts:
            return self._read_one(ctx)

        def chosen(c, pick):
            c = dict(c)
            for fact, keys, e in pick:
                for k in keys:
                    c.pop(k, None)
                c[keys[0]] = e[1] if fact == "trimester" else e[2]
            return c
        choices = []  # per fact: one (key, norm, raw) per distinct value, in key order
        for fact, keys, seen in conflicts:
            ds, vals = [], set()
            for e in seen:
                if e[1] not in vals:
                    vals.add(e[1])
                    ds.append(e)
            choices.append((fact, keys, ds[:4]))
        combos = [[]]
        for fact, keys, ds in choices:
            combos = [c + [(fact, keys, e)] for c in combos for e in ds]
        if len(combos) > 32:  # many facts in conflict at once: the first value of each, then each other value on its own
            combos = [[(f, k, ds[0]) for f, k, ds in choices]] + [
                [(f2, k2, (ds2[j] if f2 == f else ds2[0])) for f2, k2, ds2 in choices] for f, k, ds in choices for j in range(1, len(ds))]
        p, notes = self._read_one(chosen(ctx, combos[0]))
        p["_variants"] = [self._read_one(chosen(ctx, c))[0] for c in combos[1:]]
        p["_conflict_facts"] = [f for f, _, _ in conflicts]
        p["_conflict_text"] = []
        for fact, keys, seen in conflicts:
            def lab(e):
                v = e[1]
                return "context.%s %s" % (_key_label(e[0]), "true" if v is True else "false" if v is False else "%g" % v if isinstance(v, float) else v)
            txt = " and ".join(lab(e) for e in seen[:6])
            p["_conflict_text"].append(txt)
            notes.append("The request gives %s; these are the same fact and they disagree, so no value was chosen. Every item that any of these "
                         "values would give is shown for review and none of them is graded." % txt)
        return p, notes

    def _read_one(self, ctx):
        """-> (patient dict, notes). Reads the existing patient fields through the same reader as dose advice, and the
        V6 fields: magnesium, qtc_ms, inr, bilirubin, albumin, trimester, breastfeeding, genotypes, hla, as_of."""
        ctx = ctx if isinstance(ctx, dict) else {}
        if ctx.get("child_pugh") is None and ctx.get("child_pugh_class") is not None:
            ctx = dict(ctx, child_pugh=ctx["child_pugh_class"])  # the name the answer uses is read as well
        # obvious aliases are read, with a note; every other key the engine does not read is named in a note
        alias_notes = []
        ctx = dict(ctx)
        for a_, b_ in CTX_ALIASES:
            if a_ in ctx:
                v_ = ctx.pop(a_)
                if ctx.get(b_) is None and v_ is not None:
                    ctx[b_] = v_
                    alias_notes.append("context.%s was read as context.%s." % (_key_label(a_), b_))
                else:
                    alias_notes.append("context.%s was not used (context.%s is already given)." % (_key_label(a_), b_))
        if ctx.get("gestational_age_weeks") is not None:
            g_ = _num(ctx.pop("gestational_age_weeks"))
            if g_ is not None and 0 < g_ <= 42 and ctx.get("trimester") is None and ctx.get("pregnancy_trimester") is None:
                ctx["trimester"] = 1 if g_ < 14 else 2 if g_ < 28 else 3
                alias_notes.append("context.gestational_age_weeks was read as a trimester.")
            else:
                alias_notes.append("context.gestational_age_weeks could not be read or is not needed; it was not used.")
        elif "gestational_age_weeks" in ctx:
            ctx.pop("gestational_age_weeks")
            alias_notes.append("context.gestational_age_weeks could not be read; it was not used.")
        unk_ = sorted(str(k) for k in ctx if k not in CTX_KNOWN)
        p, notes = dosing.parse_context({k: v for k, v in ctx.items() if k in CTX_KNOWN}, layers=True)
        notes.extend(alias_notes)
        if unk_:
            notes.append("context key%s not read by this service and not used: %s." % ("s" if len(unk_) > 1 else "", ", ".join(_key_label(k) for k in unk_[:20]) +
                                                                                      (" and %d more" % (len(unk_) - 20) if len(unk_) > 20 else "")))
        notes = [n for n in notes if "not checked by this service" not in n and "not used by any rule yet" not in n
                 and "context field(s) are not known" not in n]

        def num(k, lo, hi):
            n = _num(ctx.get(k)) if ctx.get(k) is not None else None
            if ctx.get(k) is not None and (n is None or not lo <= n <= hi):
                notes.append("context.%s could not be read or is out of range; it was not used." % k)
                return None
            return n
        for k, lo, hi in (("magnesium_mmol_l", 0.1, 5), ("qtc_ms", 200, 800), ("inr", 0.5, 20),
                          ("bilirubin_mg_dl", 0, 80), ("albumin_g_dl", 0.5, 7)):
            n = num(k, lo, hi)
            if n is not None:
                p[k] = n
        for src_key, dst in (("pregnant", "pregnant"), ("lactating", "breastfeeding"), ("breastfeeding", "breastfeeding")):
            v = ctx.get(src_key)
            if isinstance(v, bool):
                p[dst] = v
            elif v is not None:
                notes.append("context.%s could not be read; it was not used." % src_key)
        tri = ctx.get("trimester", ctx.get("pregnancy_trimester"))
        if tri is not None:
            n = _num(tri)
            if n in (1.0, 2.0, 3.0):
                p["trimester"] = int(n)
            else:
                notes.append("context.trimester could not be read; it was not used.")
        p["as_of"] = _date(ctx.get("as_of")) or datetime.now(timezone.utc).date()
        gen, bad = [], 0
        for g in (ctx.get("genotypes") if isinstance(ctx.get("genotypes"), list) else []):
            if not isinstance(g, dict) or not isinstance(g.get("gene"), str) or not g["gene"].strip():
                bad += 1
                continue
            e = {"gene": g["gene"].strip().upper()}
            for k in ("diplotype", "phenotype", "result"):
                if isinstance(g.get(k), str) and g[k].strip():
                    e[k] = g[k].strip()
            if len(e) > 1:
                n_ = self._norm_genotype(e)
                if n_["gene"].startswith("HLA") and not n_.get("phenotype"):
                    bad += 1  # an HLA entry that names no single allele with one result word is not guessed
                    continue
                gen.append(n_)
            else:
                bad += 1
        if ctx.get("genotypes") is not None and not isinstance(ctx.get("genotypes"), list):
            notes.append("context.genotypes must be a list; it was not used.")
        if ctx.get("hla") is not None and not isinstance(ctx.get("hla"), list):
            notes.append("context.hla must be a list; it was not used.")
        if ctx.get("as_of") is not None and _date(ctx.get("as_of")) is None:
            notes.append("context.as_of could not be read; today's date (UTC) was used.")
        for h in (ctx.get("hla") if isinstance(ctx.get("hla"), list) else []):
            a = self._hla(h)
            if a:
                gen.append(a)
            else:
                bad += 1
        if bad:
            notes.append("%d genotype entry or HLA allele could not be read." % bad)
        p["genotypes"] = []  # pharmacogenomics is off in the preview; genotypes and HLA are not read
        notes = [n for n in notes if "genotype" not in n and "HLA" not in n]
        dx = p.get("diagnoses") or []
        p["dx_text"] = " ".join(((x.get("text") or "") + " " + (x.get("code") or "")).lower() for x in dx)
        p["dx_codes"] = [x["code"] for x in dx if x.get("code")]
        return p, notes

    HLA_ALLELE = re.compile(r"(?:HLA-)?\b([ABC])\*?\s?(\d{2}):?(\d{2,3})\b", re.I)
    # the result words read for an HLA allele; any other wording, or two alleles in one entry, is "could not be read"
    HLA_NEG = ("not detected", "not present", "non carrier", "non-carrier", "noncarrier", "undetected", "negative", "absent", "neg")
    HLA_POS = ("positive", "detected", "present", "carrier", "pos")

    @classmethod
    def _hla_sign(cls, text):
        """positive | negative | None. One result word from the fixed lists; parentheses are remarks and are ignored."""
        t = re.sub(r"\([^)]*\)", " ", str(text or "")).lower()
        t = cls.HLA_ALLELE.sub(" ", t)
        found = []
        for w in cls.HLA_NEG:  # the negated words first: "not detected" holds "detected"
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                found.append("negative")
                t = re.sub(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", " ", t)
        for w in cls.HLA_POS:
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                found.append("positive")
        # a negation left next to a result word ("no allele detected", "NOT positive", "not negative") is not read
        if found and re.search(r"(?<![a-z])(no|not|non|never|without|neither|nor|n't)(?![a-z])", t):
            return None
        return found[0] if len(set(found)) == 1 and len(found) == 1 else None

    @classmethod
    def _norm_genotype(cls, e):
        """Every shape of a genotype entry that read_context accepts (gene + phenotype, gene + diplotype, gene + result, an HLA allele
        written in the gene, the phenotype or the result with a result word) -> an entry whose "phenotype" or "diplotype" is set when
        it can be read. Never raises."""
        gene = e["gene"]
        out = dict(e)
        if not gene.startswith("HLA"):
            res = e.get("result")
            if res and not e.get("phenotype") and not e.get("diplotype"):
                if "/" in res or "*" in res or re.match(r"c\.", res.strip(), re.I):
                    out["diplotype"] = res
                else:
                    out["phenotype"] = res
            return out
        text = " ".join(str(e.get(k) or "") for k in ("gene", "phenotype", "result", "diplotype"))
        alleles = {(m.group(1).upper(), m.group(2), m.group(3)) for m in cls.HLA_ALLELE.finditer(re.sub(r"\([^)]*\)", " ", text))}
        sign = cls._hla_sign(text)
        if len(alleles) == 1 and sign:
            a, b2, c = next(iter(alleles))
            out["gene"] = "HLA-" + a
            out["phenotype"] = "HLA-%s*%s:%s %s" % (a, b2, c, sign)
            out["result"] = sign
        return out

    @classmethod
    def _hla(cls, h):
        """'HLA-B*15:02', 'B*1502' or {'allele': ..., 'result': 'positive'} -> a genotype entry or None."""
        res = "positive"
        if isinstance(h, dict):
            res = cls._hla_sign(h.get("result")) if h.get("result") is not None else "positive"
            h = h.get("allele")
        if not isinstance(h, str) or res is None:
            return None
        m = re.fullmatch(r"\s*(?:HLA-)?([ABC])\*?(\d{2}):?(\d{2,3})\s*", h, re.I)
        if not m:
            return None
        return {"gene": "HLA-" + m.group(1).upper(), "phenotype": "HLA-%s*%s:%s %s" % (m.group(1).upper(), m.group(2), m.group(3), res),
                "result": res}

    # ------------------------------------------------------------------ medicines
    def medicines(self, items, lines, p):
        """-> list of {mol, name, line_id, status, current, days_since_stop, dose}."""
        by_id = {i["line_id"]: i for i in items}
        out, seen = [], set()
        for ln in lines:
            it = by_id.get(ln["line_id"], {})
            st = it.get("status")
            stop = _date(it.get("stop"))
            days = (p["as_of"] - stop).days if stop else None
            stopped = st == "stopped" or (days is not None and days >= 0)
            single = len(ln.get("ingredients") or []) == 1
            dose = parse_dose(it) if single else parse_dose({})
            if single and dose["dose_mg"] is None:
                # a dose written beside the name ("fluconazole 200 mg")
                dose = parse_dose({"dose": it.get("text") or ""})
            for ing in ln.get("ingredients") or []:
                name = (ing.get("name") or "").lower()
                key = (ln["line_id"], name)
                if not name or key in seen:
                    continue
                seen.add(key)
                names_ = [(i.get("name") or "") for i in ln.get("ingredients") or []]
                rnote, sysloc, ronly = [], [], []
                rfield = (it.get("route") or ln.get("route") or "")
                lk = route_kind([it.get("form"), ln.get("form"), it.get("text")] + [x for x in (ln.get("written") or [])], rfield, names_, rnote, sysloc, ronly)
                if lk is None and not rnote and (ln.get("route") or "") in ROUTE_CANON and \
                        (not (it.get("route") or "").strip() or _route_field_kind(it.get("route")) is None):
                    lk = ROUTE_CANON[ln["route"]]
                    if (lk == "nose" and any(x in " ".join(names_).lower() for x in SYSTEMIC_NASAL_MOLS)) or \
                            (lk == "inhaled" and any(x in " ".join(names_).lower() for x in SYSTEMIC_INHALED_MOLS)):
                        sysloc.append(lk)
                        lk = None
                local = lk is not None
                med = {"mol": ing.get("mol_id"), "name": name, "line_id": ln["line_id"], "status": st, "local": local, "lk": lk,
                       "current": not stopped, "stopped": stopped, "days_since_stop": days,
                       "route_note": rnote, "route_only": (ronly[0][:60] if ronly and lk is not None else None), "sysloc": sysloc[0] if sysloc else None, "stop_known": stop is not None, "stop_date": stop, "start_date": _date(it.get("start")), "dose": dose,
                       "planned": st == "planned", "release": it.get("release"),
                       "text": " ".join(str(x or "") for x in (it.get("text"), it.get("form"), ln.get("form"), it.get("route"),
                                                               it.get("generic_name"), it.get("brand_name"))).lower(),
                       "line_names": [n_.lower() for n_ in names_]}
                out.append(med)
                # a row read for one product (a salt, an ester, a radiolabelled or colloidal form) applies only to a line that names that
                # product: the line then also carries that product as a medicine of its own
                tx = _norm_key(med["text"])
                for pk, pv in (self.d.get("products") or {}).items():
                    if pv["mol"] == name and pv["match"] in tx and (ln["line_id"], pk) not in seen:
                        seen.add((ln["line_id"], pk))
                        out.append(dict(med, name=pk, product_of=name))
        return out

    # ------------------------------------------------------------------ check
    def check(self, items, lines, ctx, base_alerts=(), item_keys=()):
        p, notes = self.read_context(ctx)
        ik_ = sorted({str(k) for k in item_keys if k not in ITEM_KNOWN})  # item keys the request carried and the engine does not read
        if ik_:
            notes.append("item key%s not read by this service and not used: %s." % ("s" if len(ik_) > 1 else "", ", ".join(_key_label(k) for k in ik_[:20]) +
                                                                                    (" and %d more" % (len(ik_) - 20) if len(ik_) > 20 else "")))
        meds = self.medicines(items, lines, p)
        for m_ in meds:
            for rn_ in m_.get("route_note") or ():
                if rn_ not in notes:
                    notes.append(rn_)
        asked = self.off_asked(meds, ctx)
        cur_all = _uniq([m for m in meds if m["current"]])
        # a row written from a systemic label applies only to a systemic line. Sections that read rows naming no local
        # route work on the systemic lines; renal, hepatic, pregnancy and breastfeeding test each row's own route (row["route"]).
        cur = _uniq([m for m in cur_all if not m["local"]])
        meds = [m for m in meds if not m["local"]]
        out = {"status": "checked", "pack": {"table_id": self.table_id, "content_sha256": self.content_sha256},
               "advisory": ADVISORY, "as_of": p["as_of"].isoformat(), "inputs_read": self.inputs_read(p),
               "notes": notes, "preview": {"version": PREVIEW_VERSION, "label": PREVIEW_LABEL, "sections_off": sorted(PREVIEW_OFF.values())}}
        local_lines = sorted({m["name"] + (" (route not read)" if m.get("lk") == "ask" else " (%s)" % m.get("lk")) for m in cur_all if m["local"]})
        if local_lines:
            notes.append("Read as a local product or a route that was not understood, so no systemic row was applied: %s." % ", ".join(local_lines[:20]))
        if not meds and not local_lines:
            notes.append("No medicine was read from the request; nothing was checked.")
        for k in ("pgx", "dose", "timing"):
            if k in asked:
                notes.append("%s is not checked in this preview version." % PREVIEW_OFF[k])
        out["exposure"] = self.exposure(cur, p, base_alerts, [m for m in meds if m["stopped"]])
        out["patient"] = self.patient(cur, p, cur_all)
        for m_ in cur_all:  # a route value that looks local and is not understood: review, needs route (never graded, never dropped)
            if m_.get("lk") == "ask" and not m_.get("route_only") and m_["name"] in self.known_names():
                out["exposure"].append(item("exposure", [m_["name"]], None, "review: needs route",
                                            "%s: the route written on this line looks local but is not one this service reads, so it was not checked as a systemic "
                                            "medicine and was not graded; send the route (oral, injection, eye, ear, skin ...)." % m_["name"],
                                            needs=["route"], basis="route not read"))
        for m_ in cur_all:  # a route that was read as local from the route field alone removed every systemic item: ask to check it
            if m_.get("route_only") and m_["name"] in self.known_names():
                out["exposure"].append(item("exposure", [m_["name"]], None, "review: check route: %s" % m_["route_only"],
                                            "%s: the route field \"%s\" is not a systemic route this service reads (oral, injection ...), so no systemic row was applied to this line "
                                            "and nothing was graded; check the route. If the line is systemic, send the route (oral, injection ...)." % (m_["name"], m_["route_only"]),
                                            needs=["check route: %s" % m_["route_only"]], basis="route not on the systemic list"))
        out["stacks"] = self.stacks(cur, p)
        out["pgx"] = {"status": "not_checked_in_preview", "items": [], "phenoconversion": []}
        out["timing"] = {"status": "not_checked_in_preview", "items": [], "windows_computed": False}
        # patient facts that contradict each other: a note, and the items that depend on them are review, never graded
        for n_ in self._contra(p, out["patient"]):
            if n_ not in notes:
                notes.append(n_)
        # two keys for one fact that disagree: every item that any of the values would give is shown for review, never graded
        if p.get("_variants"):
            what = "; ".join(p["_conflict_text"])
            lists = {"exposure": [out["exposure"]], "stacks": [out["stacks"]]}
            for sec_, v_ in out["patient"].items():
                lists["patient/" + sec_] = [v_ if isinstance(v_, list) else v_.get("items", [])]
            for pv in p["_variants"]:
                po = self.patient(cur, pv, cur_all)
                for n_ in self._contra(pv, po):
                    if n_ not in notes:
                        notes.append(n_)
                lists["exposure"].append(self.exposure(cur, pv, base_alerts, [m for m in meds if m["stopped"]]))
                lists["stacks"].append(self.stacks(cur, pv))
                for sec_, v_ in po.items():
                    lists["patient/" + sec_].append(v_ if isinstance(v_, list) else v_.get("items", []))
            out["exposure"] = self._merge_variants(lists["exposure"], what)
            out["exposure"].sort(key=lambda r: (RANK.get(r["grade"], 9), r["drugs"]))
            out["stacks"] = self._merge_variants(lists["stacks"], what)
            for sec_, v_ in list(out["patient"].items()):
                m_ = self._merge_variants(lists["patient/" + sec_], what)
                if isinstance(v_, list):
                    out["patient"][sec_] = m_
                else:
                    v_["items"] = m_
        self.route_guard(out, cur_all)
        self.n_lowered = self.apply_rule(out)
        needs = {}
        for sec in ("exposure", "stacks"):
            for it in out[sec]:
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        for sec, v in out["patient"].items():
            for it in (v if isinstance(v, list) else v.get("items", [])):
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        for sec in ("pgx", "timing"):
            for it in out[sec]["items"]:
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        out["needs_summary"] = dict(sorted(needs.items()))
        out["limits"] = list(PREVIEW_LIMITS) + list(LIMITS) + [
            "Breastfeeding: the label wording and the LactMed record are both shown; the more cautious sets the grade. A "
            "LactMed record that only says 'see summary' is shown as its summary text, never as a safety statement.",
            "Timing: five-half-life windows are computed from label half-lives (marked computed); they do not model "
            "active metabolites or special populations."]
        return out

    @staticmethod
    def _contra(p, pat):
        """facts of one patient that cannot all be true. Marks the items they touch as review and returns the notes."""
        notes = []
        age_, sex_ = p.get("age_years"), p.get("sex")
        contra = []
        if p.get("pregnant") is True:
            if sex_ == "male":
                contra.append(("pregnancy", "sex male and pregnant true"))
            if age_ is not None and (age_ < 12 or age_ > 60):
                contra.append(("pregnancy", "age %s years and pregnant true" % ("%g" % age_)))
        if p.get("breastfeeding") is True and sex_ == "male":
            contra.append(("breastfeeding", "sex male and breastfeeding true"))
        if p.get("breastfeeding") is True and age_ is not None and (age_ < 12 or age_ > 60):
            contra.append(("breastfeeding", "age %s years and breastfeeding true" % ("%g" % age_)))
        if p.get("pregnant") is True and p.get("breastfeeding") is True and age_ is not None and age_ > 50:
            contra.append(("pregnancy", "age %s years, pregnant and breastfeeding together" % ("%g" % age_)))
            contra.append(("breastfeeding", "age %s years, pregnant and breastfeeding together" % ("%g" % age_)))
        if p.get("pregnant") is False and p.get("trimester") is not None:
            notes.append("The request gives pregnant false and a trimester; the trimester was not used.")
        done_c = set()
        for sec_, what_ in contra:
            if what_ not in done_c:
                done_c.add(what_)
                notes.append("The request gives %s; these contradict each other. The %s items are shown for review and are not graded." % (what_, sec_))
            for it in pat[sec_]:
                if it.get("label_action") is None:
                    it["label_action"] = it["action"]
                it["action"] = "review"
                it["grade"] = None
                it["needs"] = sorted(set(it["needs"]) | {"confirm the patient facts (%s)" % what_})
                if not it["why"].startswith("The patient facts contradict"):
                    it["why"] = "The patient facts contradict each other (%s), so this is shown for review and not graded. " % what_ + it["why"]
        return notes

    @staticmethod
    def _merge_variants(lists, what):
        """. lists[0] is the item list of the first value of every conflicting fact, the others those of the other values. An item
        that every list has, exactly alike, does not depend on the conflict and stays as it is. Every other item (one that some value gives
        and some value does not, or gives otherwise) is shown once, for review, grade null: no value wins and a 'no' never removes an item."""
        def sig(i):
            return json.dumps(i, sort_keys=True, default=str)
        sets = [{sig(i) for i in l} for l in lists]
        keep, vary, order = [], {}, []
        for li, l in enumerate(lists):
            for it in l:
                if all(sig(it) in st for st in sets):
                    if li == 0:
                        keep.append(it)
                    continue
                k = (it.get("section"), tuple(it.get("drugs") or ()), tuple(str(u.get("row")) for u in it.get("rows_used") or ()), it.get("basis"))
                if k not in vary:
                    vary[k] = it
                    order.append(k)
                elif RANK.get(it.get("grade"), 9) < RANK.get(vary[k].get("grade"), 9):
                    vary[k] = it
        for k in order:
            it = dict(vary[k])
            if it.get("label_action") is None:
                it["label_action"] = it.get("action")
            it["conflicting_facts"] = what
            it["was_grade"] = it.get("grade")
            it["action"] = "review"
            it["grade"] = None
            it["needs"] = sorted(set(it.get("needs") or ()) | {"confirm the patient facts (%s)" % what})
            if not (it.get("why") or "").startswith("The request gives conflicting"):
                it["why"] = "The request gives conflicting values for the same fact (%s), so this item, which at least one of the values gives, is shown for review and not graded. " % what + (it.get("why") or "")
            keep.append(it)
        return keep

    @staticmethod
    def apply_rule(out):
        """The universal output rule over every section. -> number of items lowered."""
        n = 0
        lists = [out["exposure"], out["stacks"], out["pgx"]["items"], out["timing"]["items"]]
        for v in out["patient"].values():
            lists.append(v if isinstance(v, list) else v.get("items", []))
        for lst in lists:
            for it in lst:
                n += universal(it)
            lst.sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return n

    @staticmethod
    def inputs_read(p):
        keys = ("age_years", "sex", "weight_kg", "egfr", "crcl", "child_pugh_class", "potassium", "magnesium_mmol_l",
                "qtc_ms", "inr", "bilirubin_mg_dl", "albumin_g_dl", "pregnant", "trimester", "breastfeeding")
        d = {k: p[k] for k in keys if k in p}
        if "egfr" in p:
            d["egfr_basis"] = p.get("egfr_basis")
        if "crcl" in p:
            d["crcl_basis"] = p.get("crcl_basis")
        d["genotypes"] = len(p.get("genotypes") or [])
        d["diagnoses"] = len(p.get("diagnoses") or [])
        if p.get("_conflict_facts"):
            d["conflicting_facts"] = list(p["_conflict_facts"])
        return d

    # ------------------------------------------------------------------ exposure
    # V6.0 states roles only (who inhibits or induces which enzyme, who is a sensitive substrate of it). It does not
    # compute an exposure change, and from a role alone it never sets a grade above minor.
    def _roles(self, name):
        out, seen = [], set()
        for r in self.d["role"].get(name, []):
            role = r["role"].replace("index ", "")
            if (r["enz"], role) not in seen:
                seen.add((r["enz"], role))
                out.append((r, role))
        return out

    def role_pair(self, pa, vi):
        """Perpetrator pa (inhibitor or inducer) and victim vi (substrate) of the same enzyme or transporter, from the
        FDA role table. -> the best information row or None."""
        best = None
        for rr, role in self._roles(pa["name"]):
            parts = role.split()
            if len(parts) != 2 or parts[1] not in ("inhibitor", "inducer"):
                continue
            enz = rr["enz"]
            for vr, vrole in self._roles(vi["name"]):
                if not enzyme_match(vr["enz"], enz):
                    continue
                if parts[0] == "transporter":
                    if vrole != "transporter substrate":
                        continue
                    strength = 2
                elif vrole in ("sensitive substrate", "moderate sensitive substrate"):
                    strength = STRENGTH_IDX[parts[0]]
                else:
                    continue
                cand = (strength, enz, role, rr, vrole, vr)
                if best is None or cand[0] < best[0]:
                    best = cand
        return best

    # -- verified exposure rows. Each row is one label statement about one victim: who raises or lowers its
    # exposure, the action and grade (agreed rows carry them, held rows are mechanism only, unverified rows are capped at
    # moderate, pharmacology-only rows are never graded) and the condition under which it applies. A row whose condition
    # is not met does not fire; when the condition cannot be read from the request the row gives a review item that
    # names the missing input.
    HEPATIC = ("A", "B", "C")

    def _gate(self, g, vi, pa, cur, p):
        """-> (status, needs): status ok | no | unknown."""
        k = g["k"]
        if k == "never":
            return "no", []
        if k == "systemic":
            who = [m for m in cur if m["name"] == g["name"]] or ([pa] if pa is not None else [])
            return ("no", []) if who and all(m.get("local") for m in who) else ("ok", [])
        if k == "stopped":
            return ("ok", []) if pa is not None and pa.get("stopped") else ("no", [])
        if k == "context":
            return "unknown", [g["needs"]]
        if k == "with":
            names = {m["name"] for m in cur if m is not vi}
            return ("ok", []) if all(any(n in names for n in grp) for grp in g["all"]) else ("no", [])
        if k == "without":
            names = {m["name"] for m in cur if m is not vi}
            return ("no", []) if any(n in names for n in g["any"]) else ("ok", [])
        if k == "product":
            parts = set(g["parts"])
            return ("ok", []) if parts <= {m["name"] for m in cur if m["line_id"] == vi["line_id"]} else ("no", [])
        if k in ("crcl", "rh"):
            vals = [p[x] for x in ("crcl", "egfr") if x in p]
            renal = (min(vals) if vals else None)
            cls = p.get("child_pugh_class")
            if k == "crcl":
                if renal is None:
                    return "unknown", ["CrCl or eGFR"]
                return ("ok", []) if _op_ok(renal, g.get("lo"), g.get("lo_op"), g.get("hi"), g.get("hi_op")) else ("no", [])
            r_imp = None if renal is None else renal < 60
            h_imp = None if cls is None else cls in self.HEPATIC
            if g["mode"] == "impaired":
                if r_imp or h_imp:
                    return "ok", []
                need = (["CrCl or eGFR"] if r_imp is None else []) + (["Child-Pugh class"] if h_imp is None else [])
                return ("unknown", need) if need else ("no", [])
            if r_imp or h_imp:
                return "no", []
            need = (["CrCl or eGFR"] if r_imp is None else []) + (["Child-Pugh class"] if h_imp is None else [])
            return ("unknown", need) if need else ("ok", [])
        if k == "dose":
            who = [m for m in cur if m["name"] == g["name"] and (m is vi if g["who"] == "victim" else m is pa)]
            if not who:
                who = [m for m in cur if m["name"] == g["name"]]
            vals = [m["dose"]["per_day_mg"] for m in who if m["dose"]["per_day_mg"] is not None]
            if not vals:
                return "unknown", ["%s dose and frequency" % g["name"]]
            v = max(vals)
            if "min_per_day_mg" in g and v < g["min_per_day_mg"]:
                return "no", []
            if "max_per_day_mg" in g and v > g["max_per_day_mg"]:
                return "no", []
            return "ok", []
        if k == "pheno":
            have = [g2 for g2 in p.get("genotypes") or [] if g2["gene"] == g["gene"]]
            if not have:
                return "unknown", ["%s phenotype or genotype" % g["gene"]]
            for g2 in have:
                ph = self._norm_ph(self.phenotype(g2)[0])
                if ph in g["in"] or (ph == "normal metabolizer" and "extensive metabolizer" in g["in"]):
                    return "ok", []
            return "no", []
        if k == "combo_inhib":
            have = set()
            for m in cur:
                for rr, role in self._roles(m["name"]):
                    if role in ("strong inhibitor", "moderate inhibitor"):
                        have.add(enzyme_norm(rr["enz"]))
            both = all(enzyme_norm(x) in have for x in g["genes"])
            return ("ok", []) if both != bool(g.get("negate")) else ("no", [])
        return "unknown", ["a condition of the label row"]

    def _row_perps(self, row, vi, cur, named_elsewhere, pool=None):
        """The medicines that act as perpetrator for this row -> [([medicine, ...], how)]. A combination (a/b, a+b) is one
        perpetrator made of several members: it counts only when every member is present, on one line or across lines."""
        pool = cur if pool is None else pool
        out = []
        for pa in pool:
            if pa is vi or pa["line_id"] == vi["line_id"] or pa["name"] == vi["name"]:
                continue
            if pa["name"] in row["names"]:
                if any(g["k"] == "systemic" for g in row["gates"]) and pa.get("local"):
                    continue
                out.append(([pa], "named"))
        for combo in row["combos"]:
            have = {}
            for m in pool:
                if m["name"] in combo and m["line_id"] != vi["line_id"] and m["name"] != vi["name"] and m["name"] not in have:
                    have[m["name"]] = m
            if set(have) >= set(combo):
                out.append(([have[n] for n in combo], "combination"))
        # a row that also names one member alone (cobicistat: "ritonavir, lopinavir/ritonavir") is one item, not two
        single = {pas[0]["name"] for pas, how in out if how == "named"}
        out = [(pas, how) for pas, how in out if how != "combination" or not (single & {m["name"] for m in pas})]
        if row["class_match"]:
            enz_set = {enzyme_norm(x) for x in row["enz"]}
            for pa in pool:
                if pa is vi or pa["line_id"] == vi["line_id"] or pa["name"] == vi["name"]:
                    continue
                if pa["name"] in named_elsewhere and not any(g["k"] in ("crcl", "rh") for g in row["gates"]):
                    continue
                for rr, role in self._roles(pa["name"]):
                    parts = role.split()
                    if len(parts) == 2 and parts[1] == row["kind"] and parts[0] in row["strengths"] and \
                            enzyme_norm(rr["enz"]) in enz_set:
                        out.append(([pa], "class"))
                        break
        return out

    EFFECT = {"victim exposure rises": "raises the exposure of", "victim exposure falls": "lowers the exposure of",
              "no meaningful change": "does not change the exposure of"}
    BASIS = {"agreed": "checked independently against the label",
             "held": "the independent check did not confirm this row: mechanism only, no action or grade is taken from it",
             "unverified": "this row was not individually checked: its grade is capped at moderate"}

    @staticmethod
    def _names(pas):
        return " + ".join(m["name"] for m in pas)

    def _why(self, row, pas, vi, how):
        enzy = row["enzyme"] if row["enzyme"] and not re.match(r"(not stated|unspecified)", row["enzyme"], re.I) else "its clearance"
        if row.get("enz") and len(row["enz"]) > 1 and row.get("kind"):
            have = [e for e in row["enz"] if any(enzyme_norm(rr["enz"]) == enzyme_norm(e) and role.endswith(row["kind"])
                                                 for m_ in pas for rr, role in self._roles(m_["name"]))]
            if have:
                enzy = "; ".join(have)
        enzy = enzy.replace(";", " and ")
        kind = (row["kind"] + " of " + enzy) if row["kind"] else enzy
        pn = self._names(pas)
        stopped = any(g["k"] == "stopped" for g in row["gates"])
        prod = row.get("prodrug")
        if stopped:
            rises = row["kind"] == "inducer"
            falls = row["kind"] == "inhibitor"
            if prod:
                s = "%s (%s) is marked stopped: its effect on %s wears off, so the active metabolite of %s (a prodrug) %s" % (
                    pn, kind, vi["name"], vi["name"], "falls" if rises else "rises" if falls else "changes")
            else:
                s = "%s (%s) is marked stopped: its effect on %s wears off, so the exposure of %s %s" % (
                    pn, kind, vi["name"], vi["name"], "rises" if rises else "falls" if falls else "changes")
            return s + " (label instruction for stopping)."
        eff = self.EFFECT.get(row["direction"], "changes the exposure of")
        s = "%s (%s) %s %s" % (pn, kind, eff, vi["name"])
        if prod and row["kind"] == "inhibitor":
            s = "%s (%s) lowers the active metabolite of %s (a prodrug): less effect" % (pn, kind, vi["name"])
            if vi["name"] == "clopidogrel":
                s += " (the antiplatelet effect is lost, not raised exposure)"
            elif vi["name"] == "tramadol":
                s += " (less analgesia; the seizure and serotonin syndrome risks remain)"
        elif prod and row["kind"] == "inducer":
            s = "%s (%s) raises the active metabolite of %s (a prodrug): more effect" % (pn, kind, vi["name"])
        if how == "class":
            s += "; %s is read from the FDA role table as a %s %s of %s" % (pn, "/".join(row["strengths"]), row["kind"], enzy)
        return s + "."

    EXPO_CI = re.compile(r"(?<!not )(?<!NOT )contraindicat\w*|\bdo not (?:use|co-?administer|give|take|start)\b|\b(?:should|must) not be (?:use|co-?administ|given|taken|combin)\w*|"
                         r"\bnot recommended\b|\bnever (?:use|co-?administer)\b|\b(?:is|are) prohibited\b", re.I)
    EXPO_HARM = re.compile(r"\b(?:lead|result|cause)s? (?:to |in )?(?:a |an )?(?:serious |severe |clinically significant |increased |potentially |greater )*"
                           r"(?:adverse (?:reactions?|events?|effects?)|toxicit\w+|bleeding|serotonin syndrome|rhabdomyolysis|myopath\w+|hypotension|QT\b|arrhythmi\w+)|"
                           r"\b(?:life[- ]threatening|fatal)\b|\bserious (?:adverse|toxic|harm)", re.I)

    @classmethod
    def expo_risk(cls, row):
        q = (row.get("quote") or "") + " " + (row.get("condition") or "")
        return bool(cls.EXPO_CI.search(q) or cls.EXPO_HARM.search(q))

    def exposure(self, cur, p, base_alerts, stopped=()):
        base = {}
        for a in base_alerts or []:
            k = frozenset((str(a.get("name_a", "")).lower(), str(a.get("name_b", "")).lower()))
            if k not in base or RANK.get(a["grade"], 9) < RANK.get(base[k]["grade"], 9):
                base[k] = a
        ex = self.d.get("exposure") or {}
        res = {}
        off_pairs = set()
        for vi in cur:
            rows = ex.get(vi["name"]) or []
            if not rows:
                continue
            named = {n for r in rows for n in r["names"]}
            for row in rows:
                on_stop = any(g["k"] == "stopped" for g in row["gates"])
                perps = self._row_perps(row, vi, cur, named, stopped if on_stop else None)
                if not perps:
                    continue
                if self.row_off(row):
                    # pharmacogenomic, dose-dependent and timing rows are off; the pair gets neither an item nor a roles-only item from them
                    for pas, _how in perps:
                        for m_ in pas:
                            off_pairs.add(frozenset((m_["name"], vi["name"])))
                    continue
                st, need = "ok", []
                for g in row["gates"]:
                    s2, n2 = self._gate(g, vi, perps[0][0][0], cur, p)
                    if s2 == "no":
                        st = "no"
                        break
                    if s2 == "unknown":
                        st = "unknown"
                        need += n2
                if st == "no":
                    continue
                seen_p = set()
                for pas, how in perps:
                    pk = tuple(sorted(m["name"] for m in pas))
                    if pk in seen_p:
                        continue
                    seen_p.add(pk)
                    key = (pk, vi["name"])
                    review = st == "unknown"
                    grade = None if review else row["grade"]
                    action = "review" if review else row["action"]
                    why = self._why(row, pas, vi, how)
                    if review:
                        why += " The label row applies only on a condition that was not given (%s); it was not applied." % "; ".join(sorted(set(need)))[:200]
                    cand = {"row": row, "pas": pas, "how": how, "grade": grade, "action": action, "why": why, "needs": sorted(set(need)),
                            "applied": not review}
                    res.setdefault(key, []).append(cand)
        out = []
        covered = set(off_pairs)
        for (pk, vname), cands in sorted(res.items()):
            cands.sort(key=lambda c: (RANK.get(c["grade"], 9), 0 if c["applied"] else 1, c["row"]["row"]))
            c = cands[0]
            row, pas = c["row"], c["pas"]
            vi = next(m for m in cur if m["name"] == row["victim"])
            missing = sorted({n for o in cands for n in o["needs"]})
            pnames = [m["name"] for m in pas]
            d = item("exposure", pnames + [vi["name"]], c["grade"], c["action"], c["why"], row, needs=missing,
                     basis="verified exposure row", verdict=row["verdict"], basis_text=self.BASIS[row["verdict"]],
                     row_basis=row["basis"], match=c["how"], perpetrator=" + ".join(pnames), victim=vi["name"], enzyme=row["enzyme"],
                     direction=row["direction"], label_action=row["action_row"], row_id=row["row"], applied=c["applied"])
            if d["grade"] == "minor" and self.expo_risk(row):
                # a minor row whose quote states a contraindication or a risk of serious harm is shown for review, not graded
                d["was_grade"], d["was_action"] = d["grade"], d["action"]
                d["grade"] = None
                d["action"] = "review: the label quote warns of serious harm or bars this use (quote shown); not graded as minor"
            if row["numeric"]:
                d["label_numbers"] = row["numeric"]
            if row["condition"]:
                d["condition"] = row["condition"]
            if any(g["k"] == "stopped" for g in row["gates"]):
                d["stopped_perpetrator"] = True
                dsx = [m.get("days_since_stop") for m in pas if m.get("days_since_stop") is not None]
                if dsx:
                    d["days_since_stop"] = max(dsx)
            others = []
            seen_o = set()
            for o in cands[1:]:
                kk = (o["row"]["action_row"], o["row"]["row"])
                if kk in seen_o:
                    continue
                seen_o.add(kk)
                others.append({"row_id": o["row"]["row"], "label_action": o["row"]["action_row"], "grade": o["grade"], "verdict": o["row"]["verdict"],
                               "condition": o["row"]["condition"][:200], "quote": o["row"]["quote"][:300], "applied": o["applied"]})
            if others:
                d["other_rows"] = others[:5]
            out.append(d)
            for n in pnames:
                covered.add(frozenset((n, vi["name"])))
        # roles only, for pairs without a verified row
        res2 = {}
        for pa in cur:
            for vi in cur:
                if pa["name"] == vi["name"] or frozenset((pa["name"], vi["name"])) in covered or pa["line_id"] == vi["line_id"]:
                    continue
                best = self.role_pair(pa, vi)
                if best is None:
                    continue
                strength, enz, role, rr, vrole, vr = best
                k = tuple(sorted((pa["name"], vi["name"])))
                if k in res2 and res2[k]["_s"] <= strength:
                    continue
                grade = "minor" if strength <= 1 else None
                vword = vrole if vrole != "transporter substrate" else "substrate"
                d = item("exposure", [pa["name"], vi["name"]], grade, "review",
                         "%s is a %s %s; %s is a %s of %s. This states roles only; it does not compute the size of the "
                         "change." % (pa["name"], role, enz, vi["name"], vword, enz), rr, needs=(), basis="role information",
                         perpetrator=pa["name"], victim=vi["name"], enzyme=enz, perpetrator_role="%s of %s" % (role, enz),
                         victim_role="%s of %s" % (vword, enz), victim_source={"source_url": vr["source_url"], "quote": vr["quote"],
                                                                                 "evidence_level": vr["evidence_level"]})
                d["_s"] = strength
                res2[k] = d
        for (a, b), row in sorted(res2.items()):
            row.pop("_s", None)
            out.append(row)
        final = []
        for row in out:
            # the interaction table's alert on the same pair: shown beside the item. Only an item that was applied from an
            # agreed or unchecked row takes the higher grade; a held, gated, missing-condition or role-only item keeps no
            # grade of its own and points to the existing alert.
            ba = None
            for n in row["drugs"][:-1]:
                x = base.get(frozenset((n, row["drugs"][-1])))
                if x is not None and (ba is None or RANK.get(x["grade"], 9) < RANK.get(ba["grade"], 9)):
                    ba = x
            if ba is not None:
                binfo = {"grade": ba["grade"], "source": "interaction table", "alert_id": ba.get("alert_id"),
                         "rule_ids": list(ba.get("rule_ids") or [])[:5]}
                own = (row.get("basis") == "verified exposure row" and row.get("applied") and row.get("verdict") == "agreed" and
                       not row.get("stopped_perpetrator"))
                if own:
                    row["base"] = binfo
                    if RANK.get(ba["grade"], 9) < RANK.get(row["grade"], 9):
                        row["grade"] = ba["grade"]
                        row["grade_source"] = "interaction table"
                        row["action"] = "see the interaction table alert"
                    else:
                        row["grade_source"] = "V6 data" if row["grade"] != ba["grade"] else "both"
                    row["sources"] = [{"source": "V6 data", "source_url": row.get("source_url"), "quote": row.get("quote")},
                                      {"source": "interaction table", "grade": ba["grade"]}]
                else:
                    row["base_alert"] = binfo
                    row["grade_source"] = "V6 data"
            else:
                row["grade_source"] = "V6 data"
            final.append(row)
            if len(final) >= EXPOSURE_MAX:
                break
        final.sort(key=lambda r: (RANK.get(r["grade"], 9), r["drugs"]))
        return final

    # ------------------------------------------------------------------ patient
    def patient(self, cur, p, cur_all=None):
        cur_all = cur if cur_all is None else cur_all
        out = {"renal": self.renal(cur_all, p), "hepatic": self.hepatic(cur_all, p), "older_adult": self.beers(cur, p),
               "anticholinergic": self.acb(cur, p), "qt": self.qt(cur, p), "pregnancy": self.pregnancy(cur_all, p),
               "breastfeeding": self.breastfeeding(cur_all, p)}
        return out

    # ---- conditions written in a row: indication, formulation, route. A row that carries one applies only when the request
    # shows it is met; when the request cannot decide it the item is review with needs naming the condition, never a grade.
    ER_YES = re.compile(r"extended|\ber\b|\bxr\b|\bxl\b|\bsr\b|\bcr\b|\bla\b|\bmr\b|prolonged|modified|retard|depot|controlled[- ]release|slow[- ]release|sustained|\bcontin", re.I)
    ER_NO = re.compile(r"immediate|\bir\b|instant|fast[- ]release|short[- ]acting|\bsolution\b|\binjection\b|\bsyrup\b|\bdrops\b", re.I)
    PATCH_YES = re.compile(r"transdermal|patch|\bsystem\b|durogesic|matrifen|\bplaster", re.I)
    PATCH_NO = re.compile(r"inject|intraven|\biv\b|\bim\b|intramusc|subcut|\bsc\b|infusion|parenteral|\boral\b|tablet|lozenge|sublingual|buccal|nasal|spray|lollipop|actiq|ampoule|vial", re.I)
    PARENT = re.compile(r"inject|intraven|\biv\b|\bim\b|intramusc|subcut|\bsc\b|infusion|parenteral|ampoule|vial|\bpen\b|prefilled", re.I)

    def _cond1(self, c, m, p):
        """-> ok | no | unknown for one condition of a row."""
        k, txt = c["k"], m.get("text") or ""
        if k == "formulation_er":
            if m.get("release") == "extended" or self.ER_YES.search(txt):
                return "ok"
            if m.get("release") == "immediate" or self.ER_NO.search(txt) or self.PARENT.search(txt):
                return "no"
            return "unknown"
        if k == "formulation_patch":
            if self.PATCH_YES.search(txt):
                return "ok"
            if self.PATCH_NO.search(txt):
                return "no"
            return "unknown"
        if k == "route_oral":
            if self.PARENT.search(txt) or re.search(r"\btopical|\bcream\b|\bointment\b|\bgel\b|\bpatch\b|\bdrops\b|\binhal", txt):
                return "no"
            if re.search(r"\boral|\bpo\b|by mouth|\btabs?\b|\btablets?\b|\bcaps?\b|\bcapsules?\b|\bsyrup\b|\bsuspension\b|\belixir\b|\bsolution\b|\bliquid\b", txt):
                return "ok"
            return "unknown"
        if k == "not_with_aspirin":
            return "no" if ("aspirin" in (m.get("line_names") or []) or m.get("release") == "extended" or self.ER_YES.search(txt)) else "ok"
        if k == "indication":
            yes, no = re.compile(c["yes"], re.I), re.compile(c["no"], re.I)
            if yes.search(txt):
                return "ok"
            if no.search(txt):
                return "no"
            dx = p.get("dx_text") or ""
            if p.get("diagnoses") is not None:
                has_yes, has_no = bool(yes.search(dx)), bool(no.search(dx))
                if has_no and not has_yes:
                    return "no"
                if has_yes and not has_no:
                    return "ok"
            return "unknown"
        return "unknown"

    def cond_state(self, r, m, p):
        """-> (state, needs): no when any condition is shown not to be met; unknown (needs named) when one cannot be decided; else ok."""
        st, need = "ok", []
        for c in r.get("conds") or []:
            x = self._cond1(c, m, p)
            if x == "no":
                return "no", []
            if x == "unknown":
                st = "unknown"
                need.append(c["need"])
        return st, need

    def split_conds(self, rows, m, p):
        """rows -> (rows whose conditions are met, [(row, needs)] rows whose condition cannot be decided from the request); rows whose
        condition is shown not met are dropped."""
        ok, unk = [], []
        for r in rows:
            st, need = self.cond_state(r, m, p)
            if st == "ok":
                ok.append(r)
            elif st == "unknown":
                unk.append((r, need))
        return ok, unk

    @staticmethod
    def cond_item(section, m, r, need, what):
        return item(section, [m["name"]], None, "review: the label sentence applies only under a condition the request does not show",
                    "%s: %s. The sentence applies only to %s; the request does not show it, so nothing is graded." % (m["name"], what, "; ".join(need)),
                    r, needs=need)

    @staticmethod
    def fit(row, m):
        """does this row's route (written into the pack) cover the route of the line? Systemic rows cover systemic
        lines only; a row that names a local route covers that route only."""
        rt = row.get("route") or ("systemic",)
        if m.get("lk") is None:
            return "systemic" in rt or (m.get("sysloc") is not None and m["sysloc"] in rt)
        return m["lk"] in rt

    def route_guard(self, out, cur_all):
        """Answer-time backstop for the route rule: an item whose row carries a route list that does not cover a local line it names is
        removed (the sections apply the rule first)."""
        kinds = {}
        for m in cur_all:
            kinds.setdefault(m["name"], set()).add(m.get("lk") or (("sysloc:" + m["sysloc"]) if m.get("sysloc") else None))
        def bad(it):
            rt = it.get("row_route")
            if rt is None:
                return False
            for d_ in it["drugs"]:
                ks = kinds.get(d_)
                if ks and all((("systemic" not in rt) if k is None else (("systemic" not in rt and k[7:] not in rt) if k.startswith("sysloc:") else (k not in rt))) for k in ks):
                    return True
            return False
        n = 0
        def clean(lst):
            nonlocal n
            keep = [x for x in lst if not bad(x)]
            n += len(lst) - len(keep)
            lst[:] = keep
        clean(out["exposure"]); clean(out["stacks"]); clean(out["pgx"]["items"]); clean(out["timing"]["items"])
        for v in out["patient"].values():
            clean(v if isinstance(v, list) else v.setdefault("items", []))
        self.n_route_dropped = n

    RENAL_GRADE = {"contraindicated": "contraindicated", "avoid": "major", "reduce_dose": "moderate", "monitor": "minor"}
    RENAL_TEXT = {"contraindicated": "Do not use at this kidney function (the label says contraindicated).",
                  "avoid": "Avoid at this kidney function (label).", "reduce_dose": "Reduce the dose as the label instructs.",
                  "monitor": "Monitor as the label instructs."}

    @staticmethod
    def _start_state(m):
        """True: a new start (planned, or the start date is today or later); False: a continuing course; None: not shown."""
        if m.get("planned"):
            return True
        sd = m.get("start_date")
        if sd is not None:
            return sd >= m["as_of"]
        if m.get("status") in ("current", "active", "ongoing", "continuing", "taking"):
            return False
        return None

    def renal(self, cur, p):
        out = []
        for m in cur:
            rows = [r for r in self.d["renal"].get(m["name"], []) if r["act"] in self.RENAL_GRADE and self.fit(r, m) and not self.dose_row(r)]
            rows, unkc = self.split_conds(rows, m, p)
            for r, cneed in unkc:
                if r["lo"] is None and r["hi"] is None:
                    continue
                val = p.get(r["metric"], p.get("crcl" if r["metric"] == "egfr" else "egfr"))
                if val is not None and _op_ok(val, r["lo"], r["lo_op"], r["hi"], r["hi_op"]):
                    out.append(self.cond_item("renal", m, r, cneed, "kidney-function rule of the label (%s %g)" % (r["measure"], round(val, 1))))
            if not rows:
                continue
            hit, need, evaluable = None, set(), 0
            for r in rows:
                if r["lo"] is None and r["hi"] is None:
                    continue
                evaluable += 1
                metric = r["metric"]
                val = p.get(metric)
                if val is None:
                    val, metric = (p.get("crcl"), "crcl") if metric == "egfr" and p.get("crcl") is not None else (
                        (p.get("egfr"), "egfr") if metric == "crcl" and p.get("egfr") is not None else (None, metric))
                if val is None:
                    need.add("eGFR" if r["metric"] == "egfr" else "CrCl")
                    continue
                if _op_ok(val, r["lo"], r["lo_op"], r["hi"], r["hi_op"]):
                    g0 = self.RENAL_GRADE[r["act"]]
                    g1, capped = crit_gate(g0, r)
                    key = (RANK[g0], RANK.get(g1, 9), 0 if metric == r["metric"] else 1, r["quote"])
                    if hit is None or key < hit[0]:
                        hit = (key, r, val, metric, g1, capped)
            if hit:
                _, r, val, metric, g, capped = hit
                needs = []
                act = r["act"] + (": " + r["detail"] if r["detail"] else "")
                why = "%s: %s (%s %g)" % (m["name"], self.RENAL_TEXT[r["act"]], "eGFR" if metric == "egfr" else "CrCl", round(val, 1))
                if metric != r["metric"]:
                    why += "; the label gives its cut-off as %s, %s was used instead" % (r["measure"], "eGFR" if metric == "egfr" else "CrCl")
                if r.get("start_dependent"):
                    ns = self._start_state(dict(m, as_of=p["as_of"]))
                    if ns is None:
                        g = _g_cap(g, "moderate")
                        needs.append("whether this is a new start of %s" % m["name"])
                        why += "; the label advises against starting it at this kidney function, and the request does not show whether this is a new start"
                    elif ns is False:
                        g = "minor"
                        act = "review benefit and risk of continuing (the label advises against starting it at this kidney function)"
                        why += "; this is a continuing course, so the label's statement about starting does not apply as written"
                if r.get("indication"):
                    needs.append(r["indication"])
                    g = _g_cap(g, "moderate")
                if capped:
                    act = "review: " + act
                    why = _unch(why)
                out.append(item("renal", [m["name"]], g, act, why + ".", r, needs=needs, value_used=round(val, 1), metric=metric,
                                value_basis=p.get("egfr_basis" if metric == "egfr" else "crcl_basis")))
            elif need and evaluable and not ("egfr" in p or "crcl" in p):
                r = rows[0]
                nd = ["eGFR or CrCl"] + sorted(need) + [dosing.WORDS.get(x, x) for x in dosing.missing_fields("eGFR", p)]
                out.append(item("renal", [m["name"]], None, "needs eGFR",
                                "%s has a kidney-function rule in its label; the patient's kidney function was not given." %
                                m["name"], r, needs=sorted(set(nd))))
        return out

    HEP_GRADE = RENAL_GRADE

    def hepatic(self, cur, p):
        out = []
        cls = p.get("child_pugh_class")
        cls = cls.strip().upper()[-1:] if isinstance(cls, str) else None
        for m in cur:
            rows = [r for r in self.d["hepatic"].get(m["name"], []) if r["act"] in self.HEP_GRADE and r["classes"] and self.fit(r, m) and not self.dose_row(r)]
            rows, unkc = self.split_conds(rows, m, p)
            if cls is not None:
                for r, cneed in unkc:
                    if cls in r["classes"]:
                        out.append(self.cond_item("hepatic", m, r, cneed, "liver-impairment rule of the label (Child-Pugh %s)" % cls))
            if not rows:
                continue
            if cls is None:
                nd = ["Child-Pugh class"]
                if any(k in p for k in ("bilirubin_mg_dl", "albumin_g_dl", "inr")):
                    nd.append("ascites and encephalopathy grade (bilirubin, albumin and INR alone do not give the class)")
                out.append(item("hepatic", [m["name"]], None, "needs Child-Pugh class",
                                "%s has a liver-impairment rule in its label; the Child-Pugh class was not given." %
                                m["name"], rows[0], needs=nd))
                continue
            fit = [r for r in rows if cls in r["classes"]]
            if not fit:
                continue
            r = sorted(fit, key=lambda x: (RANK.get(crit_gate(self.HEP_GRADE[x["act"]], x)[0], 9), RANK[self.HEP_GRADE[x["act"]]],
                                           0 if x["class_basis"] == "stated" else 1, x["quote"]))[0]
            g, capped = crit_gate(self.HEP_GRADE[r["act"]], r)
            act = r["act"] + (": " + r["detail"] if r["detail"] else "")
            why = "%s: the label gives an instruction for liver impairment (Child-Pugh %s given)" % (m["name"], cls)
            if r["class_basis"] != "stated":
                why += "; the label words it as '%s' and that was read as Child-Pugh %s" % (r["severity"], r["classes"])
            if capped:
                act, why = "review: " + act, _unch(why)
            out.append(item("hepatic", [m["name"]], g, act, why.rstrip(".") + ".", r, needs=(), child_pugh_class=cls, class_basis=r["class_basis"]))
        return out

    SIDE = {"strong": "major", "weak": "moderate"}

    def beers(self, cur, p):
        out = []
        age = p.get("age_years")
        names = {m["name"] for m in cur}
        rows = self.d["beers"]
        involved = sorted({x["mol"] for r in rows for x in r["members"] if x["mol"] in names})
        if age is None:
            if involved:
                out.append(item("older_adult", involved[:8], None, "needs age",
                                "These medicines appear in the AGS Beers criteria for adults aged 65 and over; the age "
                                "was not given.", {}, needs=["age"]))
            return out
        if age < 65:
            return out
        seen = set()
        pend = {}
        curd = {m["name"]: m for m in cur}
        for r in rows:
            if age < r["min_age"]:
                continue
            tab = r["table"]
            present = [x for x in r["members"] if x["mol"] in names and not self.beers_dose(x, r)]  # a member that needs a dose is off
            if not present:
                continue
            # a member whose own row is held is never counted and never grades; it is shown as review
            held_m = sorted({x["mol"] for x in present if x.get("cv") == "held"})
            mem = [x for x in present if x.get("cv") != "held" or tab == "3_drug_disease"]
            # a condition written in the member's row (route, indication, formulation) gates it
            cneed, mem2 = [], []
            for x in mem:
                st_, nd_ = self.cond_state(x, curd[x["mol"]], p)
                if st_ == "no":
                    continue
                if st_ == "unknown":
                    cneed += nd_
                mem2.append(x)
            mem = mem2
            if held_m and tab != "3_drug_disease" and (tab == "2_pim_independent" or mem or len(present) > len(held_m)):
                hk = ("held", tuple(held_m), r["group"])
                if hk not in seen:
                    seen.add(hk)
                    hx = item("older_adult", sorted({x["mol"] for x in present}), "minor", "review",
                              "AGS Beers criteria (age %g) name %s, but the independent check did not confirm that row, so it is not counted and not graded." % (
                                  age, " and ".join(held_m)), dict(r, cv="held"), needs=(), beers_table=tab, held_members=held_m)
                    hx["rows_used"] = [{"row": x["rid"], "verdict": x.get("cv")} for x in present if x["mol"] in held_m]
                    out.append(hx)
            if not mem:
                continue
            need, hits = list(cneed), []
            if r["sex"]:
                if "sex" not in p:
                    need.append("sex")
                elif p["sex"] != r["sex"]:
                    continue
            if tab == "5_drug_drug":
                rule = r["rule"]
                if "one object and one interacting" in rule:
                    o = sorted({x["mol"] for x in mem if x["role"] in ("object", "either")})
                    i = sorted({x["mol"] for x in mem if x["role"] in ("interacting", "either")})
                    pair = [(a, b) for a in o for b in i if a != b]
                    if not pair:
                        continue
                    hits = sorted(set(pair[0]))
                elif ">=3" in rule:
                    hits = sorted({x["mol"] for x in mem})
                    if len(hits) < 3:
                        continue
                else:
                    hits = sorted({x["mol"] for x in mem})
                    if len(hits) < 2:
                        continue
                    if "chronic kidney disease" in rule:
                        v = p.get("egfr", p.get("crcl"))
                        if v is None:
                            need.append("eGFR or CrCl")
                        elif v >= 60:
                            continue
            else:
                hits = sorted({x["mol"] for x in mem})
                if tab == "3_drug_disease":
                    cond = (r["condition"] or "").lower()
                    words = [w for w in re.findall(r"[a-z]{5,}", cond) if w not in ("history", "disease", "with", "chronic", "acute", "patients")]
                    dx = p.get("dx_text") or ""
                    if p.get("diagnoses") is None:
                        # diagnoses not given: one pending item per set of medicines, naming the conditions the criteria list
                        pend.setdefault(tuple(hits), []).append((r, (r["condition"] or "").strip()))
                        continue
                    elif not words or not any(w in dx for w in words[:6]):
                        continue
            # a criterion that excludes a route or a regimen does not apply when the request shows it
            mem = [x for x in mem if not ("no_local" in x.get("flags", []) and curd[x["mol"]].get("local")) and
                   not ("basal_insulin" in x.get("flags", []) and any(n in names for n in BASAL_INSULINS))]
            if not mem:
                continue
            top = sorted(mem, key=lambda x: (0 if x["rec"].lower().startswith("avoid") else 1, x["rec"]))[0]
            rec = top["rec"]
            avoid = rec.lower().startswith("avoid")
            grade = ("major" if top["strength"].lower().startswith("strong") else "moderate") if avoid else "minor"
            # criteria that depend on duration, dose or indication, or on a kidney-function cut-off, cannot be applied without that input
            hard = list(need)
            if tab != "3_drug_disease":
                hits = sorted({x["mol"] for x in mem}) if (tab != "5_drug_drug" or ">=3" not in r["rule"] and "one object" not in r["rule"]) else hits
                if tab == "5_drug_drug" and ">=3" in r["rule"] and len({x["mol"] for x in mem}) < 3:
                    continue
            quals = sorted({q for x in mem for q in x.get("qualifiers", [])})
            rl = next((x["renal_lt"] for x in mem if x.get("renal_lt")), None)
            if rl:
                val = p.get(rl[0], p.get("egfr" if rl[0] == "crcl" else "crcl"))
                if val is None:
                    need.append("eGFR or CrCl")
                elif val >= rl[1]:
                    continue
            if quals:
                # (duration, dose, indication, formulation named in the criterion): the request cannot decide it, so the item
                # is review with the condition in needs and no grade
                need += quals
                hard += quals
                cneed = cneed + quals
            capped = False
            if avoid and not (all(x.get("cv") == "agreed" for x in mem) and r.get("cv") in (None, "agreed")):
                grade, capped = "minor", True
            key = (tuple(hits), tab, r["group"] if tab != "2_pim_independent" else rec[:20])
            if key in seen:
                continue
            seen.add(key)
            act = "avoid" if avoid else "use with caution" if "caution" in rec.lower() else "review"
            if cneed:
                act = "review: " + act + " (only if the condition named in needs is met)"
            why = "AGS Beers criteria (age %g): %s." % (age, _cut(rec, 140))
            if quals:
                why += " The criterion depends on %s, which the request does not show." % " and ".join(quals)
            if capped:
                act, why = "review: " + act, _unch(why)
            bx = item("older_adult", hits, grade if not hard else None, act, why, dict(r, cv=("agreed" if (avoid and not capped) else
                                                                                                   (top.get("cv") if avoid else r.get("cv")))),
                      needs=sorted(set(need)), beers_table=tab, quality_of_evidence=top["quality"],
                      strength_of_recommendation=top["strength"], recommendation=rec,
                      class_member=top.get("basis") != "named in quote")
            ru = [{"row": x["rid"], "verdict": x.get("cv")} for x in mem] + [{"row": r.get("rid"), "verdict": r.get("cv")}]
            bx["rows_used"] = ru
            if avoid and any(u["verdict"] not in ("agreed", None) for u in ru):
                bx["independent_check"] = "unverified"
            out.append(bx)
        for hits, lst in sorted(pend.items()):
            conds = []
            for _, c in lst:
                if c and c not in conds:
                    conds.append(c)
            out.append(item("older_adult", list(hits), None, "needs diagnoses",
                            "AGS Beers criteria list conditions in which %s %s to be avoided or used with caution%s; no diagnoses were given." % (
                                " and ".join(hits), "is" if len(hits) == 1 else "are", " (" + _cut("; ".join(conds), 160) + ")" if conds else ""),
                            lst[0][0], needs=["diagnoses"], beers_table="3_drug_disease", conditions=conds[:12]))
        out.sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out[:40]

    def acb(self, cur, p):
        rows, seen_a = [], set()
        for m in cur:  # each molecule counts once, however many lines name it
            if m["name"] in self.d["acb"] and m["name"] not in seen_a:
                seen_a.add(m["name"])
                rows.append((m["name"], self.d["acb"][m["name"]]))
        total = sum(r["score"] for _, r in rows)
        d = {"total": total, "members": [{"drug": n, "score": r["score"]} for n, r in rows], "items": []}
        if total >= 3:
            top = max(rows, key=lambda x: x[1]["score"])[1]
            age = p.get("age_years")
            older = age is not None and age >= 65
            d["items"].append(item("anticholinergic", [n for n, _ in rows], "moderate" if older else "minor", "review",
                                   "Anticholinergic Cognitive Burden total is %d (3 or more is the usual flag for clinical "
                                   "relevance)%s." % (total, "" if older else "; graded minor because the patient is under 65 or the age was not given"),
                                   top, needs=() if age is not None else ("age",), total=total,
                                   scores={n: r["score"] for n, r in rows}))
        return d

    def qt(self, cur, p):
        qd = self.d["qt"]
        mem, seen_q = [], set()
        for m in cur:
            if m["name"] in qd and m["name"] not in seen_q and not self.qt_dose(qd[m["name"]]):  # the same medicine on two lines counts once
                seen_q.add(m["name"])
                mem.append((m["name"], qd[m["name"]]))
        items = []
        known = [n for n, r in mem if r["risk_class"] in ("known_risk_label", "possible_risk_label")]
        if not mem:
            return {"drugs": [], "tisdale": None, "items": []}
        needs = []
        if "qtc_ms" not in p:
            needs.append("QTc")
        if "potassium" not in p:
            needs.append("potassium")
        if "magnesium_mmol_l" not in p:
            needs.append("magnesium")
        top = sorted(mem, key=lambda x: ({"known_risk_label": 0, "possible_risk_label": 1}.get(x[1]["risk_class"], 2), x[0]))[0]
        tis = self.tisdale(known, p, cur)
        grade = None
        # moderate needs every row it counts to be agreed; a held or unchecked row gives at most minor
        agreed_all = bool(known) and all(r.get("cv") == "agreed" for n, r in mem if n in known)
        if len(known) >= 2:
            grade = "moderate" if agreed_all else "minor"
        elif known and tis["score_min"] is not None and tis["band"] in ("moderate", "high"):
            grade = "moderate" if agreed_all else "minor"
        elif known:
            grade = "minor"
        if tis["band"] in ("moderate", "high"):
            grade = "moderate" if agreed_all else ("minor" if known else grade)
        why = "%d medicine(s) with QT wording in the label (%s)." % (len(mem), ", ".join(n for n, _ in mem))
        held = [n for n, r in mem if r["risk_class"] == "review_only"]
        if held:
            why += " %s: the QT statement was not confirmed by an independent check, so it is shown for review and not counted." % ", ".join(held)
        if tis["score_min"] is not None:
            why += " Tisdale score %s%d (%s band)." % ("at least " if tis["needs"] else "", tis["score_min"], tis["band"])
        items.append(item("qt", [n for n, _ in mem], grade, "monitor ECG, potassium and magnesium" if grade else "review",
                           why, top[1], needs=needs, tisdale=tis, label_classes={n: r["risk_class"] for n, r in mem}))
        return {"drugs": [{"drug": n, "label_class": r["risk_class"]} for n, r in mem], "tisdale": tis, "items": items}

    def tisdale(self, known, p, cur):
        sc = self.d["qt_score"]
        if not sc:
            return {"score_min": None, "band": None, "needs": ["score table"], "points": {}}
        pts, needs = {}, []

        def add(key, cond, need=None):
            if cond is True and key in sc:
                pts[key] = sc[key]["points"]
            elif cond is None and need:
                needs.append(need)
        a = p.get("age_years")
        add("age_ge_68", None if a is None else a >= 68, "age")
        add("female", None if "sex" not in p else p["sex"] == "female", "sex")
        names = {m["name"] for m in cur}
        add("loop_diuretic", any(n in names for n in LOOP_DIURETICS))
        k = p.get("potassium")
        add("k_le_3_5", None if k is None else k <= 3.5, "potassium")
        q = p.get("qtc_ms")
        add("qtc_ge_450", None if q is None else q >= 450, "QTc")
        dx = p.get("dx_text") or ""
        codes = p.get("dx_codes") or []
        if p.get("diagnoses") is None:
            needs.append("diagnoses (acute MI, sepsis, heart failure)")
        else:
            add("acute_mi", bool(re.search(r"myocardial infarction|\bstemi\b|\bnstemi\b", dx)) or any(c.startswith("I21") for c in codes))
            add("sepsis", bool(re.search(r"sepsis|septic", dx)) or any(c[:3] in ("A40", "A41") for c in codes))
            add("heart_failure", bool(re.search(r"heart failure|cardiac failure", dx)) or any(c.startswith("I50") for c in codes))
        if known:
            add("qt_drug_1", True)
            add("qt_drugs_ge_2", len(known) >= 2)
        total = sum(pts.values())
        band = "high" if total >= 11 else "moderate" if total >= 7 else "low"
        ref = sc.get(next(iter(sc)))
        return {"score_min": total, "exact": not needs, "band": band, "points": pts, "needs": sorted(set(needs)),
                "note": "Monitoring score; validated in a cardiac intensive care population only; grade capped at moderate.",
                "source_url": ref["source_url"] if ref else None, "evidence_level": "clinical_study",
                "bands_quote": (self.d["qt_score_bands"].get("bands") or {}).get("quote")}

    PREG_GRADE = {"contraindicated": "contraindicated", "avoid": "major", "caution": "moderate", "no-known-risk": None,
                  "unclassified": None}
    PREG_ACTION = {"contraindicated": "do not use in pregnancy (label)", "avoid": "avoid in pregnancy (label)",
                   "caution": "review the pregnancy section of the label", "no-known-risk": "the label states no known risk (data limited)",
                   "unclassified": "read the label pregnancy wording"}

    def pregnancy(self, cur, p):
        out = []
        pregnant = p.get("pregnant")
        fem = p.get("sex") == "female"
        age = p.get("age_years")
        fertile = (fem and (age is None or 12 <= age <= 55)) or (p.get("sex") is None and age is not None and 12 <= age <= 55)
        tri = p.get("trimester")
        order = ("contraindicated", "avoid", "caution", "no-known-risk", "unclassified")
        for m in cur:
            rows = [r for r in self.d["pregnancy"].get(m["name"], []) if self.fit(r, m) and not self.dose_row(r)]
            rows, unkc = self.split_conds(rows, m, p)
            if pregnant is True:
                for r, cneed in unkc:
                    if r["pclass"] in ("contraindicated", "avoid"):
                        out.append(self.cond_item("pregnancy", m, r, cneed, "label pregnancy wording (%s)" % r["pclass"]))
            if not rows:
                continue
            graded = []
            for x in rows:
                g0 = self.PREG_GRADE[x["pclass"]]
                if x["pclass"] == "caution" and (x.get("harm_basis") or "").strip().lower() in ("animal data", "mechanism"):
                    g0 = "minor"  # animal-only or mechanism-only wording is information, not a moderate pregnancy alert
                g1, capped = crit_gate(g0, x)
                graded.append((RANK.get(g1, 9), order.index(x["pclass"]), 0 if x["rid"].startswith("teratogen_new") else 1, x["quote"],
                               x, g1, capped))
            graded.sort(key=lambda t: t[:4])
            _, _, _, _, r, g, capped = graded[0]
            if pregnant is True:
                a = self.PREG_ACTION[r["pclass"]]
                need = []
                sc = r.get("scope_trimesters") or ""
                why = "%s: label pregnancy wording (%s)" % (m["name"], r["pclass"].replace("-", " "))
                if r["scope"] and r["pclass"] in ("contraindicated", "avoid", "caution"):
                    why += "; the label ties it to: %s" % r["scope"]
                    wk = re.search(r"\bweeks?\b|\bterm\b|\blabou?r\b|\bdeliver", r["scope"], re.I)
                    if wk or (sc and tri is None):
                        # a row scoped to weeks or trimesters, when the request does not decide it: review, no grade
                        need.append("gestational age in weeks" if wk else "pregnancy trimester")
                        g, a, capped = None, "review: the label concern is limited to %s; the request does not show it" % r["scope"], False
                    elif sc and str(tri) not in sc:
                        g, a, capped = None, "the label concern is limited to: " + r["scope"], False
                elif "trimester" not in p and r["pclass"] in ("contraindicated", "avoid"):
                    need.append("pregnancy trimester")  # information only: this row's wording is not tied to a trimester or week, the grade does not depend on it
                if capped:
                    a, why = "review: " + a, _unch(why)
                out.append(item("pregnancy", [m["name"]], g, a, why.rstrip(".") + ".", r, needs=need, trimester=tri,
                                pregnancy_class=r["pclass"], harm_basis=r.get("harm_basis") or None))
            elif pregnant is None and fertile and r["pclass"] in ("contraindicated", "avoid") and not capped:
                out.append(item("pregnancy", [m["name"]], None, "needs pregnancy status",
                                "%s has label wording that bars or advises against use in pregnancy; pregnancy status was not "
                                "given." % m["name"], r, needs=["pregnancy (trimester)"]))
        return out

    LM_GRADE = {"avoid": "major", "alternative preferred": "moderate", "use with caution": "minor", "monitor infant": "minor",
                "compatible": None, "see summary": None, "depends on dose": "moderate", "infant exposure can be high": "moderate"}

    def breastfeeding(self, cur, p):
        out = []
        bf = p.get("breastfeeding")
        fem = p.get("sex") == "female"
        for m in cur:
            rows = [r for r in self.d["lactation"].get(m["name"], []) if self.fit(r, m) and not self.dose_row(r)]
            lm = []
            for r in self.d["lactmed"].get(m["name"], []):
                if not self.fit(r, m) or self.lm_dose(r):
                    continue
                if r.get("conds"):  # the statement is about one formulation; shown not met -> dropped, undecided -> review with needs
                    st_, nd_ = self.cond_state(r, m, p)
                    if st_ == "no":
                        continue
                    if st_ == "unknown":
                        r = dict(r, cond=nd_[0])
                lm.append(r)
            if not rows and not lm:
                continue
            strong = [r for r in rows if r["statement_class"] == "not_recommended"]
            lm_g = lambda x: crit_gate(self.LM_GRADE.get(x["action_stated"]), x)[0]
            lm_agreed_avoid = [x for x in lm if x["action_stated"] == "avoid" and x.get("cv") == "agreed"]
            if bf is True:
                lab = None
                if rows:
                    if strong:
                        r = sorted(strong, key=lambda x: (0 if x.get("cv") == "agreed" else 1, x["quote"]))[0]
                        g, capped = crit_gate("major", r)
                        lab = (g, "avoid while breastfeeding (label)" if not capped else "review: the label says not recommended",
                               r, capped)
                    else:
                        cau = [r for r in rows if r["statement_class"] == "caution"]
                        r = (cau or rows)[0]
                        lab = ("minor" if r["statement_class"] in ("in_milk", "caution") else None,
                               "decide whether to continue nursing or the drug (label)" if cau else "review the lactation section of the label",
                               r, False)
                lmx, lm_need = None, []
                if lm:
                    stated = [x for x in lm if x["action_stated"] != "see summary"] or lm
                    best = sorted(stated, key=lambda x: (RANK.get(lm_g(x), 9), x["record_id"]))[0]
                    act = best["action_stated"]
                    g, capped = crit_gate(self.LM_GRADE.get(act), best)
                    lm_need = []
                    if best.get("cond") and g is not None:
                        # an agreed statement that holds only under a condition the request does not carry
                        g, lm_need = None, [best["cond"]]
                    lmx = (g, "see the LactMed summary" if act == "see summary" else ("review: LactMed says %s only %s" % (act, best["cond"])
                                                                                       if best.get("cond") else "LactMed: " + act), best, capped)
                stated_real = lmx is not None and lmx[2]["action_stated"] != "see summary"
                # LactMed is the primary source: when it states a use, its statement sets the grade and the label is shown beside it
                pick = lmx if stated_real else (lab if lmx is None or (lab is not None and RANK.get(lab[0], 9) <= RANK.get(lmx[0], 9)) else lmx)
                g, a, r, capped = pick
                if lmx and lmx[2]["action_stated"] == "see summary" and lab is None:
                    why = "%s: LactMed has a record for this medicine; read its summary (it is not a safety statement)" % m["name"]
                elif stated_real:
                    why = "%s: LactMed (the primary source) says %s%s" % (m["name"], lmx[2]["action_stated"], (
                        "; the label's lactation wording (%s) is shown beside it" % lab[2]["statement_class"].replace("_", " ")) if lab else "")
                else:
                    why = "%s: %s%s" % (m["name"], "label lactation wording (%s)" % lab[2]["statement_class"].replace("_", " ") if lab
                                        else "LactMed summary of use",
                                        "; LactMed says %s" % lmx[2]["action_stated"] if lab and lmx else "")
                if capped:
                    why = _unch(why)
                d = item("breastfeeding", [m["name"]], g, a, why.rstrip(".") + ".", r, needs=lm_need if (lmx and pick is lmx) else ())
                if lab:
                    d["label"] = dict(src(lab[2]), grade=lab[0], statement_class=lab[2]["statement_class"])
                if lmx:
                    x = lmx[2]
                    d["lactmed"] = dict(src(x), grade=lmx[0], action=x["action_stated"], record_id=x["record_id"],
                                        last_revision=x["last_revision"], summary=x["quote"] if x["action_stated"] == "see summary" else None)
                    if x.get("read_note"):
                        d["lactmed"]["read_note"] = x["read_note"]
                    if len(lm) > 1:
                        d["lactmed"]["records"] = len(lm)
                if lab and lmx:
                    d["grade_note"] = ("The label and LactMed are both shown; LactMed, the primary source, sets the grade." if stated_real
                                       else "The label and LactMed are both shown; the more cautious sets the grade.")
                # a row whose quote tells the reader to stop or avoid nursing is never shown below moderate. When the item came out
                # minor or without a grade, it is review, grade null, and the quote that says so is shown.
                if d["grade"] in (None, "minor"):
                    stops = [("label", x, st_[0]) for x in rows for st_ in [stop_nursing_sentences(x["quote"])] if st_]
                    stops += [("LactMed", x, (stop_nursing_sentences((x.get("quote") or "") + " " + (x.get("action_sentence") or "")) or [x.get("quote") or ""])[0])
                              for x in lm if x["action_stated"] in ("avoid", "alternative preferred")
                              or (x["action_stated"] in ("see summary", "use with caution", "monitor infant", "compatible")
                                  and stop_nursing_sentences((x.get("quote") or "") + " " + (x.get("action_sentence") or "")))]
                    if stops:
                        who, x, sent = sorted(stops, key=lambda t: (0 if t[1].get("cv") == "agreed" else 1, 0 if t[0] == "label" else 1,
                                                                    t[1].get("rid") or t[1].get("record_id") or ""))[0]
                        d["was_grade"], d["was_action"] = d["grade"], d["action"]
                        d["grade"] = None
                        d["action"] = "review: the %s tells the reader to stop nursing (quote shown); not graded" % who
                        d["why"] = ("%s: the %s says to stop or avoid nursing while on this medicine (\"%s\"). This item is not shown below moderate; it "
                                    "is shown for review and the quote is the evidence." % (m["name"], who, sent.strip()[:240]))
                        d.update(src(x))
                        d["rows_used"] = [{"row": x.get("rid") if x.get("rid") is not None else x.get("record_id"), "verdict": x.get("cv")}]
                        d["stop_nursing_wording"] = {"source": who, "sentence": sent.strip()[:400]}
                        if who == "label":
                            d["label"] = dict(src(x), grade=None, statement_class=x["statement_class"])
                out.append(d)
            elif bf is None and fem and ([r for r in strong if r.get("cv") == "agreed"] or lm_agreed_avoid):
                r = [r for r in strong if r.get("cv") == "agreed"][0] if [r for r in strong if r.get("cv") == "agreed"] else lm_agreed_avoid[0]
                out.append(item("breastfeeding", [m["name"]], None, "needs breastfeeding status",
                                "%s has wording that advises against use while breastfeeding; breastfeeding status "
                                "was not given." % m["name"], r, needs=["breastfeeding"]))
        return out

    # ------------------------------------------------------------------ stacks
    def stacks(self, cur, p):
        """Stack items (serotonin load, CNS depressants, bleeding, potassium, triple whammy). a stack uses the member rows
        by their own verdict. A member whose row is held is never counted, never makes an item major or moderate, and is shown as a review
        item; a major item needs the rule and every member it rests on to be agreed; independent_check on an item is agreed only when every
        row it rests on is agreed."""
        out = []
        names = {m["name"]: m for m in cur}
        S = self.d["stacks"]

        def members(stack):
            return [r for r in S.get(stack, []) if r["drug"] in names and not self.dose_row(r)]

        def counted(stack):
            return [r for r in members(stack) if r.get("cv") in ("agreed", "unverified", None)]

        def held(stack):
            return sorted({r["drug"] for r in members(stack) if r.get("cv") == "held"})

        def cls(n):
            return self.class_of.get(n, set())

        def used(rs, rule=None):
            u = [{"row": r.get("rid"), "verdict": r.get("cv")} for r in rs]
            if rule is not None:
                u.append({"row": "stackrule", "verdict": rule})
            return u

        def verdict(rs, rule=None):
            vs = [r.get("cv") for r in rs] + ([rule] if rule is not None else [])
            return "agreed" if vs and all(v == "agreed" for v in vs) else ("held" if "held" in vs else "unverified")

        def held_item(stack, label, hd, others):
            if hd and others:
                x = item("stacks", sorted(set(hd) | set(others)), "minor", "review",
                         "%s: the label wording for %s was not confirmed by the independent check, so it is not counted toward %s and is shown for review "
                         "only." % (label, " and ".join(hd), label), S[stack][0] if S.get(stack) else {}, needs=(), stack=label, members=sorted(set(hd) | set(others)),
                         held_members=list(hd))
                x["independent_check"] = "held"
                x["rows_used"] = used([r for r in members(stack) if r["drug"] in hd])
                out.append(x)

        sero_all = counted("serotonergic_load")
        ds = sorted({r["drug"] for r in sero_all})
        if len(ds) >= 2:
            x = item("stacks", ds, "moderate", "review", "%d medicines with serotonin-syndrome wording in their labels." % len(ds),
                     sero_all[0], needs=(), stack="serotonin", members=ds)
            x["independent_check"] = verdict(sero_all)
            x["rows_used"] = used(sero_all)
            out.append(x)
        held_item("serotonergic_load", "serotonin load", held("serotonergic_load"), ds)
        sr = self.d.get("stack_rules") or {}
        off = {k for k, v in sr.items() if v == "off"}

        def rule_row(key, row):
            return dict(row, cv=sr.get(key) or "unverified")
        cns_c = counted("cns_depressant_load")
        cns_a = [r for r in cns_c if r.get("cv") == "agreed"]
        opi = sorted({r["drug"] for r in cns_a if "opioid" in cls(r["drug"])})
        ben = sorted({r["drug"] for r in cns_a if "benzodiazepine" in cls(r["drug"])})
        if opi and ben and "cns_depressant" in off:
            opi = ben = []
        if opi and ben:
            bw = [r for r in cns_c if r["drug"] in opi + ben and r["section"] == "boxed_warning"]
            r = rule_row("cns_depressant", next((x for x in S["cns_depressant_load"] if x["section"] == "boxed_warning"), S["cns_depressant_load"][0]))
            mrows = [x for x in cns_a if x["drug"] in opi + ben]
            ok = r["cv"] == "agreed"
            x = item("stacks", opi + ben, "major" if ok else "minor",
                     "avoid, or limit use and duration; monitor breathing and sedation" if ok else "review",
                     "Opioid with a benzodiazepine: the labels carry a boxed warning for this combination." + ("" if ok else UNCHECKED), r,
                     needs=(), stack="cns_depressant", boxed_warning=bool(bw), members=opi + ben,
                     other_quotes=[src(y) for y in bw[1:3]])
            x["independent_check"] = verdict(mrows, r["cv"])
            x["rows_used"] = used(mrows, r["cv"])
            if x["independent_check"] != "agreed":
                x["grade"], x["action"] = "minor", "review"
            out.append(x)
            counted_ds = sorted({y["drug"] for y in cns_c})
        else:
            counted_ds = sorted({y["drug"] for y in cns_c})
            if len(counted_ds) >= 2:
                x = item("stacks", counted_ds, "moderate", "review", "%d medicines that depress the central nervous system." % len(counted_ds),
                         cns_c[0], needs=(), stack="cns_depressant", members=counted_ds)
                x["independent_check"] = verdict(cns_c)
                x["rows_used"] = used(cns_c)
                out.append(x)
        held_item("cns_depressant_load", "central nervous system depressants", held("cns_depressant_load"), counted_ds)
        bl = counted("bleeding_load")
        bdrugs = sorted({r["drug"] for r in bl})
        anticoag = [d for d in bdrugs if "anticoagulant" in cls(d)]
        others = [d for d in bdrugs if d not in anticoag]
        if (anticoag and others) or len(bdrugs) >= 3:
            qrow = next((r for r in bl if any(o in (r.get("quote") or "").lower() for o in bdrugs if o != r["drug"])), None)
            if qrow is None:  # no row names another member: show the row of the anticoagulant, whose own label sentence is about its own bleeding risk
                qrow = next((r for r in bl if r["drug"] in anticoag), bl[0])
            x = item("stacks", bdrugs, "moderate", "review bleeding risk",
                     "%d medicines that raise bleeding risk (an anticoagulant with another bleeding-risk medicine, or three or more)." % len(bdrugs),
                     qrow, needs=(), stack="bleeding", members=bdrugs)
            x["independent_check"] = verdict(bl)
            x["rows_used"] = used(bl)
            out.append(x)
        held_item("bleeding_load", "bleeding load", held("bleeding_load"), bdrugs)
        pk = counted("potassium_raisers")
        pdrugs = sorted({r["drug"] for r in pk})
        if len(pdrugs) >= 2 and "potassium" not in off:
            nd = [] if "potassium" in p else ["potassium"]
            g = "moderate"
            why = "%d medicines that can raise potassium." % len(pdrugs)
            rk = rule_row("potassium", S["potassium_raisers"][0])
            pka = [r for r in pk if r.get("cv") == "agreed"]
            allag = len(pka) == len(pk) and rk["cv"] == "agreed"
            if p.get("potassium") is not None and p["potassium"] >= 5.0:
                why += " Potassium given is %g mmol/L." % p["potassium"]
                g = "major" if allag else "minor"
                if g == "minor":
                    why += UNCHECKED
            x = item("stacks", pdrugs, g, "monitor potassium and kidney function", why, rk, needs=nd,
                     stack="potassium", members=pdrugs)
            x["independent_check"] = verdict(pk, rk["cv"])
            x["rows_used"] = used(pk, rk["cv"])
            out.append(x)
        held_item("potassium_raisers", "potassium raisers", held("potassium_raisers"), pdrugs)
        tw = counted("triple_whammy")
        roles = {}
        for r in tw:
            roles.setdefault(r["role"], set()).add(r["drug"])
        # class lists fill roles the table rows do not name
        for n in names:
            c = cls(n)
            if "ace_inhibitor" in c or "arb" in c:
                roles.setdefault("raas", set()).add(n)
            if "nsaid" in c:
                roles.setdefault("nsaid", set()).add(n)
            if "diuretic" in c:
                roles.setdefault("diuretic", set()).add(n)
        if "triple_whammy" not in off and all(roles.get(k) for k in ("raas", "nsaid", "diuretic")):
            ds = sorted(set().union(*[roles[k] for k in ("raas", "nsaid", "diuretic")]))
            nd = [] if "egfr" in p or "crcl" in p else ["eGFR or CrCl"]
            rt = rule_row("triple_whammy", S["triple_whammy"][0])
            ok = rt["cv"] == "agreed" and all(r.get("cv") == "agreed" for r in tw)
            x = item("stacks", ds, "major" if ok else "minor", "avoid the three together, or monitor kidney function closely" if ok else "review",
                     "An NSAID, an ACE inhibitor or ARB, and a diuretic together (the 'triple whammy') raise the risk of acute kidney injury." +
                     ("" if ok else UNCHECKED), rt, needs=nd, stack="triple_whammy",
                     members={k: sorted(roles[k]) for k in ("raas", "nsaid", "diuretic")})
            x["independent_check"] = verdict(tw, rt["cv"])
            x["rows_used"] = used(tw, rt["cv"])
            out.append(x)
        return out

    # ------------------------------------------------------------------ pharmacogenomics
    def phenotype(self, g):
        """A genotype entry -> (phenotype text, activity score or None, source row or None, how)."""
        ph, act, row = g.get("phenotype"), None, None
        gene = g.get("gene") or ""
        if ph and gene.startswith("HLA") and not ph.upper().startswith("HLA"):
            ph = gene + ph if ph.startswith("*") else ph
        if g.get("diplotype"):
            row = self.d["diplo"].get("%s|%s" % (gene, g["diplotype"]))
            if row is None and "/" in g["diplotype"]:
                a, b = g["diplotype"].split("/", 1)
                row = self.d["diplo"].get("%s|%s/%s" % (gene, b, a))
            if row is None:
                row = self._diplo_alias(gene, g["diplotype"])
            if row:
                sc = row.get("activity_score") or None
                return row["phenotype"], sc if sc and re.match(r"[\d\u2265]", sc) else None, row, "diplotype"
        if ph:
            return ph, None, None, "phenotype"
        if g.get("result") and gene.startswith("HLA") and g.get("phenotype"):
            return g["phenotype"], None, None, "allele"
        return None, None, None, None

    REF_WORDS = {"*1", "wildtype", "wt", "normal", "reference", "ref", "wild-type"}

    @classmethod
    def _aliases(cls, part):
        t = part.strip().lower()
        out = {re.sub(r"\s+", "", t)}
        m = re.search(r"\(([^)]*)\)", t)
        if m:
            out.add(re.sub(r"\s+", "", m.group(1)))
        out.add(re.sub(r"\s+", "", re.sub(r"\([^)]*\)", "", t)))
        if "reference" in out:
            out |= cls.REF_WORDS
        return {x for x in out if x}

    def _diplo_alias(self, gene, text):
        """A diplotype as a lab writes it (a different order, a star name, "wild type", no brackets) -> the table row or None."""
        if getattr(self, "_dix", None) is None:
            idx = {}
            for k, row in self.d["diplo"].items():
                g_, _, dip = k.partition("|")
                if "/" not in dip:
                    continue
                a, b = dip.split("/", 1)
                for x in self._aliases(a):
                    for y in self._aliases(b):
                        idx.setdefault((g_, x, y), row)
                        idx.setdefault((g_, y, x), row)
            self._dix = idx
        t = re.sub(r"^\s*" + re.escape(gene) + r"\s*", "", text or "", flags=re.I)
        parts = t.split("/")
        if len(parts) != 2:
            return None
        for x in self._aliases(parts[0]) | ({"*1"} if parts[0].strip().lower() in self.REF_WORDS else set()):
            for y in self._aliases(parts[1]) | ({"*1"} if parts[1].strip().lower() in self.REF_WORDS else set()):
                row = self._dix.get((gene, x, y))
                if row is not None:
                    return row
        return None

    @staticmethod
    def _norm_ph(s):
        s = (s or "").lower().replace("metaboliser", "metabolizer").strip()
        s = {"pm": "poor metabolizer", "im": "intermediate metabolizer", "nm": "normal metabolizer",
             "um": "ultrarapid metabolizer", "rm": "rapid metabolizer", "poor": "poor metabolizer",
             "intermediate": "intermediate metabolizer", "normal": "normal metabolizer",
             "ultrarapid": "ultrarapid metabolizer", "rapid": "rapid metabolizer",
             "ultra-rapid metabolizer": "ultrarapid metabolizer", "ultra rapid metabolizer": "ultrarapid metabolizer"}.get(s, s)
        return s

    def pgx(self, cur, p):
        gens = p.get("genotypes") or []
        out = {"status": "no_genotype_given" if not gens else "checked", "items": [], "phenoconversion": []}
        if not gens:
            return out
        by_gene = {}
        for g in gens:
            by_gene.setdefault(g["gene"], []).append(g)
        names = {m["name"] for m in cur}
        done = set()
        self._p = p
        for m in cur:
            for key, rules in self.d["pgx_rules"].items():
                gene, drug = key.split("|", 1)
                if drug != m["name"]:
                    continue
                done.add((gene, drug))
                if gene not in by_gene:
                    out["items"].append(item("pgx", [drug], None, "needs %s result" % gene,
                                             "A CPIC guideline covers %s and %s; no %s result was given." % (drug, gene, gene),
                                             rules[0], needs=["%s genotype or phenotype" % gene], gene=gene))
                    continue
                for g in by_gene[gene]:
                    out["items"].append(self._pgx_one(m, g, rules, names, out, by_gene))
        out["items"].sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out

    def _other_gene(self, rows, by_gene):
        """Keep the rows whose condition on another gene fits what was given. -> (rows, needs)."""
        keep, asked = [], set()
        for r in rows:
            cond = (r.get("other") or "").strip()
            if not cond:
                keep.append(r)
                continue
            gene2, _, want = cond.partition(":")
            gene2, want = gene2.strip().upper(), want.strip().lower()
            given = by_gene.get(gene2)
            if given:
                got = [self._norm_ph(self.phenotype(x)[0]) for x in given]
                if any(want == x or want.replace("hla-", "") == x.replace("hla-", "") for x in got):
                    keep.append(r)
            elif want.startswith("no ") and "result" in want:
                keep.append(r)
                asked.add(gene2)
        rest_has = {(x["action"], x["population"]) for x in keep}
        need = []
        if len(rest_has) > 1 or any((r.get("other") or "") for r in keep):
            others = sorted({(r.get("other") or "").split(":")[0].strip().upper() for r in rows if r.get("other")} - set(by_gene))
            need = ["%s genotype or phenotype" % g2 for g2 in others if g2]
        return keep, need

    def _choose(self, rows, drug, gene):
        """The most cautious recognised recommendation of the rows (the general population first)."""
        scored = []
        for r in rows:
            g, a, known = self._pgx_grade2(r)
            scored.append((0 if r["population"] in ("general", "") else 1, 0 if known else 1, RANK.get(g, 9), r["action"], r, g, a))
        known = [x for x in scored if x[1] == 0] or scored
        pop = [x for x in known if x[0] == 0] or known
        pick = sorted(pop, key=lambda x: (x[2], x[3]))[0]
        return pick[4], pick[5], pick[6]

    def _pgx_grade2(self, row):
        g, a = self._pgx_grade(row)
        return g, a, (row.get("rec_class") or "other") not in ("other",)

    @staticmethod
    def _pgx_grade(row):
        """The grade of one guideline row, from its recommendation class (read once, sentence by sentence and negation-aware, when the
        pack was built) and its strength. Avoid and contraindicated need an independent check that agreed with this exact row; a row
        that was not agreed is review, at most minor. Never read from keywords of the whole text here."""
        cls = row.get("rec_class") or "other"
        st = (row.get("cpic_strength") or "").strip().lower()
        strong = st in ("strong", "moderate", "label")
        if cls == "none":
            return None, "no recommendation"
        if cls == "standard":
            return None, "standard dosing"
        if cls in ("avoid", "contraindicated", "do_not_use") and st == "optional":
            # an "avoid" the guideline itself grades Optional is a suggestion to consider an alternative, not an avoid
            g1, capped = crit_gate("moderate", row)
            return g1, "consider an alternative (the guideline's strength for this recommendation is Optional)"
        if cls in ("avoid", "contraindicated", "do_not_use"):
            g = "contraindicated" if cls in ("contraindicated", "do_not_use") else "major"
            g1, capped = crit_gate(g, row)
            if capped:
                return g1, "review the guideline recommendation (not graded: it was not confirmed by an independent check)"
            return g, "do not use (guideline, strength %s)" % (row.get("cpic_strength") or "not stated") if cls == "do_not_use" else (
                "contraindicated (label)" if cls == "contraindicated" else (
                "avoid; use the alternative the guideline names" if re.search(r"alternative|use prasugrel|use ticagrelor", row.get("action") or "", re.I) else "avoid"))
        if cls == "alternative":
            return ("moderate" if strong else "minor"), "consider an alternative (guideline strength: %s)" % (row.get("cpic_strength") or "not stated")
        if cls == "adjust":
            return ("moderate" if strong else "minor"), "adjust the dose (guideline strength: %s)" % (row.get("cpic_strength") or "not stated")
        return "minor", "review the recommendation"

    def _pgx_one(self, m, g, rules, names, out, by_gene_all):
        ph, act, drow, how = self.phenotype(g)
        gene, drug = g["gene"], m["name"]
        if ph is None:
            was = g.get("diplotype") or g.get("result") or g.get("phenotype")
            return item("pgx", [drug], None, "needs phenotype",
                        ("The %s entry %r could not be read as a diplotype of the guideline table or as a phenotype; send a phenotype such as "
                         "'Poor Metabolizer' or a diplotype such as '*1/*4'." % (gene, was)) if was else
                        "The %s entry has no usable diplotype or phenotype." % gene,
                        rules[0], needs=["%s diplotype or phenotype" % gene], gene=gene)
        eff, conv, shift = ph, None, False
        norm = self._norm_ph(ph)
        enz_gene = gene.upper()
        # phenoconversion: only wording that a published guideline states, or (as information, no shift) a strong or
        # moderate inhibitor of the same enzyme in the FDA role table
        for pc in self.d["pheno"]:
            if pc["gene"] == gene and pc["inhibitor"] in names and pc["inhibitor"] != drug and \
                    self._norm_ph(pc["before"]) in (norm, "any"):
                conv, shift = pc, "metabolizer" in pc["after"].lower()
                break
        if conv is None:
            for pc in self.d["pheno"]:
                if pc["gene"] != gene or not pc["inhibitor"].startswith("any") or \
                        drug not in ((pc.get("how") or "") + " " + (pc.get("after") or "")).lower():
                    continue
                for x in sorted(names):
                    if x == drug:
                        continue
                    for rr, role in self._roles(x):
                        if rr["enz"].upper() == enz_gene and role in ("strong inhibitor", "moderate inhibitor") and (
                                "moderate" in pc["strength"] or role == "strong inhibitor"):
                            conv = dict(pc, inhibitor=x, strength=role.split()[0])
                            break
                    if conv:
                        break
                if conv:
                    break
        if conv is None:
            for x in sorted(names):
                if x == drug:
                    continue
                for rr, role in self._roles(x):
                    if rr["enz"].upper() == enz_gene and role in ("strong inhibitor", "moderate inhibitor"):
                        conv = {"inhibitor": x, "after": None, "gene": gene, "before": ph, "strength": role.split()[0],
                                "source_url": rr["source_url"], "quote": rr["quote"], "evidence_level": rr["evidence_level"],
                                "fetched": rr["fetched"],
                                "how": "%s is a %s of %s (FDA table). An inhibitor can make the effective phenotype lower than "
                                       "the genotype shows. V6 does not compute the effective phenotype; the recommendation "
                                       "below is for the genotype given." % (x, role, gene)}
                        break
                if conv:
                    break
        sel = [r for r in rules if self._norm_ph(r["phenotype"]) == norm]
        if act is not None and sel:
            exact = [r for r in sel if (r["activity_score"] or "").strip() in (str(act), str(act).rstrip("0").rstrip("."))]
            sel = exact or sel
        if not sel:
            sel = [r for r in rules if norm and self._norm_ph(r["phenotype"]).startswith(norm.split()[0])]
        sel, other_need = self._other_gene(sel, by_gene_all)
        note = None
        worse = []
        if conv is not None:
            note = {"gene": gene, "inhibitor": conv["inhibitor"], "from": ph, "to": conv["after"],
                    "strength": conv.get("strength"), "source_url": conv.get("source_url"), "quote": conv.get("quote"),
                    "evidence_level": conv.get("evidence_level"),
                    "how": conv.get("how_to_apply") or conv.get("how")}
            out["phenoconversion"].append(note)
            if shift:
                alt = [self._norm_ph(x) for x in re.split(r" or ", conv["after"].strip())]
                alt = [a if a.endswith("metabolizer") else a + " metabolizer" for a in alt]
                worse, _ = self._other_gene([r for r in rules if self._norm_ph(r["phenotype"]) in alt], by_gene_all)
        if not sel:
            return item("pgx", [drug], None, "no guideline row for this phenotype",
                        "The CPIC guideline for %s and %s has no row for %s." % (drug, gene, ph), rules[0], needs=other_need,
                        gene=gene, phenotype=ph, phenoconversion=note)
        r, grade, action = self._choose(sel, drug, gene)
        if worse and conv is not None and shift:
            wr, wg, wa = self._choose(worse, drug, gene)
            if RANK.get(wg, 9) < RANK.get(grade, 9):
                # the shift of phenotype by an inhibitor is a class effect: the grade it can set is capped at moderate
                grade, action, r = "moderate" if wg in ("contraindicated", "major") else wg, wa, wr
        fda = [x for x in self.d["fda_bio"].get(drug, []) if gene.split("-")[0].lower() in x["biomarker"].lower()]
        new_need = []
        if grade is not None and re.search(r"na[iï]ve|new to (the )?(drug|therapy|treatment)|not (previously|yet) (used|taken|treated)", r.get("action") or "", re.I):
            # the guideline row is for a patient who is new to the drug: a patient already taking it is handled differently
            ns = self._start_state(dict(m, as_of=self._p["as_of"]))
            if ns is None:
                grade, action, new_need = None, "review: the guideline row is for a patient who is new to the drug", ["whether the patient is new to %s (not yet started)" % drug]
            elif ns is False:
                grade, action = "minor", "review: the patient already takes %s; the guideline row for a patient new to the drug does not apply as written" % drug
        d = item("pgx", [drug], grade, action,
                 "%s %s: %s recommendation for %s%s." % (
                     gene, ph, "label" if r.get("cpic_strength") == "label" else "CPIC", drug, (" (a published guideline records a lower effective phenotype with %s)" if shift else
                                      " (%s is co-listed; see the phenoconversion note)") % conv["inhibitor"] if conv else ""),
                 dict(r, quote=r["quote"], source_url=r["source_url"]), needs=list(other_need) + new_need, gene=gene, phenotype=ph,
                 effective_phenotype=conv["after"] if (conv and shift) else ph, activity_score=act, input_kind=how,
                 recommendation=r["action"], cpic_strength=r["cpic_strength"], guideline=r["guideline"],
                 guideline_url=r["guideline_url"], phenoconversion=note)
        if fda:
            d["label"] = {"quote": fda[0]["quote"], "source_url": fda[0]["source_url"], "evidence_level": fda[0]["evidence_level"]}
        return d

    # ------------------------------------------------------------------ timing
    def timing(self, meds, p, base_alerts):
        T = self.d["timing"]
        out = {"status": "checked" if T else "label_wording_only", "items": [], "windows_computed": False}
        if not T:
            return out
        stopped = [m for m in meds if m["stopped"]]
        ahead = [m for m in meds if m["current"]]
        base = {}
        for a in base_alerts or []:
            k = frozenset((str(a.get("name_a", "")).lower(), str(a.get("name_b", "")).lower()))
            if k not in base or RANK.get(a["grade"], 9) < RANK.get(base[k]["grade"], 9):
                base[k] = a
        found = {}

        def put(it, key):
            cur = found.get(key)
            if cur is None:
                found[key] = it
                return
            # a label wait for the pair comes before a computed window; then the higher grade
            def _lab(x):
                return "label_days" in x and x["action"] != "label wait is over"
            pi, pc = (not _lab(it)), (not _lab(cur))
            if (pi, RANK.get(it["grade"], 9)) < (pc, RANK.get(cur["grade"], 9)):
                it["other_wording"] = cur.get("other_wording", []) + [{"quote": cur.get("quote"), "source_url": cur.get("source_url")}]
                found[key] = it
            else:
                cur.setdefault("other_wording", []).append({"quote": it.get("quote"), "source_url": it.get("source_url")})

        for s_ in stopped:
            for n in ahead:
                if n["name"] == s_["name"]:
                    continue
                pair = (s_["name"], n["name"])
                start = n["start_date"] or p["as_of"]
                gap = (start - s_["stop_date"]).days if s_["stop_date"] else None
                # 1. a label minimum gap between stopping one medicine and starting another (each row is one pair, with its own wait)
                for r in self._wash.get(pair, []):
                    if gap is None:
                        put(item("timing", pair, None, "needs stop date",
                                 "%s is marked stopped; the label sets a %d-day wait before %s; the stop date was not given." % (
                                     s_["name"], r["days"], n["name"]), r, needs=["stop date of " + s_["name"]],
                                 label_days=r["days"], basis="label wording", computed=False), pair)
                        continue
                    monitor = r["relation"] == "monitor"
                    agreed = r.get("cv") == "agreed"
                    g0 = {"contraindicated": "contraindicated", "not_recommended": "major", "monitor": "minor"}.get(r["relation"])
                    if gap < r["days"]:
                        why = "%s was stopped %d days before %s starts; the label wants %d days: still inside the wait." % (
                            s_["name"], gap, n["name"], r["days"])
                        if monitor:
                            g, act = "minor", "monitor"
                        elif agreed:
                            g, act = g0, "do not start until the label wait is over"
                        else:
                            g, act, why = "minor", "review", _unch(why)
                        put(item("timing", pair, g, act, why, r, needs=(), days_since_stop=gap, label_days=r["days"],
                                 label_relation=r["relation"], basis="label wording", computed=False), pair)
                    else:
                        put(item("timing", pair, None, "label wait is over",
                                 "%s was stopped %d days before %s starts, beyond the %d days the label gives." % (
                                     s_["name"], gap, n["name"], r["days"]), r, needs=(), days_since_stop=gap,
                                 label_days=r["days"], basis="label wording", computed=False), pair)
                # 2. an effect that outlasts the stop date: label wording, induction offset, or five half-lives
                if s_["stop_date"] is None:
                    continue
                d = (p["as_of"] - s_["stop_date"]).days
                if d < 0:
                    continue
                rp = self.role_pair(s_, n)
                ba = base.get(frozenset(pair))
                if rp is None and ba is None:
                    continue
                row = rp[3] if rp else {}
                pg = ba["grade"] if ba else "minor"
                capped = "moderate" if pg in ("contraindicated", "major") else pg
                s_ind_enz = {enzyme_norm(rr["enz"]) for rr, ro in self._roles(s_["name"]) if ro.endswith("inducer")}
                s_inducer = bool(s_ind_enz)
                prod = n["name"] in PRODRUG_ENZ and bool(s_ind_enz & {enzyme_norm(e) for e in PRODRUG_ENZ[n["name"]]})
                if prod:
                    what = "the active metabolite of %s (a prodrug) falls back as the induction wears off, so its effect falls%s" % (
                        n["name"], " (the antiplatelet effect falls)" if n["name"] in ("clopidogrel", "prasugrel") else "")
                    act_ind = "%s: watch for reduced effect" % what
                elif s_inducer:
                    what = "the exposure of %s rises as the induction wears off" % n["name"]
                    act_ind = "%s: watch for higher levels and effects" % what
                else:
                    what = None
                got = False
                for r in T["persistence"].get(s_["name"], []):
                    win = r["high"] if r["high"] is not None else r["low"]
                    if r["kind"] != "explicit" or win is None:
                        continue
                    got = True
                    if d < win:
                        named = n["name"] in (r["quote"] or "").lower()
                        tail = "" if named else " (the label sentence gives a window for the medicine itself, not for %s: it is used here as a computed window)" % n["name"]
                        if s_inducer:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; the label sentence gives about %g days for it to persist%s: %s." % (
                                         s_["name"], d, win, tail, what),
                                     r, needs=(), days_since_stop=d, window_days=win,
                                     basis="label wording" if named else "computed: label window of another statement",
                                     computed=not named, pair_grade_if_current=pg), pair)
                        else:
                            put(item("timing", pair, capped, "treat the interaction as still active",
                                     "%s was stopped %d days ago; the label sentence gives about %g days for it to persist%s." % (
                                         s_["name"], d, win, tail),
                                     r, needs=(), days_since_stop=d, window_days=win,
                                     basis="label wording" if named else "computed: label window of another statement", computed=not named,
                                     pair_grade_if_current=pg), pair)
                for r in T["induction"].get(s_["name"], []):
                    if not r["phase"].startswith("offset") or not s_inducer:
                        continue
                    about = (r["applies_to"] or "").lower() + " " + (r["quote"] or "").lower()
                    if n["name"] in about or "enzyme activit" in about:
                        inferred = False
                    elif "contracepti" in about:
                        continue  # a statement about contraceptive effectiveness only: not read onto another medicine
                    else:
                        inferred = True  # the label sentence is about another medicine
                    got = True
                    if d < r["high_days"]:
                        if inferred:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; %g days is taken from a label sentence that is about %s, "
                                     "so it is an inferred window, not a label statement for %s: %s." % (
                                         s_["name"], d, r["high_days"], "irinotecan" if "irinotecan" in about else "another medicine",
                                         n["name"], what), r, needs=(),
                                     days_since_stop=d, window_days=r["high_days"],
                                     basis="computed: window inferred from a label sentence about another medicine", computed=True,
                                     pair_grade_if_current=pg), pair)
                        else:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; the label gives %g days for its enzyme induction to wear off: %s." % (
                                         s_["name"], d, r["high_days"], what), r, needs=(), days_since_stop=d,
                                     window_days=r["high_days"], basis="label wording", computed=False, pair_grade_if_current=pg), pair)
                if not got:
                    h = T["half_life"].get(s_["name"])
                    if h is not None:
                        out["windows_computed"] = True
                        if d < h["days_5hl"]:
                            put(item("timing", pair, capped, act_ind if s_inducer else "treat the interaction as possibly still active",
                                     "%s was stopped %d days ago; 5 half-lives of its label half-life is %.1f days (computed, not stated by the label)%s." % (
                                         s_["name"], d, h["days_5hl"], ": " + what if s_inducer else ""), h, needs=(), days_since_stop=d,
                                     window_days=h["days_5hl"], basis="computed: 5 x label half-life (INFERRED)", computed=True,
                                     pair_grade_if_current=pg), pair)
                    else:
                        put(item("timing", pair, None, "do not assume the effect has cleared",
                                 "%s was stopped %d days ago and acts on %s; no label wording or half-life is held for it." % (
                                     s_["name"], d, n["name"]), row, needs=["half-life or offset data for " + s_["name"]],
                                 days_since_stop=d, computed=False, pair_grade_if_current=pg), pair)
        # stopped medicine with an effect on a current one, but no stop date
        for s_ in stopped:
            if s_["stop_date"] is not None:
                continue
            for n in ahead:
                pair = (s_["name"], n["name"])
                if n["name"] == s_["name"] or pair in found:
                    continue
                rp = self.role_pair(s_, n)
                ba = base.get(frozenset(pair))
                if (rp is not None or ba is not None) and (s_["name"] in T["persistence"] or s_["name"] in T["induction"] or
                                                           s_["name"] in T["half_life"]):
                    put(item("timing", pair, None, "needs stop date",
                             "%s is marked stopped and acts on %s; how long the effect lasts depends on the stop date, which was not given." % (
                                 s_["name"], n["name"]), rp[3] if rp else {}, needs=["stop date of " + s_["name"]], computed=False,
                             pair_grade_if_current=ba["grade"] if ba else "minor"), pair)
        # a current inducer that was started recently may not yet be at full effect
        for c in ahead:
            for r in T["induction"].get(c["name"], []):
                if r["phase"] not in ("onset_full", "onset_start") or c["start_date"] is None:
                    continue
                d = (p["as_of"] - c["start_date"]).days
                if 0 <= d < r["high_days"]:
                    put(item("timing", [c["name"]], None, "effect may still be building",
                             "%s was started %d days ago; the label says its enzyme induction takes up to %g days to complete (%s)." % (
                                 c["name"], d, r["high_days"], r["applies_to"][:80]), r, needs=(), days_since_start=d,
                             window_days=r["high_days"], basis="label wording", computed=False), (c["name"], "onset"))
        out["items"] = list(found.values())
        for it in out["items"]:
            # the interaction table's alert on the same pair is shown beside the item; it never sets the grade of a timing item
            if len(it["drugs"]) == 2:
                ba = base.get(frozenset(it["drugs"]))
                if ba is not None:
                    it["base_alert"] = {"grade": ba["grade"], "source": "interaction table", "alert_id": ba.get("alert_id")}
        out["items"].sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out

def _op_ok(val, lo, lo_op, hi, hi_op):
    if lo is not None and not (val >= lo if lo_op == ">=" else val > lo):
        return False
    if hi is not None and not (val <= hi if hi_op == "<=" else val < hi):
        return False
    return True


def enzyme_norm(x):
    x = (x or "").upper().replace("CYP3A4/5", "CYP3A").replace("CYP3A4", "CYP3A").replace("CYP3A5", "CYP3A")
    return x.strip()


def enzyme_match(a, b):
    def n(x):
        x = (x or "").upper().replace("CYP3A4/5", "CYP3A").replace("CYP3A4", "CYP3A").replace("CYP3A5", "CYP3A")
        return x.strip()
    return n(a) == n(b)
