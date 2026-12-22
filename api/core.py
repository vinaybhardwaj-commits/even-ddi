"""Pure request logic: validation, resolve -> engine -> answer. No HTTP here.

resolver and engine are injected objects honouring the product interface notes,
so this module is tested against fakes and run against the real packages.
"""
import csv
import hashlib
import json
import os
import sys
import re
import time
from datetime import datetime, timezone

from engine.dosing import Advisor
from engine.emit import scrub
from engine.public import publish
from engine.v4 import DOSE_UNITS, ITEM_FIELDS, RELEASES, RULE_ROUTES, Layers, dose_notes, not_loaded
from engine.v5 import Layer as ProductLayer, not_loaded as v5_not_loaded
from engine.v6 import Layer as V6Layer, not_loaded as v6_not_loaded
from resolver import v6n
from engine import condx
from engine.rxfields import parse_med, _ALIASES as _RX_ALIASES

from . import API_VERSION, SERVICE_VERSION
from . import drconst  # V7 integ: DR product -> constituents (new module)
from . import pulse702 as p702  # 7.0.2: client catalogue, not-a-medicine, stem retry, bar titles
from .unrecognised import STRING_MAX, did_you_mean, redact

MAX_ITEMS = 200
CONFLICT_FORM_CLASS = {"gargle": "gargle", "lozenge": "lozenge"}  # 7.0.2: the resolver's form class of a conflict word
SPELLING_LOOKUPS_MAX = 200  # extra resolver reads per request, made only to fill did_you_mean
GRADE_RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
_BODY_KEYS = {"items", "options", "client_ref", "context"}
_CLIENT_REF = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
LOG_NAME_MAX = 80
LOG_PAIRS_MAX = 200
_ITEM_KEYS = {"line_id", "text", "code", "form", "route", "dose", "status", "start", "stop", "generic_name", "brand_name",
              "prn", "release", "daily_dose", "dose_unit", "origin", "duration"}
ITEM_STATUSES = ("active", "prn", "stopped", "planned", "held")
LINE_ID_MAX = 128
_ISO_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", re.ASCII)
_ISO_DATETIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([01][0-9]|2[0-3]):([0-5][0-9])(:[0-5][0-9])?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?", re.ASCII)
_SP_DT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?", re.ASCII)
_DOSE_NUM = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*", re.ASCII)
ALERT_ID_RECIPE = 2
_OPTION_KEYS = {"min_grade", "include_minor", "v4", "v5", "v6", "grading_flags"}
ALERT_GRADES = ("contraindicated", "major", "moderate")  # minor is information, not an alert
RECORD_LISTS = ("alerts", "information", "ungraded_pairs", "suppressed_pairs")  # the lists of interaction records
_OPTIONAL_STR = ("code", "form", "route", "dose", "origin", "duration")
_NAME_FIELDS = ("generic_name", "brand_name")  # the two name fields of an EMR line: optional, additive


MAX_DEPTH = 32

_SPLIT_HINT = re.compile(r"[+\uff0b&,;|\uff5c/\uff0f\r\n]|\s-\s|\s(?:and|with|plus)\s|"
                         r"(?:^|\W)(?:tab|tabs|tablet|cap|caps|capsule|inj|injection|syp|syrup|susp|[tc]\.)\s*[a-z].*\s(?:tab|tabs|tablet|cap|caps|capsule|inj|injection|syp|syrup|susp|[tc]\.)\s*[a-z]", re.I)
_CATALOG = []
_CATCOMBO = []


def _catalog_combinations():
    """Ingredient sets (frozensets of mol ids) the catalog map names as one product, two or more ingredients; empty without the map."""
    if not _CATCOMBO:
        s = set()
        try:
            cat = _catalog()
            for e in (cat.rows if cat is not None else ()):
                ids = {m for g in e.get("mol_ids") or () for m in g}
                if e.get("status") == "ok" and len(ids) >= 2:
                    s.add(frozenset(ids))
        except Exception:
            s = set()
        _CATCOMBO.append(s)
    return _CATCOMBO[0]


def _catalog():
    """The Even catalog map, loaded once; None when its file is missing."""
    if not _CATALOG:
        try:
            from resolver.catalog import Catalog
            _CATALOG.append(Catalog.load())
        except Exception:
            _CATALOG.append(None)
    return _CATALOG[0]


_FORMCAT = []


def _formcat():
    """The agreed release types of catalog products, loaded once from DDI_FORMULATION_CATALOG; None when not supplied."""
    if not _FORMCAT:
        try:
            _FORMCAT.append(condx.FormCatalog.load())
        except Exception:
            _FORMCAT.append(None)
    return _FORMCAT[0]


_NULL_WORDS = {"none", "nil", "null", "nan", "na", "n/a", "n.a.", "n.a", "-", "--", "---", "\u2013", "\u2014", "\u2212", "none.", "nil.", "not applicable", "no value", "nothing", "."}
_NULL_TOKEN = re.compile(r"(?<![\w])(?:none|nil)(?![\w])", re.I)


def _null_values(it):
    """ (V6 requests only): "None", "nil" and "-" are no value, never a medicine. A name or text field that is only such a word is
    removed; a standalone "none" or "nil" inside a longer text is taken out of it. -> (item, reason or None); a reason means the line holds
    no medicine at all and is skipped with a note."""
    names = ("text", "generic_name", "brand_name") + tuple(k for ks in _RX_ALIASES.values() for k in ks) + ("uid", "drug_code", "code")
    it, seen = dict(it), []
    for k in names:
        v = it.get(k)
        if isinstance(v, str) and "&" in v and k in ("text", "generic_name", "brand_name", "dose", "strength", "dosage", "frequency", "route", "form"):
            v = __import__("html").unescape(v)   # an HTML entity ("&nbsp;", "&amp;") is the character it stands for
            it[k] = v
        if isinstance(v, str):
            t = " ".join(v.split())
            if t.casefold() in _NULL_WORDS or (t and not re.search(r"[^\W_]", t)):
                it.pop(k)
                seen.append(t[:12])
            elif k in ("text", "generic_name", "brand_name") and _NULL_TOKEN.search(t):
                rest = " ".join(_NULL_TOKEN.sub(" ", t).split())
                if rest:
                    it[k] = rest
                else:
                    it.pop(k)
                seen.append(t[:12])
    ident = ("text", "generic_name", "brand_name", "uid", "drug_code", "code") + tuple(_RX_ALIASES["generic"]) + tuple(_RX_ALIASES["brand"])
    if seen and not any(isinstance(it.get(k), str) and it[k].strip() for k in ident):
        return it, "/".join(sorted(set(seen)))
    return it, None


def _pulse_fields(it, rec):
    """/ (V6 requests only): EMR medicine fields. The catalog id (uid, drug_code) is used first, then the
    generic, then the brand, then the free text. The dose comes from rxfields.parse_med and never overrides daily_dose."""
    keys = {k for names in _RX_ALIASES.values() for k in names} | {"uid"}
    if not any(it.get(k) not in (None, "") for k in keys - {"route", "frequency", "dose"}):
        return
    f = {k: it.get(k) for k in keys}
    if not (it.get("generic_name") or "").strip():
        g = next((str(it[k]).strip() for k in _RX_ALIASES["generic"] if isinstance(it.get(k), str) and it[k].strip()), None)
        if g:
            rec["generic_name"] = g
    if not (it.get("brand_name") or "").strip():
        b = next((str(it[k]).strip() for k in _RX_ALIASES["brand"] if isinstance(it.get(k), str) and it[k].strip()), None)
        if b:
            rec["brand_name"] = b
    cat = _catalog() if (it.get("uid") or it.get("drug_code")) else None
    if cat is not None:
        # the catalog id is read first, then the generic, the brand and the text. A catalog row with no generic leaves the fields as they are.
        try:
            r = cat.lookup({"uid": it.get("uid"), "drug_code": it.get("drug_code"), "strength": it.get("strength")})
        except Exception:
            r = None
        if r and r.get("status") == "resolved":
            cg = " + ".join(i["name"] for i in r["ingredients"])
            if rec.get("generic_name") and re.sub(r"[^a-z0-9]+", "", rec["generic_name"].lower()) != re.sub(r"[^a-z0-9]+", "", cg.lower()):
                rec["generic_not_used"] = rec["generic_name"][:60]
            rec["generic_name"] = cg
            rec["catalog_via"] = r["via"]
    dg_ = it.get("dosage")
    if isinstance(dg_, str) and dg_.strip():
        rec["rx_dosage"] = dg_.strip()   # "2 tablets": read by the dose rules (engine.dose_rules)
    st_ = next((str(it[k]).strip() for k in _RX_ALIASES["strength"] if isinstance(it.get(k), str) and it[k].strip()), None)
    if st_:
        rec["strength_text"] = st_   # the brand is read with its strength, as the same text would be
    # the duration field and the catalog's agreed release type, for the condition tables
    dur = next((str(it[k]).strip() for k in _RX_ALIASES["duration"] if isinstance(it.get(k), str) and it[k].strip()), None)
    if dur:
        try:
            d_days = parse_med({"duration": dur}).get("duration_days")
        except Exception:
            d_days = None
        rec["duration_days"], rec["duration_open"], rec["duration_prn"] = condx.duration_facts(dur, d_days)
    if rec.get("release") is None:
        fc = _formcat()
        if fc is not None:
            rel = fc.release(it.get("uid"), it.get("drug_code"), next((str(it[k]).strip() for k in _RX_ALIASES["brand"] if isinstance(it.get(k), str) and it[k].strip()), None))
            if rel:
                rec["release"], rec["release_from_catalog"] = rel, True
    if rec.get("daily_dose") is None and not rec.get("daily_dose_bad"):
        try:
            m = parse_med({k: v for k, v in f.items() if v is not None})
        except Exception:
            m = None
        if m and m.get("n_ingredients") == 1 and m["daily_amounts"] and isinstance(m["daily_amounts"][0], (int, float)) and not isinstance(m["daily_amounts"][0], bool) and m["daily_amounts"][0] > 0 and m["ingredients"][0].get("amount_unit") == "mg":
            pass   # a daily dose worked out from free-text EMR fields is not stored as daily_dose
        elif m and (m.get("reasons") or (m.get("daily_amounts") and m["daily_amounts"][0] is None)):
            rec["dose_fields_unread"] = "; ".join(str(x) for x in (m.get("reasons") or ["daily dose not worked out"]))[:120]


def _too_deep(raw):
    """True when JSON nesting exceeds MAX_DEPTH. Scans bytes outside strings; skipped when the body
    cannot possibly nest that deep (cheap bracket count)."""
    if raw.count(b"[") + raw.count(b"{") <= MAX_DEPTH:
        return False
    depth = 0
    in_str = esc = False
    for c in raw:
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:
                esc = True
            elif c == 0x22:
                in_str = False
        elif c == 0x22:
            in_str = True
        elif c in (0x5B, 0x7B):
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif c in (0x5D, 0x7D):
            depth -= 1
    return False


def _valid_text(obj):
    """False if any string (key or value) is not valid UTF-8 text (lone surrogates). Iterative."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, str):
            try:
                o.encode("utf-8")
            except UnicodeEncodeError:
                return False
        elif isinstance(o, dict):
            stack.extend(o.keys())
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return True


_ISO_DATETIME_FRAC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([01][0-9]|2[0-3]):([0-5][0-9])(:[0-5][0-9](?:\.[0-9]{1,9})?)?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?", re.ASCII)
_V6REQ = __import__("threading").local()


def _iso_ok(v):
    """True for an ISO 8601 date YYYY-MM-DD or date-time YYYY-MM-DDThh:mm[:ss][Z|+hh:mm] (a real calendar date)."""
    m = _ISO_DATE.fullmatch(v) or _ISO_DATETIME.fullmatch(v)
    if not m and getattr(_V6REQ, "on", False):
        m = _ISO_DATETIME_FRAC.fullmatch(v)   # fractional seconds (JavaScript toISOString) are read on the V6 path only
    if not m:
        return False
    try:
        datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    return True


def alert_id(a, lines=None):
    """Stable id of an alert's own content (recipe 2): the pair, what the prescriber is told, and the form_known /
    local_kind of both lines (so a fail-safe topical alert and a known systemic one of the same pair differ).
    `lines` maps line_id -> the engine's per-line dict.
    Not the table id, line ids or provenance fields, so a table release that leaves the advice unchanged keeps it.
    An alert of a row with a route or dose condition also hashes condition_evaluated (true / false), so acknowledging
    the unchecked warning never covers the checked one; other alerts hash the same list as before."""
    fields = ([ALERT_ID_RECIPE, a.get("mol_a"), a.get("mol_b"), a.get("grade"), a.get("action"),
               a.get("action_text"), a.get("form_condition")]
              + [v for lid in (a.get("line_a"), a.get("line_b"))
                 for v in ((lines or {}).get(lid, {}).get("form_known"),
                           (lines or {}).get(lid, {}).get("local_kind"))])
    if a.get("condition_evaluated") is not None:
        fields.append(a["condition_evaluated"])
    payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return "a%d-%s" % (ALERT_ID_RECIPE, hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16])


def say_listing(records, resolved):
    """Puts `composition_note` on every record about a drug whose line was read through a brand composition taken from a
    public product listing."""
    src = {r.get("line_id"): r["composition_source"] for r in resolved if r.get("composition_source")}
    if not src:
        return
    for a in records:
        got = []
        for side in ("a", "b"):
            s = src.get(a.get("line_" + side))
            if s and a.get("mol_" + side) in s["mol_ids"]:
                got.append({"line_id": a.get("line_" + side), "note": s["note"], "urls": s["urls"]})
        if got:
            a["composition_note"] = got


def withheld_minor(a):
    """A minor pair the client's own include_minor setting kept out of `information`: which drugs on which lines."""
    d = {k: a.get(k) for k in ("alert_id", "line_a", "line_b", "mol_a", "mol_b", "name_a", "name_b", "grade")}
    d["withheld_by"] = "include_minor"
    if a.get("cap"):  # a pair the table grades higher, shown as minor by a cap: say so even when withheld
        d["action"], d["action_text"], d["cap"] = a.get("action"), a.get("action_text"), a["cap"]
    return d


class BadRequest(Exception):
    """Input rejected; message is safe to return (never echoes input values)."""


def alert_sort_key(a):
    return (GRADE_RANK.get(a.get("grade"), 99), a.get("mol_a"), a.get("mol_b"),
            str(a.get("line_a")), str(a.get("line_b")))


def _collapse_same_molecule(alerts, split_notes=()):
    """fix4: ONE written line that names the same molecule twice ("warfarin 5 mg, warfarin 1 mg, fluconazole", "aspirin and aspirin",
    "Volini gel + Voveran 50") is read as parts L1.1, L1.2, and each part gives the same alert against the same partner.  Alerts that
    are identical except for their line ids, where the lines that differ are parts of the same written line, collapse to the first;
    the other parts are listed in `also_lines`.  Two separate lines the caller wrote ("warfarin", "aspirin", "warfarin") keep one row
    each, as before (the 6.0.0 answer format).  An alert that differs in any other field stays; a differing form_note is joined."""
    src = {}
    for sn in split_notes:
        for p in sn.get("parts") or ():
            src[p.get("line_id")] = sn.get("line_id")
    if not src:
        return alerts

    def origin(line):
        return src.get(line, line)
    seen, out = {}, []
    for a in alerts:
        if origin(a.get("line_a")) == a.get("line_a") and origin(a.get("line_b")) == a.get("line_b"):
            out.append(a)                                   # neither line is a part of a split line
            continue
        k = json.dumps({f: v for f, v in a.items() if f not in ("line_a", "line_b", "alert_id", "also_lines", "form_note")}
                       | {"o": sorted((str(origin(a.get("line_a"))), str(origin(a.get("line_b")))))}, sort_keys=True, default=str)
        first = seen.get(k)
        if first is None:
            seen[k] = a
            out.append(a)
        else:
            if a.get("form_note") and a.get("form_note") != first.get("form_note"):
                first["form_note"] = " | ".join(x for x in (first.get("form_note"), a["form_note"]) if x)    # both lines' notes stay
            extra = first.setdefault("also_lines", [])
            for ln in (a.get("line_a"), a.get("line_b")):
                if ln not in (first.get("line_a"), first.get("line_b")) and ln not in extra:
                    extra.append(ln)
    return out


def _count_table(table_dir):
    """(pairs, signed) for /health: RELEASE.json counts, else count pairs.csv."""
    pairs = signed = None
    try:
        with open(os.path.join(table_dir, "RELEASE.json"), encoding="utf-8") as f:
            counts = json.load(f).get("counts") or {}
        p = counts.get("pairs")
        if isinstance(p, dict):
            p = sum(v for v in p.values() if isinstance(v, int))
        if isinstance(p, int):
            pairs = p
        s = counts.get("signed", counts.get("signed_n"))
        if isinstance(s, int):
            signed = s
    except (OSError, ValueError, AttributeError):
        pass
    if pairs is None or signed is None:
        n = sg = 0
        try:
            with open(os.path.join(table_dir, "pairs.csv"), encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    n += 1
                    if (row.get("signed") or "").strip().lower() == "true":
                        sg += 1
        except OSError:
            pass
        pairs = n if pairs is None else pairs
        signed = sg if signed is None else signed
    return pairs, signed


_P702_FORM_WORD = re.compile(r"(?<![a-z])(?:tablets?|tabs?|capsules?|caps?|syrups?|suspensions?|liquids?|oral solutions?|solutions?|drops?|sachets?|"
                             r"granules?|powders?|kits?|injections?|inj|strips?|lozenges?|gummies|gummy|chewables?|softgels?|effervescent|"
                             r"inhalers?|respules?|syp|syr|susp|oral\s+sprays?|oral\s+drops?)(?![a-z])", re.I)
# fix 10 (M4): the checker's own parsed form counts as a dose-form word too (a line it parses as syrup / tablet ... is never labelled by a non_medicine row)
_P702_PARSED_FORMS = frozenset({"syrup", "suspension", "tablet", "capsule", "caplet", "solution", "drops", "injection", "inhaler", "sachet", "elixir"})


def _p702_has_dose_form(txt):
    if not txt:
        return False
    if _P702_FORM_WORD.search(txt):
        return True
    from resolver.normalise import FORM_TOKENS
    return any(FORM_TOKENS.get(w) in _P702_PARSED_FORMS for w in re.findall(r"[a-z]+", txt.lower()))


class Service:
    def __init__(self, resolver, engine, table_dir=None, info=None, v4_data=None, v5_data=None, v6_data=None, dr_pack=None, overlay_data=None, client_cat=None):
        """info: optional dict engine_version, resolver_version, table_sha256, content_sha256, pack_format."""
        if resolver.table_id != engine.table_id:
            raise ValueError("resolver and engine loaded different tables")
        info = info or {}
        self.resolver = resolver
        self.engine = engine
        self.dosing = Advisor(merged=getattr(engine, "merged", None))
        # None: started without the V4 data pack; a request that asks for the layers is told nothing was checked
        self.layers = None if v4_data is None else Layers(v4_data, merged=getattr(engine, "merged", None))
        # None: started without the V5 data pack, same rule
        self.products = None if v5_data is None else ProductLayer(v5_data, resolver, engine)
        # None: started without the V6 data pack, same rule
        self.v6 = None if v6_data is None else V6Layer(v6_data)
        # None: started without the DR pack; /v1/monograph and /v1/search then answer 503 (the checker itself is unchanged)
        self.dr = dr_pack
        # V7 ddi: the DR overlay pack (rewrites engine rows at load; /version shows it only when loaded)
        self.dr_overlay = None if overlay_data is None else {"table_id": overlay_data["table_id"], "content_sha256": overlay_data["content_sha256"]}
        # V7 integ: DR constituent map (env DDI_DR_CONSTITUENTS, optional pin DDI_DR_CONSTITUENTS_SHA256); None = base behaviour exactly
        self.drc = drconst.DRConst.open(os.environ.get("DDI_DR_CONSTITUENTS"), os.environ.get("DDI_DR_CONSTITUENTS_SHA256"))
        # 7.0.2: client catalogue map (optional, pinned); None = answers exactly as without it
        self.client_cat = client_cat
        self.mono = None
        if dr_pack is not None:
            from .monograph import Monograph
            # V7 asm: the pre-built index (env DDI_DR_INDEX, optional pin DDI_DR_INDEX_SHA256) carries the pre-built search state
            self.dridx, state = None, None
            try:
                from .dridx import DrIndex
                self.dridx = DrIndex.open(os.environ.get("DDI_DR_INDEX"), os.environ.get("DDI_DR_INDEX_SHA256"), getattr(dr_pack, "content_sha256", None))
                if self.dridx is not None:
                    fp = Monograph.fingerprint_of(resolver, engine)
                    state = self.dridx.state(fp)
                    if state is None:
                        sys.stderr.write("DR index does not match the checker packs: state built in memory\n")
            except Exception as ex:
                sys.stderr.write("DR index refused (%s): started without it\n" % ex)
                self.dridx, state = None, None
            self.mono = Monograph(dr_pack, resolver, engine, v4_data, v5_data, v6_data, state=state)
        self.table_id = engine.table_id
        self.refuted = bool(engine.refuted)
        self.engine_version = info.get("engine_version", "unversioned")
        self.resolver_version = info.get("resolver_version", "unversioned")
        self.table_sha256 = info.get("table_sha256")
        self.content_sha256 = info.get("content_sha256")
        self.pack_format = info.get("pack_format")
        self.pinned = bool(info.get("pinned", False))
        self.loaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.pairs, self.signed = _count_table(table_dir) if table_dir else (0, 0)
        self._rows = None
        try:
            from engine import classify_form
            self._classify = classify_form
        except ImportError:  # pragma: no cover
            self._classify = None

    def base(self):
        """Fields carried by EVERY answer, errors included."""
        return {"table_id": self.table_id, "table_version": self.table_id,
                "engine_version": self.engine_version, "api_version": API_VERSION}

    def health(self):
        d = self.base()
        d.update({"status": "ok", "refuted": self.refuted, "pairs": self.pairs, "signed": self.signed,
                  "loaded_at": self.loaded_at, "service_version": SERVICE_VERSION})
        if self.dr is not None:  # present only when the DR pack is loaded
            d["dr_data"] = {"table_id": self.dr.table_id, "content_sha256": self.dr.content_sha256}
        return d

    def version(self):
        d = self.base()
        d.update({"service_version": SERVICE_VERSION, "resolver_version": self.resolver_version,
                  "table_sha256": self.table_sha256, "content_sha256": self.content_sha256, "pinned": self.pinned,
                  "pack_format": self.pack_format,
                  # the data of the v4 layers; null when the service was started without that pack
                  "v4_data": None if self.layers is None else {"table_id": self.layers.table_id,
                                                               "content_sha256": self.layers.content_sha256}})
        if self.products is not None:  # present only when that pack is loaded
            d["v5_data"] = {"table_id": self.products.table_id, "content_sha256": self.products.content_sha256}
        if self.v6 is not None:  # present only when that pack is loaded
            d["v6_data"] = {"table_id": self.v6.table_id, "content_sha256": self.v6.content_sha256}
        if self.dr_overlay is not None:  # present only when the DR overlay is loaded
            d["dr_overlay"] = dict(self.dr_overlay)
        if self.dr is not None:  # present only when the DR pack is loaded
            d["dr_data"] = {"table_id": self.dr.table_id, "content_sha256": self.dr.content_sha256,
                            "period": self.dr.period, "file_sha256": self.dr.meta.get("file_sha256")}
        if self.client_cat is not None:  # present only when the client catalogue is loaded
            d["client_catalogue"] = self.client_cat.info()
        return d

    def error(self, message, **extra):
        d = self.base()
        d["error"] = message
        d.update(extra)
        return d

    # ---- /v1/resolve
    def resolve(self, q, code=None, form=None, route=None):
        """-> (status, body, info). Resolver output only."""
        if not q and not code:
            return 400, self.error("q (or code) is required"), {"n_items": 0}
        try:
            r = dict(self.resolver.resolve(q or "", code=code, form=form, route=route))
        except Exception:
            return 500, self.error("internal error while resolving; no result produced"), {"n_items": 1}
        un = r.get("status") != "resolved"
        rm, bc = getattr(self.resolver, "redirect_mols", None), getattr(self.resolver, "brand_conflict", None)
        if not un and rm is not None:
            r = dict(rm(r))
        if not un and bc is not None:
            c = bc(q or "", r)
            if c is not None:
                r["brand_conflict"] = c
        d = self.base()
        d["resolved"] = r
        info = {"n_items": 1, "n_resolved": 0 if un else 1, "n_unresolved": 1 if un else 0,
                "unresolved": [redact(q or code or "")] if un else [],
                "unrecognised": [q] if un and q else []}
        return 200, d, info

    # ---- /v1/monograph, /v1/search (information only; /v1/check is not touched)
    def monograph_api(self, what, q, hint=None, limit=None):
        """-> (status, body, info). what: "monograph" or "search"."""
        if self.mono is None:
            return 503, self.error("no DR pack loaded: start the service with DDI_DR_PACK (and its pin)"), {"n_items": 0}
        try:
            status, body, _ = self.mono.search(q, limit) if what == "search" else self.mono.monograph(q, hint)
        except Exception:
            return 500, self.error("internal error while looking up; no result produced"), {"n_items": 1}
        if status != 200:
            return status, self.error(body["error"]), {"n_items": 0}
        d = self.base()
        d.update(body)
        return 200, d, {"n_items": 1}

    # ---- /check
    def parse(self, raw):
        """bytes -> dict(items, min_grade, client_ref, context, context_present); raises BadRequest."""
        if _too_deep(raw):
            raise BadRequest("JSON nested deeper than %d levels" % MAX_DEPTH)
        try:
            def no_const(c):
                raise ValueError(c)
            dups, v6vals = [], []

            def pairs(ps):
                d = {}
                for k_, v_ in ps:
                    if k_ == "v6":
                        v6vals.append(v_)
                    if k_ in d and len(dups) < 5:
                        dups.append(k_)
                    d[k_] = v_
                return d
            text = raw.decode("utf-8")
            bom = text.startswith("\ufeff")
            if bom:
                text = text[1:]   # a UTF-8 byte order mark is ignored on the V6 path (RFC 8259 section 8.1 allows it)
            body = json.loads(text, parse_constant=no_const, object_pairs_hook=pairs)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise BadRequest("body is not valid JSON")
        v6on = any(v_ not in (None, False, 0, "") for v_ in v6vals)
        _V6REQ.on = v6on
        if bom and not v6on:
            raise BadRequest("body is not valid JSON")
        if dups and v6on:
            # a repeated key is never settled by taking one copy (the last would silently win). On the V6 path the request is refused and the key named.
            raise BadRequest("the JSON key %s is repeated; neither copy was used, send it once" % ", ".join(repr(x)[:40] for x in sorted(set(dups))))
        if not _valid_text(body):
            raise BadRequest("invalid text")
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        extra = sorted(set(body) - _BODY_KEYS)
        if extra:
            raise BadRequest("%d unknown field(s)" % len(extra))
        cref = body.get("client_ref")
        if cref is not None and not (isinstance(cref, str) and _CLIENT_REF.fullmatch(cref)):
            raise BadRequest("client_ref must be a string of 1-64 characters from A-Z a-z 0-9 . _ : -")
        ctx = body.get("context")
        if ctx is not None and not isinstance(ctx, dict):
            raise BadRequest("context must be an object")
        items = body.get("items")
        if not isinstance(items, list):
            raise BadRequest("items is required and must be a list")
        if len(items) > MAX_ITEMS:
            raise BadRequest("too many items (max %d)" % MAX_ITEMS)
        opts = body.get("options")
        min_grade = None
        include_minor = False
        gflags = None
        v4 = False
        v5 = False
        v6 = False
        if opts is not None:
            if not isinstance(opts, dict):
                raise BadRequest("options must be an object")
            extra = sorted(set(opts) - _OPTION_KEYS)
            if extra:
                raise BadRequest("%d unknown option(s)" % len(extra))
            min_grade = opts.get("min_grade")
            if min_grade is not None and not (isinstance(min_grade, str) and min_grade in GRADE_RANK):
                raise BadRequest("options.min_grade must be one of " + ", ".join(GRADE_RANK))
            gflags = opts.get("grading_flags")
            if gflags is not None:
                from engine import grading as _grading
                err = _grading.validate_flag_overrides(gflags)
                if err:
                    raise BadRequest(err)
            include_minor = opts.get("include_minor", False)
            if not isinstance(include_minor, bool):
                raise BadRequest("options.include_minor must be true or false")
            v4 = opts.get("v4", False)
            if not isinstance(v4, bool):
                raise BadRequest("options.v4 must be true or false")
            v5 = opts.get("v5", False)
            if not isinstance(v5, bool):
                raise BadRequest("options.v5 must be true or false")
            v6 = opts.get("v6", False)
            if not isinstance(v6, bool):
                raise BadRequest("options.v6 must be true or false")
        clean, seen, pre_notes = [], set(), []
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                raise BadRequest("items[%d] must be an object" % i)
            if v6:
                it, skip = _null_values(it)
                if skip:
                    pre_notes.append("items[%d] held no medicine value (%s); it was not read as a medicine and was not checked." % (i, skip))
                    continue
            # the v4 line facts are fields only of a request that asks for the layers
            extra = sorted(set(it) - (_ITEM_KEYS if v4 else _ITEM_KEYS.difference(ITEM_FIELDS)))
            if extra and not v6:
                raise BadRequest("items[%d]: %d unknown field(s)" % (i, len(extra)))
            text = it.get("text")
            code = it.get("code")
            if text is not None and not isinstance(text, str):
                raise BadRequest("items[%d].text must be a string" % i)
            for k in _NAME_FIELDS:
                if it.get(k) is not None and not isinstance(it.get(k), str):
                    raise BadRequest("items[%d].%s must be a string or null" % (i, k))
            has_name = any((it.get(k) or "").strip() for k in _NAME_FIELDS)
            if v6 and not has_name:
                has_name = any(isinstance(it.get(k), str) and it[k].strip() for k in _RX_ALIASES["generic"] + _RX_ALIASES["brand"] + ("uid", "drug_code"))
            if text is None and not (isinstance(code, str) and code.strip()) and not has_name:
                raise BadRequest("items[%d] needs text, code, generic_name or brand_name" % i)
            lid = it.get("line_id", "L%d" % i)
            if not isinstance(lid, str):
                raise BadRequest("items[%d].line_id must be a non-empty string" % i)
            if not 1 <= len(lid) <= LINE_ID_MAX:
                raise BadRequest("items[%d].line_id must be 1-%d characters" % (i, LINE_ID_MAX))
            if lid in seen:
                raise BadRequest("items[%d].line_id duplicates an earlier line_id" % i)
            seen.add(lid)
            rec = {"line_id": lid, "text": text if text is not None else ""}
            for k in _NAME_FIELDS:
                if it.get(k) is not None:
                    rec[k] = it[k]          # only when sent: a request without them is handled exactly as before
            Service._p702_bar(self, rec)
            for k in ("uid", "drug_code"):
                if isinstance(it.get(k), str) and it[k].strip():
                    rec[k] = it[k].strip()      # 7.0.2: an EMR catalogue id can be a client catalogue key
            for k in _OPTIONAL_STR:
                v = it.get(k)
                if v is not None and not isinstance(v, str):
                    raise BadRequest("items[%d].%s must be a string or null" % (i, k))
                rec[k] = v
            if not (rec.get("route") or "").strip():
                for rk in _RX_ALIASES["route"]:
                    rv = it.get(rk)
                    if isinstance(rv, str) and rv.strip():
                        rec["route"] = rv.strip()
                        break
            st = it.get("status")
            if v6 and isinstance(st, str) and st.strip().lower() in ITEM_STATUSES:
                st = st.strip().lower()      # C1: V6 path reads "Active" / " ACTIVE " as active
            if st is not None and st not in ITEM_STATUSES:  # also rejects non-strings
                raise BadRequest("items[%d].status must be one of %s" % (i, ", ".join(ITEM_STATUSES)))
            rec["status"] = st
            for k in ("start", "stop"):
                v = it.get(k)
                if v6 and isinstance(v, str) and _SP_DT.fullmatch(v):
                    v = v[:10] + "T" + v[11:]    # C1: V6 path reads "YYYY-MM-DD HH:MM[:SS]" as the T form
                if v is not None and not (isinstance(v, str) and _iso_ok(v)):
                    raise BadRequest("items[%d].%s must be an ISO 8601 date or date-time" % (i, k))
                rec[k] = v
            # optional facts of the line, used only by the v4 layers (and by V6, which reads them leniently)
            prn, release, dose, unit = it.get("prn"), it.get("release"), it.get("daily_dose"), it.get("dose_unit")
            if v6 and not v4:
                if not isinstance(prn, bool):
                    prn = None
                if release not in RELEASES:
                    release = None
                if isinstance(dose, str) and _DOSE_NUM.fullmatch(dose):
                    dose = float(dose)           # C1 dose rule: a numeric string is a number
                    if isinstance(unit, str) and unit.strip().lower() == "g":
                        unit = "mg"; dose = dose * 1000.0
                elif isinstance(dose, (int, float)) and not isinstance(dose, bool) and isinstance(unit, str) and unit.strip().lower() == "g":
                    unit = "mg"; dose = dose * 1000.0   # C1 dose rule: g is converted to mg
                if isinstance(dose, bool) or not isinstance(dose, (int, float)) or not 0 < dose < 1e9:
                    rec["daily_dose_bad"] = None if dose is None else str(dose)[:30]
                    dose = None
                if not (isinstance(unit, str) and unit.strip().lower() in DOSE_UNITS):
                    unit = None
            if v6 and release is None and isinstance(text, str) and re.search(r"(?<![a-z0-9])immediate[\s-]+release(?![a-z0-9])", text, re.I) \
                    and not re.search(r"(?<![a-z0-9])(?:extended|modified|controlled|sustained|delayed)[\s-]+release(?![a-z0-9])", text, re.I):
                release = "immediate"       # C1: the words "immediate release" in the text are the release fact
            if v6:
                fr = it.get("frequency")
                rec["frequency"] = fr[:400] if isinstance(fr, str) else None   # a long frequency is read in full
            if prn is not None and not isinstance(prn, bool):
                raise BadRequest("items[%d].prn must be true, false or null" % i)
            if release is not None and release not in RELEASES:
                raise BadRequest("items[%d].release must be one of %s" % (i, ", ".join(RELEASES)))
            if dose is not None and (isinstance(dose, bool) or not isinstance(dose, (int, float))
                                     or not 0 < dose < 1e9):
                raise BadRequest("items[%d].daily_dose must be a positive number or null" % i)
            if unit is not None and not (isinstance(unit, str) and unit.strip().lower() in DOSE_UNITS):
                raise BadRequest("items[%d].dose_unit must be mg or microgram" % i)
            rec.update(prn=True if prn is None and st == "prn" else prn, release=release, daily_dose=dose,
                       dose_unit=None if unit is None else DOSE_UNITS[unit.strip().lower()])
            if v6:
                _pulse_fields(it, rec)
            clean.append(rec)
        return {"items": clean, "min_grade": min_grade, "include_minor": include_minor, "client_ref": cref,
                "context": ctx, "context_present": ctx is not None, "v4": v4, "v5": v5, "v6": v6, "pre_notes": pre_notes,
                "grading_flags": gflags}

    SPLIT_REASON = "more than one medicine on one line; send one medicine per line"

    def _split_lines(self, req, items):
        """A free-text line naming two or more medicines (joined by , + ; & " and " " with ") is read as one line per medicine
        when every part resolves to a different medicine and the whole line is not a known combination product. The
        parts keep the line_id with a suffix (L3.1, L3.2) and the answer says so (`split_lines`). A part that does not
        resolve is listed in `unresolved`; the parts that do resolve are still checked."""
        fn = getattr(self.resolver, "split_medicines", None)
        if fn is None:
            return items
        out, used, did = [], {it["line_id"] for it in items}, []
        known = None
        for it in items:
            text = it.get("text") or ""
            if not text or self._code_given(it) or any(
                    isinstance(it.get(k), str) and it[k].strip()
                    for k in _NAME_FIELDS) or not _SPLIT_HINT.search(text):   # fix 9: a uid / drug_code never stops the split (the text alone would be split)
                out.append(it)
                continue
            try:
                # fix 6: the checker reads first: a line the checker would split is split whether or not the client catalogue names it (the
                # catalogue never removes what the checker read); a row that names the whole line adds to a line that stays whole
                if known is None:
                    known = _catalog_combinations()
                parts = fn(text, known)
                if not parts and self.drc is not None:  # V7 integ hook: a part that exactly names a DR product
                    parts = self._dr_split(text)
                if parts and it.get("bar_title") and not all(p["ok"] for p in parts):
                    parts = None         # 7.0.2: a shop title is never cut into fragments that do not read
                if parts and not all(p["ok"] for p in parts) and self._p702_whole(it, text):
                    parts = None         # 7.0.2: the title starts with a brand that reads and the rest only describes it: one product, not fragments
                if parts and not any(p["ok"] for p in parts) and self._cat_row_reads(it):
                    parts = None         # 13 Dec: no fragment reads, and the uid names a catalogue row that reads the whole title: the row reads it (as in 7.0.2); a title whose fragments read is split as its text alone is
                if parts and not all(p["ok"] for p in parts) and any(p["ok"] for p in parts) and self._cat_row_reads(it) and not self._fragment_strength(parts) and self._row_covers_parts(it, parts):
                    parts = None         # 14 Dec (fix 16): some fragments read, some do not, and the uid's row names every molecule the readable fragments read: the row reads the whole title (as in 7.0.2); no fragment is left unread
                if parts and sum(1 for p in parts if p["ok"]) == 1 and len(parts) > 1 and self._form_words_only([p for p in parts if not p["ok"]]):
                    # fix 17 (D5): "Rexol + Gel": the other fragments are only dosage-form words; the product keeps its form ("Rexol Gel": topical)
                    n = dict(it)
                    n["text"] = " ".join(p["text"] for p in parts)
                    out.append(n)
                    continue
            except Exception:
                parts = None
            if not parts:
                out.append(it)
                continue
            lid, rec, k = it["line_id"], [], 0
            for p in parts:
                k += 1
                pid = "%s.%d" % (lid, k)
                while pid in used:
                    pid += "_"
                used.add(pid)
                rec.append({"line_id": pid, "text": p["text"], "ok": p["ok"]})
                if p["ok"]:
                    n = dict(it)
                    n.update(line_id=pid, text=p["text"], dose=None, daily_dose=None, dose_unit=None, split_from=lid)
                    out.append(n)
                else:
                    reason, dym = self.SPLIT_REASON, []
                    try:
                        rr = dict(self.resolver.resolve(p["text"]))
                        dym = self._did_you_mean(rr, "no_match", [p["text"]], [SPELLING_LOOKUPS_MAX])
                        if str(rr.get("unresolved_reason") or "").startswith("which ") or rr.get("unresolved_reason") == "non_drug":
                            reason = rr["unresolved_reason"]          # a class word ("which statin? name the product") or a non-drug word says so
                    except Exception:
                        pass
                    req.setdefault("split_unresolved", []).append(
                        {"line_id": pid, "text": p["text"], "reason": reason, "part_of_line": True, "did_you_mean": dym})
            req.setdefault("split_notes", []).append(
                {"line_id": lid, "text": text[:200], "parts": [{"line_id": r["line_id"], "text": r["text"][:200]} for r in rec],
                 "note": "line %s names %d medicines on one line; it was read as separate lines (%s), so a pair between them is checked, "
                         "and a dose written on the line was not attributed to any of them.%s" % (
                             lid, len(rec), ", ".join(r["line_id"] for r in rec),
                             "" if all(r["ok"] for r in rec) else " Not resolved, and listed in unresolved: %s." % ", ".join(
                                 r["line_id"] for r in rec if not r["ok"]))})
        if req.get("split_notes"):
            req.setdefault("pre_notes", []).extend(s["note"] for s in req["split_notes"])
        return out

    # ---- 7.0.2: read every line the EMR can send
    def _p702_bar(self, rec):
        """A shop title ("Name | claims | pack"): only the text before the first "|" is read, and the line is never split. A line whose text
        after a "|" itself reads as a medicine ("Manforce 50 | Nitrocontin 2.6") is a list of medicines, not a title: it stays as written
        and is split as before, so no medicine on it is dropped."""
        for k in ("text",) + _NAME_FIELDS:
            v = rec.get(k)
            if not p702.has_bar(v):
                continue
            tails = [x.strip() for x in p702._BAR.split(v)[1:] if x.strip()]
            listed = False
            for t in tails:
                try:
                    cache = self.__dict__.setdefault("_p702_tail", {})
                    listed = cache.get(t)
                    if listed is None:
                        listed = self._p702_tail_reads(t)       # (self is None only where a test calls parse alone: then every title is cut)
                        if len(cache) > 20000:
                            cache.clear()
                        cache[t] = listed
                except Exception:
                    listed = False
                if listed:
                    break
            if not listed:
                head = p702.bar_cut(v)
                try:
                    # fix 3 (B8): a head that does not read as one product but is itself a list ("Cremaffin ... with Liquid Paraffin")
                    # is split as in 7.0.1, so the part that reads is not lost
                    cache = self.__dict__.setdefault("_p702_headl", {})
                    hl = cache.get(head)
                    if hl is None:
                        hl = (not self._p702_tail_reads(head, split=False)) and (not self._p702_tail_reads(v, split=False)) \
                            and self._p702_tail_reads(head)
                        cache[head] = hl
                    listed = bool(hl)
                except Exception:
                    listed = False
            if listed:
                continue
            rec["bar_title"] = True
            rec.setdefault("bar_head", {})[k] = p702.bar_cut(v)

    def _p702_tail_reads(self, t, split=True):
        """fix 3 (B2, B3): True when the text after a "|" reads as a medicine through the FULL line pipeline: the base resolver, the DR line
        lookup, the stem retry and the brand-prefix rule. Then the line is a list of medicines, not a shop title with a claim."""
        it = {"line_id": "_tail", "text": t, "code": "", "form": None, "route": None, "dose": None, "daily_dose": None, "dose_unit": None,
              "status": None, "start": None, "stop": None, "prn": None, "release": None}
        items, used = [], {"_tail"}

        def read(x):
            return x.get("status") == "resolved" and bool(x.get("ingredients"))
        r = dict(self.resolver.resolve(t))
        if read(r):
            return True
        if self.drc is not None:
            if read(self._dr_line(it, r, items, used)):
                return True
        if read(self._p702_stem(it, r, items, used)):
            return True
        for pre, rest in p702.prefix_candidates(t):
            rr = dict(self.resolver.resolve(pre))
            if read(rr) and not rr.get("unchecked_parts") and p702.rest_covered(rest, [i.get("name") for i in rr["ingredients"]]):
                return True
        fn = getattr(self.resolver, "split_medicines", None)       # the text is itself a list ("ORS + Zinc Ready to Drink"): one part that reads makes it a list
        if split and fn is not None and _SPLIT_HINT.search(t):
            parts = fn(t, _catalog_combinations())
            if parts and any(p["ok"] for p in parts):
                return True
        return False

    def _code_given(self, it):
        """13 Dec (fix 13): the line carries a code the formulary knows. A catalogue id it does not hold is no code: the line is read, split and
        kept whole exactly as its text alone (uid + text reads at least what the text alone reads)."""
        c = (it.get("code") or "").strip()
        if not c:
            return False
        kc = getattr(self.resolver, "known_code", None)
        return True if kc is None else bool(kc(c))

    _IRON_SALT = re.compile(r"\b(?:ferrous|ferric)\s+(?:ammonium\s+citrate|bisglycinate|ascorbate|fumarate|gluconate|sulphate|sulfate|succinate|carbonate|pyrophosphate|ammonium\s+sulphate)\b", re.I)

    def _p702_written_salt(self, text, r):
        """fix 15 (B2): a salt written in the title wins over a brand or map reading of ANOTHER salt of the same metal (iron): "Ferrous Fumarate &
        Folic Acid Captab" read as ferrous ascorbate by a DR product. The other iron salts of the reading are replaced by the written one."""
        try:
            m = self._IRON_SALT.findall(text or "")
            if not m:
                return r
            written = []
            for w in m:
                rr = dict(self.resolver.resolve(w))
                if rr.get("status") == "resolved":
                    written.extend(rr["ingredients"])
            if not written:
                return r
            wmols = {int(i["mol_id"]) for i in written}
            ings = list(r["ingredients"])
            def is_iron(i):
                return bool(re.match(r"(ferrous|ferric)\b", str(i.get("name") or ""), re.I))
            if not any(is_iron(i) and int(i["mol_id"]) not in wmols for i in ings):
                return r
            out, put = [], False
            for i in ings:
                if is_iron(i):
                    if not put:
                        have = {int(x["mol_id"]) for x in ings if not is_iron(x)}
                        out.extend(dict(w, match="written_salt") if int(w["mol_id"]) not in wmols or True else w for w in written if int(w["mol_id"]) not in have)
                        put = True
                    continue
                out.append(i)
            return dict(r, ingredients=out)
        except Exception:
            return r

    def _p702_uid_brand_add(self, r, base):
        """fix 14 (A1): a line with a uid is read as its text (the Data Requisite product wins), and what the table's own brand reading found
        for the same product is not lost: an ingredient of a whole-brand match (match brand / brand_name) that the DR reading lacks is added when
        the two readings share at least one molecule (the same product) and it is a real substance. A table brand that shares nothing with the
        DR product (Dr Ortho: diclofenac against four oils) is another product and adds nothing; a fuzzy stem read never adds."""
        try:
            if base.get("status") != "resolved" or not base.get("ingredients"):
                return r
            red = getattr(self.resolver, "mol_redirect", None) or {}
            mid = lambda i: red.get(int(i["mol_id"]), int(i["mol_id"]))
            have = {mid(i) for i in r.get("ingredients") or ()}
            trusted = False
            tw = getattr(self.resolver, "uid_brand_trust", None)
            if tw is not None:
                trusted = tw(base.get("input") or "")
            if not trusted:
                return r                # fix 17 (D2): only a brand listed in uid_brand_trust.tsv adds its table reading to a uid line (Nasivion S Saline never reads oxymetazoline)
            cand = [i for i in base["ingredients"] if i.get("match") in ("brand", "brand_name", "token_longest")]
            if not cand or not (have & {mid(i) for i in base["ingredients"]}):
                return r
            add = []
            for i in cand:
                m = mid(i)
                if m in have or (p702.is_excipient(i.get("name")) and not trusted):    # fix 16: a trusted uid brand (Movicol) keeps its salts
                    continue
                have.add(m)
                add.append(dict(i, match="brand_uid_add"))
            if not add:
                return r
            r = dict(r, ingredients=list(r["ingredients"]) + add)
            return self._p702_same_substance(r, keep={mid(i) for i in r["ingredients"] if i.get("match") != "brand_uid_add"})
        except Exception:
            return r

    @staticmethod
    def _fragment_strength(parts):
        """fix 17 (D7a): an unread fragment that carries its own strength ("Novamab 40") is another product: the uid's row never reads the title for it."""
        # a short fragment ending in a strength ("Novamab 40", "Ecosprin 150 mg"); a volume, a pack count, SPF 50 or a long title is not one
        pat = re.compile(r"^[A-Za-z]{4,}(?:[ -][A-Za-z]{3,}){0,2}\s+\d+(?:\.\d+)?\s*(?:mg|mcg|iu|%)?$", re.I)
        return any(not p["ok"] and pat.match((p["text"] or "").strip()) for p in parts)

    def _cat_row_reads(self, it, names=None):
        """13 Dec (fix 13): the line's uid names a client catalogue row that holds ingredients: the title is not split (the row reads it whole, as in 7.0.2).
        fix 17 (D7a): when `names` (the molecules the checker read from the text) are given, the row must name every one of them."""
        try:
            if self.client_cat is None:
                return False
            row, via = self.client_cat.lookup(it)
            if not (row is not None and via == "code" and row["kind"] != "non_medicine" and row["ingredients"].strip()):
                return False
            if names:
                rr = self._p702_row_read(it, (row, via, row["key"] if "key" in row else ""), False)
                if rr is None:
                    return False
                red = getattr(self.resolver, "mol_redirect", None) or {}
                mids, sqs = self._row_names(rr, red)
                sqs = sqs + [re.sub(r"[^a-z0-9]", "", x.lower()) for x in re.split(r"[+,;]", row["ingredients"])]
                txt = (it.get("text") or "").lower()
                # only a molecule the TEXT itself names counts (a brand's own table reading is the brand, not another medicine)
                if any(not self._row_names_hit(i, mids, sqs, red) and (i.get("name") or "").lower() in txt for i in names):
                    return False
            return True
        except Exception:
            return False

    def _form_words_only(self, bad):
        """True when every unread fragment is a bare dosage-form word (gel, cream, tablet ...): it reads no medicine, only a form."""
        try:
            for p in bad:
                d = dict(self.resolver.resolve(p["text"]))
                if d.get("ingredients") or not d.get("form") or d.get("form_source") != "line_word" or len(p["text"].split()) > 1:
                    return False
            return bool(bad)
        except Exception:
            return False

    def _row_covers_parts(self, it, parts):
        """fix 16: every molecule read by the readable fragments of a split title is named by the uid's HIGH catalogue row (so reading the title whole by the row loses none of them)."""
        try:
            row, via = self.client_cat.lookup(it)
            if row["confidence"] != "high":
                return False     # a low row reads the title but marks it partly: the split (which reads) is kept
            have = [x.strip().lower() for x in re.split(r"[+,;]", row["ingredients"]) if x.strip()]
            for p in parts:
                if not p["ok"]:
                    continue
                r = dict(self.resolver.resolve(p["text"]))
                for i in r.get("ingredients") or ():
                    n = (i.get("name") or "").lower()
                    if n and (p702.is_excipient(i.get("name")) or not any(n == h or n in h or h in n for h in have)):
                        return False     # an excipient name is dropped when a row adds it: such a fragment keeps the split (it would be lost)
            return True
        except Exception:
            return False

    @staticmethod
    def _row_names(rr, red):
        """molecule ids a catalogue-row read names, plus the squashed text of the row parts that did not read ("omega3" names omega-3 fatty acids)."""
        mids = {red.get(int(i["mol_id"]), int(i["mol_id"])) for i in rr["ingredients"]}
        sq = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())
        return mids, [sq(p.get("text")) for p in (rr.get("unchecked_parts") or []) if sq(p.get("text"))]

    @staticmethod
    def _row_names_hit(i, mids, sqs, red):
        if red.get(int(i["mol_id"]), int(i["mol_id"])) in mids:
            return True
        n = re.sub(r"[^a-z0-9]", "", (i.get("name") or "").lower())
        return bool(n) and any(len(q) >= 5 and (n.startswith(q) or q.startswith(n)) for q in sqs)

    def _p702_whole(self, it, text):
        """True when a title that would be split ("Shelcal 500 Calcium+Vitamin D3 Tablet") does not read whole, but its brand prefix
        ("Shelcal 500") reads and every other word only describes that brand (its own ingredients, a vitamin letter, a form or a pack word)."""
        try:
            if self._code_given(it) or (p702.has_bar(text) and not it.get("bar_title")):
                return False
            whole = dict(self.resolver.resolve(text))
            if whole.get("status") == "resolved" and not all(i.get("match") in self._P702_WEAK for i in whole.get("ingredients") or ()):
                return False
            for pre, rest in p702.prefix_candidates(text):
                rr = dict(self.resolver.resolve(pre))
                if rr.get("status") == "resolved" and rr.get("ingredients") and not rr.get("unchecked_parts") and \
                        p702.rest_covered(rest, [i.get("name") for i in rr["ingredients"]]):
                    return True
        except Exception:
            pass
        return False

    _P702_WEAK = frozenset(("token_longest", "fuzzy", "spelling_assumed"))

    def _p702_prefix(self, it, r):
        """A read made only of loose word matches that the base would then split into several medicines ("Shelcal 500 Calcium+Vitamin D3
        Tablet" = calcium + calcium carbonate + cholecalciferol) is replaced by the read of the brand prefix ("Shelcal 500") when the rest of the
        title only describes that brand. Only a line that was left partly read is changed."""
        try:
            ings = r.get("ingredients") or []
            if len(ings) < 2 or not all(i.get("match") in self._P702_WEAK for i in ings) or not self._base_would_split(it, r):
                return r
            if p702.has_bar(it.get("text")) and not it.get("bar_title"):
                return r             # fix 3 (B3): a "|" line that is a list of medicines is never cut to a brand prefix
            for pre, rest in p702.prefix_candidates(it.get("text") or ""):
                rr = dict(self.resolver.resolve(pre, code=None, form=it.get("form"), route=it.get("route")))
                if rr.get("status") == "resolved" and rr.get("ingredients") and not rr.get("unchecked_parts") \
                        and not all(i.get("match") in self._P702_WEAK for i in rr["ingredients"]) \
                        and p702.rest_covered(rest, [i.get("name") for i in rr["ingredients"]]):
                    # fix 3 (B1): the rest of the title is checked against the PREFIX's own ingredients only; a molecule that is written on
                    # the rest of the line ("Shelcal 500 Warfarin 5 Tablet") never covers itself
                    rr["input"] = r.get("input") or it.get("text")
                    rr["stem_retry"] = {"read_as": pre, "dropped": list(rest)}
                    self._p702_keep_form(rr, it, rest)
                    return self._p702_keep_calcium(it, r, rr)
        except Exception:
            pass
        return r

    def _p702_keep_calcium(self, it, r, rr):
        """fix 11 (L1): a line whose title or whose base read names "calcium" keeps "calcium" as an ingredient next to the salt the brand prefix
        reads ("Shelcal 500 Calcium+Vitamin D3" = calcium + calcium carbonate + cholecalciferol, as 7.0.1 read it): its own calcium rows
        then fire with their own grade. Nothing is added when the prefix read already holds calcium or holds no calcium salt."""
        try:
            ings = list(rr.get("ingredients") or ())
            names = {str(i.get("name") or "").strip().lower() for i in ings}
            if "calcium" in names or not any(n.startswith("calcium ") for n in names):
                return rr
            base = [i for i in (r.get("ingredients") or ()) if str(i.get("name") or "").strip().lower() == "calcium"]
            if not base and not re.search(r"\bcalcium\b", str(it.get("text") or "").lower()):
                return rr
            if not base:
                x = dict(self.resolver.resolve_fields(None, code=None, form=it.get("form"), route=it.get("route"), generic_name="calcium"))
                base = [i for i in (x.get("ingredients") or ()) if str(i.get("name") or "").strip().lower() == "calcium"] \
                    if x.get("status") == "resolved" else []
            if not base:
                return rr
            return dict(rr, ingredients=[dict(base[0])] + ings, kept_written=[int(base[0]["mol_id"])])
        except Exception:
            return rr

    @staticmethod
    def _p702_keep_form(rr, it, rest):
        """fix 3 (m5): a form word written on the dropped part of the title ("... Tablet", "Gelusil Mint Tablet") stays the line's form."""
        try:
            if (it.get("form") or "").strip() or rr.get("form"):
                return
            for w in rest:
                for x in re.findall(r"[a-z]+", str(w).lower()):
                    if x in p702.FORM_CANON:
                        rr["form"], rr["form_source"] = p702.FORM_CANON[x], "line_word"
                        return
        except Exception:
            pass

    def _p702_catalogue(self, it):
        """The client catalogue's reading of a line: ('read', r) | ('not_medicine', entry) | None (no row, or the row's ingredients do not read:
        the existing tiers then read the line as before)."""
        row, via = self.client_cat.lookup(it)
        if row is None:
            return None
        shown = it.get("text") or (it.get("brand_name") or "").strip() or (it.get("code") or "")
        if row["kind"] == "non_medicine":
            if row["confidence"] != "high":
                # fix 5B (M3'): a low-confidence non_medicine row never hides a line and never blocks it: the line falls through to the
                # normal tiers (its own generic / brand / text) and carries client_catalogue_low_confidence: true
                return "low_non_medicine", {k: row[k] for k in ("kind", "source", "evidence", "confidence")}
            return "not_medicine", {"line_id": it["line_id"], "text": shown, "kind": "non_medicine", "basis": p702.MATCH}
        if not row["ingredients"].strip():
            return None
        return "row", (row, via, shown)

    def _p702_row_read(self, it, packed, drop_excipients):
        """The client catalogue row's own reading (the row's ingredients through the resolver), or None when they do not read. With drop_excipients
        the row's excipient / flavour / base parts are taken off before the row is read (fix 6: a row only ADDS real substances)."""
        row, via, shown = packed
        ing = row["ingredients"].strip()
        if drop_excipients:
            parts_ = [p for p in p702.row_parts(ing) if not p702.is_excipient(p)]
            # fix 17 (D4): a bare "calcium" part beside a vitamin that is a calcium salt (L-methylfolate calcium, calcium pantothenate, calcium folinate)
            # is that salt's counter-ion, not the mineral, unless the title names calcium
            if any(re.search(r"folate|folinate|folinic|pantothen", p, re.I) for p in parts_) and "calcium" not in (it.get("text") or "").lower() \
                    and not any("calcium" in p.lower() and p.strip().lower() != "calcium" for p in parts_) \
                    and not any(re.search(r"magnesium|zinc|iron|ferrous|copper|selen|mangan|chrom|iodi|potassium|boron|molyb|vitamin d|cholecalciferol|calcitriol", p, re.I) for p in parts_):
                # (a vitamin-only row: a multivitamin with minerals or vitamin D keeps its calcium)
                parts_ = [p for p in parts_ if p.strip().lower() != "calcium"]
            ing = " + ".join(parts_)
            if not ing:
                return None
        form = (it.get("form") or "").strip() or row["form"] or None
        route = (it.get("route") or "").strip() or row["route"] or None
        try:
            r = dict(self.resolver.resolve_fields(None, code=None, form=form, route=route, generic_name=ing))
        except Exception:
            return None
        if r.get("status") != "resolved" or not r.get("ingredients"):
            return None
        r["ingredients"] = [dict(i, match=p702.MATCH) for i in r["ingredients"]]
        r["resolved_by"] = p702.MATCH
        r["input"] = shown
        r["client_catalogue"] = {k: row[k] for k in ("kind", "source", "evidence", "confidence")}
        r["client_catalogue"]["via"] = via
        if row["confidence"] != "high":
            r["client_catalogue_low_confidence"] = True
        return r

    # fix 8 (R5): one substance written under two names counts once, by molecule id; the more specific name is kept (first in the tuple)
    _P702_SAME = ((1551, 2328, 807),        # alpha tocopherol, tocopherol, vitamin E
                  (1012, 804))              # mecobalamin, vitamin B12 (cyanocobalamin reads as vitamin B12)

    def _p702_same_substance(self, r, keep=()):
        """One substance under two names counts once: the most specific name stays. An ingredient whose mol id is in `keep` (what the checker
        read) is never dropped: a row's duplicate of it is dropped instead."""
        ings = list(r.get("ingredients") or ())
        ids = [int(i["mol_id"]) for i in ings]
        drop = set()
        for grp in self._P702_SAME:
            present = [m for m in grp if m in ids]
            kept = [m for m in present if m in keep]
            if kept:
                drop.update(m for m in present if m not in kept)
            else:
                drop.update(present[1:])
        if not drop:
            return r
        return dict(r, ingredients=[i for i in ings if int(i["mol_id"]) not in drop])

    def _p702_merge(self, it, r, packed):
        """fix 6: the checker reads first, the catalogue row only adds. -> (r, used) with used True when the row's ingredients are in the answer.
        R4 the checker read nothing: the row (low: partly_checked + client_catalogue_low_confidence). R2/R3 the checker read something: every
        ingredient it read stays; a HIGH row adds the real substances (no excipient / flavour / base) the checker did not list (a substance read
        under two spellings counts once, by its molecule id); a LOW row adds nothing (metadata only on a loose reading)."""
        row = packed[0]
        high = row["confidence"] == "high"
        low_sub = False
        if not (r.get("status") == "resolved" and r.get("ingredients")):
            rr = self._p702_row_read(it, packed, True)       # fix 8: the same excipient filter as R2/R3 (a row never reads "water")
            if rr is None:
                return r, False
            if not high:
                part = {"text": rr.get("input"), "reason": "client_catalogue_low_confidence",
                        "detail": "the client catalogue row for this product has low confidence"}
                rr["partly_checked"] = True
                rr["unchecked_parts"] = list(rr.get("unchecked_parts") or []) + [part]
            return self._p702_same_substance(rr), True
        weak = bool(r.get("partly_checked") or r.get("unchecked_parts") or r.get("stem_retry") or r.get("sources_disagree")
                    or any(i.get("match") in self._P702_WEAK or i.get("match") == "token" for i in r["ingredients"]))
        meta = {k: row[k] for k in ("kind", "source", "evidence", "confidence")}
        meta["via"] = packed[1]
        if not high:
            # fix 14 (A1), widened in fix 16 (C3): a LOW row also adds when the checker's reading and the row share an active molecule (or the row
            # part that did not read names the reading: "omega3"); a loose (weak) reading qualifies only when every active molecule of it is named by the row.
            rr = self._p702_row_read(it, packed, True)
            if rr is None:
                if weak:
                    r = dict(r, client_catalogue=dict(meta, applied=False), client_catalogue_low_confidence=True)
                return r, False
            red = getattr(self.resolver, "mol_redirect", None) or {}
            mids_, sqs_ = self._row_names(rr, red)
            act = [i for i in r["ingredients"] if not p702.is_excipient(i.get("name"))]
            hits = [self._row_names_hit(i, mids_, sqs_, red) for i in act]
            if weak:
                if not (act and all(hits) and not r.get("partly_checked") and not r.get("unchecked_parts")):
                    r = dict(r, client_catalogue=dict(meta, applied=False), client_catalogue_low_confidence=True)
                    return r, False
            elif not any(hits):
                return r, False             # the map row only adds: no shared molecule, no addition
            high, low_sub = True, True
        rr = self._p702_row_read(it, packed, True)
        if rr is None:
            return r, False
        have = {int(i["mol_id"]) for i in r["ingredients"]}
        add = []
        for i in rr["ingredients"]:
            if int(i["mol_id"]) in have or p702.is_excipient(i.get("name")):
                continue
            have.add(int(i["mol_id"]))
            add.append(dict(i, match="client_catalogue_add", **({"catalogue_low": True} if low_sub else {})))
        if not add:
            return r, False
        r0 = r
        r = dict(r, ingredients=list(r["ingredients"]) + add, client_catalogue=dict(meta, applied="client_catalogue_add", added=[i.get("name") for i in add]),
                 client_catalogue_add=True)
        r = self._p702_same_substance(r, keep={int(i["mol_id"]) for i in r["ingredients"] if i.get("match") != "client_catalogue_add"})
        add = [i for i in r["ingredients"] if i.get("match") == "client_catalogue_add"]
        if not add:                     # every addition was the same substance as one the checker read
            return r0, False
        r["client_catalogue"]["added"] = [i.get("name") for i in add]
        parts = [p for p in (rr.get("unchecked_parts") or []) if not p702.is_excipient(p.get("text"))]
        if parts and not low_sub:       # a row ingredient that is not a checker substance: the line is partly checked (a LOW row that only completes the read never does)
            r["partly_checked"] = True
            r["unchecked_parts"] = list(r.get("unchecked_parts") or []) + parts
        return r, True

    def _p702_stem(self, it, r, items, used):
        """A no_match line is retried on its stem (pack size, form word, descriptor, flavour, variant word taken off). The stripped form word
        stays the line's form. A variant word (Plus, D, M, XT, LS) that may add an ingredient, and a form word that no product of the brand
        carries (gargle, lozenge), give ambiguous_product instead of another product's ingredients."""
        if r.get("status") == "resolved" or r.get("unresolved_reason") != "no_match":
            return r
        src = (it.get("brand_name") or "").strip() or (it.get("text") or "").strip()
        if not src or (p702.has_bar(src) and not it.get("bar_title")):
            return r                         # (a line with a "|" that reads as a list of medicines is never cut to its first words)
        named = any((it.get(k) or "").strip() for k in _NAME_FIELDS)
        cache = self.__dict__.setdefault("_p702_stemc", {})
        ck = (src, (it.get("form") or ""), (it.get("route") or ""), named)
        hit = cache.get(ck)
        if hit == -1:
            return r                         # this text had no stem that reads (the answer does not depend on the other lines)
        cands = p702.stem_candidates(src)
        if hit is not None and hit < len(cands):
            cands = [cands[hit]] + [c for i, c in enumerate(cands) if i != hit]
        for ci, (cand, fform, sform, dv, dropped) in enumerate(cands):
            form = (it.get("form") or None) or fform
            try:
                rr = dict(self.resolver.resolve(cand, code=None, form=form, route=it.get("route")))
            except Exception:
                continue
            read = rr.get("status") == "resolved" and bool(rr.get("ingredients"))
            it2 = None
            nsets = len(rr.get("candidate_sets") or [])
            if self.drc is not None:
                it2 = {k: v for k, v in it.items() if k not in _NAME_FIELDS and k not in ("code", "uid", "drug_code")}
                it2.update(text=cand, form=form)
            if read:
                # fix 3 (B6, B7): a stem read is accepted only from a brand, an alias or a DR product match, never from a loose word match,
                # and never when the product's own forms are of another class than the form written on the line (a lotion for a tablet)
                if not all(i.get("match") in self._P702_STEM_OK for i in rr["ingredients"]):
                    continue
                if self._p702_class_conflict(cand, (it.get("form") or "") or sform or ""):
                    continue
                if it2 is not None:
                    rr = self._dr_line(it2, rr, items, used)      # fix 3 (B5): the DR line lookup runs on every stem read, as on the main path
            elif self.drc is not None:
                try:
                    rec, _why = self.drc.match(cand, form)
                except Exception:
                    rec = None
                if rec is None:
                    if dv and rr.get("unresolved_reason") == "ambiguous":
                        return dict(r, unresolved_reason="ambiguous_product", stem_retry={"tried": cand, "variant_words": list(dv)})
                    continue
            else:
                if dv and rr.get("unresolved_reason") == "ambiguous":
                    return dict(r, unresolved_reason="ambiguous_product", stem_retry={"tried": cand, "variant_words": list(dv)})
                continue
            if dv and (any(v not in p702.NON_ADDING for v in dv) or nsets > 1):
                return dict(r, unresolved_reason="ambiguous_product", stem_retry={"tried": cand, "variant_words": list(dv)})
            if fform and sform in p702.CONFLICT_FORMS and self._p702_form_conflict(cand, sform):
                return dict(r, unresolved_reason="ambiguous_product", stem_retry={"tried": cand, "form_word": sform})
            if not read:
                rr = self._dr_line(it2, rr, items, used)
                if rr.get("status") != "resolved" or not rr.get("ingredients"):
                    continue
            if fform and rr.get("form_source") == "request" and not (it.get("form") or "").strip():
                rr["form_source"] = "line_word"       # the form word was written on the line; it is not a client field
            if not rr.get("form") and sform:
                rr["form"] = sform
            rr["input"] = src
            rr["stem_retry"] = {"read_as": cand, "dropped": list(dropped)}
            if dv:
                rr["stem_retry"]["variant_words"] = list(dv)
            return rr
        if len(cache) > 50000:
            cache.clear()
        cache[ck] = -1
        return r

    _P702_STEM_OK = frozenset(("brand", "brand_name", "formulary_code", "combination", "exact_alias", "exact", "dr_constituent"))
    _FORM_CODE = {"tablet": "tab", "capsule": "cap", "syrup": "liq", "suspension": "liq", "injection": "inj", "gel": "gel", "cream": "cream",
                  "ointment": "oint", "powder": "powder", "sachet": "powder", "drops": "drops", "spray": "spray", "lotion": "lotion",
                  "gargle": "gargle", "lozenge": "lozenge"}
    _FORM_KLASS = {"tab": "S", "cap": "S", "lozenge": "S", "liq": "L", "drops": "L", "powder": "L", "gargle": "L", "inj": "I",
                   "gel": "T", "cream": "T", "oint": "T", "lotion": "T", "spray": "T", "soap": "T", "shampoo": "T", "wash": "T", "serum": "T",
                   "liniment": "T", "paint": "T", "patch": "T", "inhaler": "H", "neb": "H"}

    def _p702_class_conflict(self, cand, written):
        """fix 3 (B6, B7): True when the brand's own products on record are all of a form class (oral solid, liquid, topical, injectable,
        inhaled) that cannot hold the form written on the line. A liquid may be oral or topical, so L and T are compatible. Unknown -> False."""
        try:
            w = [x for x in re.findall(r"[a-z]+", str(written).lower()) if p702.FORM_CANON.get(x)]
            if not w:
                return False
            kw = self._FORM_KLASS.get(self._FORM_CODE.get(p702.FORM_CANON[w[-1]]))
            if kw is None:
                return False
            from resolver.brandform import Line, _key
            from resolver import normalise as N
            idx = self.resolver._bf_index()
            words = Line(N.fold(cand), cut=False).words
            rows = ()
            for n in range(len(words), 0, -1):         # the longest start of the text that is a brand on record ("Hairbless with Biotin ..." -> "hairbless")
                rows = idx.get(_key(words[:n]), ())
                if rows:
                    break
            ks = {self._FORM_KLASS.get(x[1]) for x in rows if x[1]} - {None}
            if not ks or kw in ks:
                return False
            return not (kw in ("L", "T") and bool(ks & {"L", "T"}))
        except Exception:
            return False

    def _p702_form_conflict(self, cand, sform):
        """True when the brand has products on record and none of them is of the form the line states (a gargle of a syrup brand)."""
        try:
            from resolver.brandform import Line, _key
            from resolver import normalise as N
            idx = self.resolver._bf_index()
            line = Line(N.fold(cand), cut=False)
            rows = idx.get(_key(line.words), ())
            forms = {x[1] for x in rows if x[1]}
            return bool(forms) and CONFLICT_FORM_CLASS.get(sform, sform) not in forms
        except Exception:
            return False

    _P702_NOISE = frozenset(("water", "air", "silicon", "aloe", "sulphate", "sulfate"))

    def _p702_names_medicine(self, text, brand_check=True):
        """fix 5B (M1'): True when the text names a medicine, so the name rule (cosmetic, device) never hides the line: (a) the resolver calls the
        title or its first word `ambiguous`, or knows the first word as a brand of a medicine (a device title is exempt: a brace has no brand);
        (b) a medicated word anywhere in the title; (c) a word anywhere in the title that is exactly a table molecule name or alias that holds
        table rows. A word that states what the product lacks ("Sulphate Free") does not count."""
        try:
            if not isinstance(text, str):
                return False
            if p702.names_medicated(text):
                return True
            low = text.lower()
            cache = self.__dict__.setdefault("_p702_molword", {})
            for w in set(re.findall(r"[a-z][a-z0-9]{3,}", low)):
                if w in self._P702_NOISE or re.search(r"(?<![a-z])" + w + r"[\s-]+free(?![a-z])", low):
                    continue
                hit = cache.get(w)
                if hit is None:
                    rr = self.resolver.resolve(w)
                    hit = rr.get("status") == "resolved" and bool(rr.get("ingredients")) and all(
                        i.get("match") in ("exact_alias", "exact", "confirmed_fix") and i.get("has_pairs") for i in rr["ingredients"])
                    cache[w] = hit
                if hit:
                    return True
            if not brand_check:
                return False         # fix 6B: the medicated-word and table-molecule tests only (no brand / ambiguity test)
            if p702.is_device(text):
                return False
            head = p702.bar_cut(text)
            words = re.findall(r"[a-z0-9]+", head.lower())
            ckey = ("a", head.lower())
            hit = cache.get(ckey)
            if hit is None:
                hit = self.resolver.resolve(head).get("unresolved_reason") == "ambiguous"
                if not hit and words:
                    rr = self.resolver.resolve(words[0])
                    hit = rr.get("unresolved_reason") == "ambiguous" or (rr.get("status") == "resolved" and bool(rr.get("ingredients")) and all(
                        i.get("match") in ("brand", "brand_name") and i.get("has_pairs") for i in rr["ingredients"]))
                if not hit and words and self.drc is not None:
                    hit = self.drc.knows_word_as_medicine(words[0], p702.MEDICATED)     # DR knows the first word as a medicated brand
                cache[ckey] = hit
            return bool(hit)
        except Exception:
            return True

    _FORM_CLASS_OF_DR = (("T", ("gel", "cream", "ointment", "lotion", "external", "topical", "shampoo", "wash", "soap", "spray")),
                         ("I", ("inject", "infusion")), ("S", ("tablet", "capsule", "tab", "cap")), ("L", ("syrup", "suspension", "solution", "drops", "liquid")))

    def _p702_cand_classes(self, text, r):
        """The form classes of the product a reading names: a DR product by its own form or route, else the brand's products on record
        (the longest start of the text that is a brand). Empty = unknown."""
        try:
            if r.get("dr"):
                w = str((r.get("dr") or {}).get("product_name") or "").lower()      # the product's own name first ("Powergesic Plus Tablet"): the line's
                try:
                    rec, _why = self.drc.match(text if "|" not in text else p702.bar_cut(text), None)
                    w += " " + " ".join(str(x) for x in (rec.get("all_forms") or [])).lower() if rec else ""
                except Exception:
                    pass
                got = {k for k, ws in self._FORM_CLASS_OF_DR if any(x in w for x in ws)}        # form word was copied onto r["form"], so it says nothing
                if got:
                    return got
                w = (str(r.get("form") or "") + " " + str(r.get("route") or "")).lower()
                return {k for k, ws in self._FORM_CLASS_OF_DR if any(x in w for x in ws)}
            from resolver.brandform import Line, _key
            from resolver import normalise as N
            idx = self.resolver._bf_index()
            words = Line(N.fold(p702.bar_cut(text)), cut=False).words
            for n in range(len(words), 0, -1):
                rows = idx.get(_key(words[:n]), ())
                if rows:
                    return {self._FORM_KLASS.get(x[1]) for x in rows if x[1]} - {None}
        except Exception:
            pass
        return set()

    _TITLE_VARIANTS = frozenset(("s", "d", "m", "ds", "xt", "ls", "plus", "forte", "kid", "kids", "junior", "sp", "cr", "sr", "od", "mr", "max"))

    def _p702_product_variants(self, text, r):
        """The variant words (S, Plus, Forte, DS, XT, LS, Kid, Junior ...) in the NAME of the product a reading names: a DR product by its name,
        a brand read by the longest start of the text that is a brand on record. None when the product is not known."""
        try:
            if r.get("dr"):
                name = str((r["dr"] or {}).get("product_name") or "")
                return {w for w in re.findall(r"[a-z0-9]+", name.split("|")[0].lower()) if w in self._TITLE_VARIANTS}
            from resolver.brandform import Line, _key
            from resolver import normalise as N
            idx = self.resolver._bf_index()
            words = Line(N.fold(p702.bar_cut(text)), cut=False).words
            for n in range(len(words), 0, -1):
                if idx.get(_key(words[:n]), ()):
                    return {w for w in (str(x).lower() for x in words[:n]) if w in self._TITLE_VARIANTS}
        except Exception:
            pass
        return None

    def _p702_two_readings(self, it0, rh, rw, items, mark):
        """fix 4 + 5B: a "|" title read two ways (the head, the whole title). 1. A reading is dropped when (a) it is a specific DR product
        whose own form class conflicts with a form word written in the title (a tablet product for a "Gel" title; a reading of a molecule, a
        generic or a brand is never dropped by form), or (b) the product it names lacks a variant word the title head writes (S, Plus, Forte,
        DS, XT, LS, Kid, Junior) or has one the title lacks. Both dropped: the line is unresolved. 2. Of those left, a superset of the other is
        taken (the whole title when equal). 3. Neither: the UNION, marked partly_checked, but only of two exact product / brand readings: a
        reading with a loose word match never joins a union. `mark` = [items before head, items after head]."""
        text = it0.get("text") or it0.get("brand_name") or ""
        head = p702.bar_cut(text)
        kws = {self._FORM_KLASS.get(self._FORM_CODE.get(p702.FORM_CANON[x])) for x in re.findall(r"[a-z]+", text.lower()) if x in p702.FORM_CANON} - {None}
        want_var = {w for w in re.findall(r"[a-z0-9]+", head.lower()) if w in self._TITLE_VARIANTS}

        def form_ok(t, r):
            if r.get("dr") and kws:
                ks = self._p702_cand_classes(t, r)
                if ks and not any(k in ks or (k in ("L", "T") and ks & {"L", "T"}) for k in kws):
                    return False
            return True

        def var_ok(t, r):
            have = self._p702_product_variants(t, r)
            # fix7 (BV1): a conflict only when the product on record holds a variant word and it differs; a record with none is no conflict
            return not have or have == want_var
        mh = {int(i["mol_id"]) for i in rh["ingredients"]}
        mw = {int(i["mol_id"]) for i in rw["ingredients"]}
        fh, fw = form_ok(head, rh), form_ok(text, rw)
        if fh != fw and not (mh & mw):
            fh = fw = True         # a form-conflicting reading that shares no molecule with the other is a second possible product: union, never a silent loss
        if not fh and not fw and mh == mw:
            fh = fw = True         # fix7 (BV1, Montair LC Kid | Tablet): both readings are one product's molecules (only its form differs): read them, as 7.0.1 did
        okh, okw = fh and var_ok(head, rh), fw and var_ok(text, rw)
        if not okh and not okw and (fh or fw):
            # fix7 (BV1): dropped by variant alone: keep the reading 7.0.1 gives (the whole title), never no_match
            if fw:
                del items[mark[0]:mark[1]]
                return self._p702_keep_written(rw, rh, text)
            del items[mark[1]:]
            return self._p702_keep_written(rh, rw, text)
        if not okh and not okw:
            del items[mark[0]:]
            return {"input": rw.get("input") or text, "status": "unresolved", "ingredients": [], "form": None, "route": None, "form_source": "none",
                    "unresolved_reason": "no_match", "candidate_sets": []}
        if not okw:
            del items[mark[1]:]
            return self._p702_keep_written(rh, rw, text)
        if not okh:
            del items[mark[0]:mark[1]]
            return self._p702_keep_written(rw, rh, text)
        # a loose reading (a loose word match, or a read the resolver itself flags as two sources that disagree) never joins or beats an exact one
        anyweak = lambda x: any(i.get("match") in self._P702_WEAK for i in x["ingredients"]) or bool(x.get("sources_disagree"))
        if anyweak(rw) != anyweak(rh):
            if anyweak(rw):
                del items[mark[1]:]
                return self._p702_keep_written(rh, rw, text)
            del items[mark[0]:mark[1]]
            return self._p702_keep_written(rw, rh, text)
        if mh <= mw:
            del items[mark[0]:mark[1]]
            return self._p702_keep_written(rw, rh, text)
        if mw <= mh:
            del items[mark[1]:]
            return self._p702_keep_written(rh, rw, text)
        if anyweak(rw):                       # both loose: the whole title, as 7.0.1 read it
            del items[mark[0]:mark[1]]
            return rw
        r = dict(rh)
        r["ingredients"] = list(rh["ingredients"]) + [i for i in rw["ingredients"] if int(i["mol_id"]) not in mh]
        r["partly_checked"] = True
        r["detail"] = "two readings of this product title were combined"
        r["unchecked_parts"] = list(rh.get("unchecked_parts") or []) + [
            {"text": text, "reason": "partly_checked", "detail": r["detail"]}]
        return r

    _P702_ABBREV = {"dha": "docosahexaenoic acid", "ara": "arachidonic acid", "epa": "eicosapentaenoic acid", "gla": "gamma linolenic acid",
                    "coq10": "coenzyme q10", "nac": "n-acetylcysteine", "cla": "conjugated linoleic acid", "hmb": "beta-hydroxy beta-methylbutyrate",
                    "msm": "methylsulfonylmethane", "dhea": "dehydroepiandrosterone", "lcpufa": "docosahexaenoic acid"}

    def _p702_add_written(self, r, text):
        """fix 5B + fix7 (m-a): a DR product read of a shop title keeps a molecule that the title writes explicitly as a word of its own
        ("with DHA, ARA & Folic Acid" -> DHA): (a) one the plain resolver read from the whole title; (b) one a common abbreviation of the
        title (DHA, ARA, EPA, GLA, CoQ10, NAC ...) names, by the abbreviation or its long form read as an exact alias."""
        try:
            have = {int(i["mol_id"]) for i in r["ingredients"]}
            low = text.lower()
            add = []
            base = self.resolver.resolve(text)
            if base.get("status") == "resolved":
                for i in base.get("ingredients") or ():
                    if int(i["mol_id"]) in have:
                        continue
                    for w in set(re.findall(r"[a-z][a-z0-9]{2,}", low)):
                        if re.search(r"(?<![a-z])" + w + r"[\s-]+free(?![a-z])", low) or w in self._P702_NOISE:
                            continue
                        rr = self.resolver.resolve(w)
                        if rr.get("status") == "resolved" and any(int(x["mol_id"]) == int(i["mol_id"]) and x.get("match") in ("exact_alias", "exact", "confirmed_fix")
                                                                  for x in rr.get("ingredients") or ()):
                            add.append(dict(i))
                            have.add(int(i["mol_id"]))
                            break
            for ab in sorted(set(re.findall(r"[a-z][a-z0-9]{2,}", low)) & set(self._P702_ABBREV)):
                for q in (ab, self._P702_ABBREV[ab]):
                    rr = self.resolver.resolve(q)
                    ings = rr.get("ingredients") or ()
                    if rr.get("status") == "resolved" and len(ings) == 1 and ings[0].get("match") in ("exact_alias", "exact", "confirmed_fix"):
                        if int(ings[0]["mol_id"]) not in have:
                            add.append(dict(ings[0]))
                            have.add(int(ings[0]["mol_id"]))
                        break
            if add:
                r = dict(r, ingredients=list(r["ingredients"]) + add)
        except Exception:
            pass
        return r

    def _p702_keep_written(self, r, other, text):
        """fix 5B: an ingredient the title writes explicitly ("with DHA, ARA & Folic Acid") that the chosen reading lacks but the other reading
        read is kept."""
        try:
            have = {int(i["mol_id"]) for i in r["ingredients"]}
            low = text.lower()
            add = []
            for i in other["ingredients"]:
                if int(i["mol_id"]) in have or i.get("match") in self._P702_WEAK:
                    continue
                for w in set(re.findall(r"[a-z][a-z0-9]{2,}", low)):
                    if re.search(r"(?<![a-z])" + w + r"[\s-]+free(?![a-z])", low) or w in self._P702_NOISE:
                        continue
                    rr = self.resolver.resolve(w)
                    if rr.get("status") == "resolved" and any(int(x["mol_id"]) == int(i["mol_id"]) and x.get("match") in ("exact_alias", "exact", "confirmed_fix")
                                                              for x in rr.get("ingredients") or ()):
                        add.append(i)
                        break
            if add:
                r = dict(r, ingredients=list(r["ingredients"]) + add)
        except Exception:
            pass
        return r

    def _p702_line(self, req, it0, items, dr_used):
        """One line -> ("not_medicine", entry) | ("read", r, from_catalogue, named, it_used). The client catalogue first, then the existing tiers,
        then the stem retry, the flavour rule and the name rule for a line nothing read. A shop title with a "|" is read by the text before
        the "|" first; only when that head does not read is the whole title read (7.0.1 read some of them as a Data Requisite product name)."""
        tries = [it0]
        if it0.get("bar_head"):
            # fix 3 (B4, B8): the text before the first "|" is read FIRST; the whole title only when the head is unread, so the whole-title
            # reading never drops an ingredient the head reads, and a title 7.0.1 read partly is still read partly
            tries = [dict(it0, **it0["bar_head"]), it0]
        head_r, mark, low_nm, pend_nm, head_cat = None, [len(items), len(items)], None, None, None
        uid_bases = []
        for n, it in enumerate(tries):
            last = n == len(tries) - 1
            named = any((it.get(k) or "").strip() for k in _NAME_FIELDS)
            cat_r, cat, nm_hit = None, None, None
            if self.client_cat is not None:  # 7.0.2 fix 6: the catalogue row is looked up first but read AFTER the checker's tiers (the checker reads first)
                cat = self._p702_catalogue(it)
                if cat is not None and cat[0] == "low_non_medicine":
                    low_nm, cat = cat[1], None
                if cat is not None and cat[0] == "not_medicine":
                    # fix 6B: a non_medicine row never labels a title that carries a medicated word or a checker substance name (head or whole)
                    txt = it0.get("text") or it0.get("brand_name") or it.get("text") or ""
                    # fix 8 (B2): and never a title with an oral or dose-form word (such a line stays unresolved)
                    if _p702_has_dose_form(txt) or _p702_has_dose_form(it.get("text") or it.get("brand_name") or ""):
                        pass
                    elif not (self._p702_names_medicine(txt, False) or self._p702_names_medicine(it.get("text") or it.get("brand_name") or "", False)):
                        nm_hit = cat[1]
                    cat = None
            if named:  # a resolver without resolve_fields fails the request: a name field is never silently dropped
                kw = {}
                if req["v6"] and it.get("strength_text") and (it.get("brand_name") or "").strip():
                    kw["brand_text"] = (it["brand_name"].strip() + " " + it["strength_text"]).strip()
                r = dict(self.resolver.resolve_fields(it["text"], code=it["code"], form=it["form"], route=it["route"],
                                                      generic_name=it.get("generic_name"),
                                                      brand_name=it.get("brand_name"), **kw))
            else:
                r = dict(self.resolver.resolve(it["text"], code=it["code"],
                                               form=it["form"], route=it["route"]))
            base_r = r
            if self.drc is not None:  # V7 integ hook: the line exactly names a DR product -> its constituents
                r = self._dr_line(it, r, items, dr_used)
                if (it.get("code") or "").strip() and not self._code_given(it) and base_r.get("status") == "resolved" and base_r.get("ingredients"):
                    uid_bases.append(base_r)      # fix 16 (C1): every try's own table reading (the head of a "|" title too), not only the last
            if last and head_r is None:      # (when the head read, the whole title is not stem-read: that would only re-read the head)
                r = self._p702_stem(it, r, items, dr_used)      # 7.0.2: a line still no_match is retried on its stem
            if not named and r.get("status") == "resolved" and not r.get("dr"):
                r = self._p702_prefix(it, r)
            r, _fl = p702.drop_flavour_ingredients(r, it.get("text") or it.get("brand_name"))   # 7.0.2: a flavour word is never an ingredient
            if _fl:
                r["flavour_words_not_read"] = _fl
            checker_read = r.get("status") == "resolved" and bool(r.get("ingredients"))
            nm_hit = nm_hit or pend_nm
            if nm_hit is not None and not checker_read and head_r is None:
                # fix 6 (R4): a catalogue non_medicine row applies only when the checker read nothing; never hides a medicine the checker reads
                if last:
                    return "not_medicine", dict(nm_hit, line_id=it0["line_id"], text=it0.get("text") or (it0.get("brand_name") or "").strip() or (it0.get("code") or ""))
                pend_nm = nm_hit
            # fix 8 (B1): the catalogue row is merged ONLY on the reading finally kept for the line (after the head try, the whole-title try
            # and the stem retry have all run); never on the head try of a "|" title
            if cat is not None and not last:
                head_cat = cat
            use_cat = cat if cat is not None else head_cat
            if use_cat is not None and last and head_r is None:
                r, cat_r = self._p702_merge(it, r, use_cat[1])
                cat_r = r if cat_r else None
            if r.get("status") == "resolved" and r.get("ingredients"):
                if head_r is None and len(tries) == 2 and n == 0:
                    head_r, mark[1] = (r, named), len(items)          # the head reads: the whole title is read too, and wins only if it holds every molecule the head reads
                    continue
                if head_r is not None:
                    r = self._p702_two_readings(it0, head_r[0], r, items, mark)
                    named = head_r[1] if r is head_r[0] else named
                    if use_cat is not None:
                        r, cat_r = self._p702_merge(it, r, use_cat[1])
                        cat_r = r if cat_r else None
                break
            if head_r is not None:
                r, named = head_r
                del items[mark[1]:]
                if use_cat is not None:
                    r, cat_r = self._p702_merge(it, r, use_cat[1])
                    cat_r = r if cat_r else None
                break
            if last and cat_r is None and low_nm is None and p702.non_medicine_rule(it.get("text") or it.get("brand_name") or it.get("generic_name")) and not r.get("dr") \
                    and not self._p702_names_medicine(it.get("text") or it.get("brand_name") or it.get("generic_name")):
                return "not_medicine", {"line_id": it0["line_id"], "text": it0.get("text") or (it0.get("brand_name") or "").strip(),
                                        "kind": "non_medicine", "basis": "name_rule"}
        if it0.get("bar_title") and r.get("dr") and r.get("status") == "resolved":
            r = self._p702_add_written(r, p702.bar_cut(it0.get("text") or ""))
        if r.get("status") == "resolved" and r.get("ingredients"):
            r = self._p702_written_salt(it0.get("text") or it0.get("brand_name") or "", r)
        if uid_bases and r.get("status") == "resolved" and r.get("dr"):
            for ub in uid_bases:
                r = self._p702_uid_brand_add(r, ub)
            r = self._p702_written_salt(it0.get("text") or it0.get("brand_name") or "", r)
        if low_nm is not None:
            r = dict(r, client_catalogue_low_confidence=True, client_catalogue=dict(low_nm, via="text"))
        return "read", r, cat_r is not None, named

    def _several_medicines(self, it, r, ings, groups, req, unresolved):
        """fix3 (B2): a text line that read as two or more distinct molecules and is not ONE known combination product (a set the
        table or catalog names, or the name of a known combination whose own ingredients these are) is several medicines,
        whatever the separator: each molecule is a line of its own so every pair among them is checked (never dropped as the
        same line), and the line is listed in `unresolved` with the reason. -> the groups."""
        fn = getattr(self.resolver, "one_product", None)
        mols = {int(i["mol_id"]) for i in ings}
        if fn is None or len(mols) < 2:
            return groups
        try:
            # fix 11 (L1): the written "calcium" kept next to the brand's own salt is part of that one product, not a second medicine
            if fn(it.get("text") or "", mols - set(r.get("kept_written") or ()), _catalog_combinations()):
                return groups
            if self._classify is not None:
                f_form, f_route, _src = self.line_form_fields(r, it)
                if self._classify(f_form, f_route, ())["local"]:
                    return groups        # a skin / eye / ear / nose product listing: no systemic pair is ever checked on it
        except Exception:
            return groups
        unresolved.append({"line_id": it["line_id"], "text": it.get("text") or "", "reason": self.SPLIT_REASON, "part_of_line": True,
                           "did_you_mean": []})
        seen, out = set(), []
        for i in ings:
            if int(i["mol_id"]) not in seen:
                seen.add(int(i["mol_id"]))
                out.append([i])
        req.setdefault("pre_notes", []).append(
            "line %s reads as %d different medicines on one line (%s) and is not one known combination product; every pair among them "
            "was checked, and a dose written on the line was not attributed to any of them." % (
                it["line_id"], len(out), " + ".join(str(g[0].get("name")) for g in out)))
        return out

    def _dr_split(self, text):
        """V7 integ: 'A + B' where a part exactly names a DR product -> [{'text','ok'}] in the shape of the base splitter"""
        got = self.drc.split(text) if "|" not in text else None
        if not got:
            return None
        out = []
        for p in got:
            ok = p["dr"] or dict(self.resolver.resolve(p["text"])).get("status") == "resolved"
            out.append({"text": p["text"], "ok": ok})
        return out if len(out) >= 2 and all(p["ok"] for p in out) else None  # a part nobody reads: leave the line to the base (never drop a part)

    def _dr_basekeys(self):
        """fix1 (B2): every table molecule name and base alias key (normalised)"""
        k = getattr(self, "_drk", None)
        if k is None:
            res = self.resolver
            k = self._drk = frozenset({drconst.light(n) for n in getattr(res, "names", {}).values() if n}
                                      | {drconst.light(a) for a in getattr(res, "alias", {})})
        return k

    def _dr_nametokens(self):
        """fix1 (B3): single words (5+ letters) that are a table molecule name or a preferred alias of a molecule with pair rows"""
        t = getattr(self, "_drt", None)
        if t is None:
            res = self.resolver
            inn = getattr(res, "_inn", ())
            pm = set()
            for a, v in getattr(res, "alias", {}).items():
                if a in inn and v[0] and any(res.has_pairs(m) for m in v[0]):
                    pm.add(drconst.light(a))
            names = {drconst.light(n) for n in getattr(res, "names", {}).values() if n}
            t = self._drt = frozenset(x for x in (names | pm) if re.fullmatch(r"[a-z]{5,}", x))
        return t

    _DR_BRANDISH = {"brand", "brand_name", "formulary_code", "combination"}
    _DR_REPLACE = {"token_longest", "fuzzy", "spelling_assumed"}

    def _base_would_split(self, it, r):
        """True when fix3's _several_medicines would have split this resolved base reading into one line per molecule."""
        try:
            if r.get("status") != "resolved":
                return False
            mols = {int(i["mol_id"]) for i in (r.get("ingredients") or [])}
            fn = getattr(self.resolver, "one_product", None)
            if fn is None or len(mols) < 2 or fn(it.get("text") or "", mols, _catalog_combinations()):
                return False
            if self._classify is not None:
                f_form, f_route, _src = self.line_form_fields(r, it)
                if self._classify(f_form, f_route, ())["local"]:
                    return False
            return True
        except Exception:
            return False

    def _dr_line(self, it, r, items, used):
        """V7 integ: replace the base answer of a line that exactly names a DR product. A line the base resolver read as a plain generic
        (or any other non-brand tier) is left alone; a brand read is kept and the DR constituents are added to it."""
        try:
            if self._code_given(it) or any((it.get(k) or "").strip() for k in _NAME_FIELDS):
                return r        # (13 Dec: a code the formulary does not know is no code: the line is read as its text)
            text = it.get("text") or ""
            if not text.strip():
                return r
            pw = getattr(self.resolver, "plain_word", None)
            if pw is not None and pw(text):
                return r           # fix 13 (R-B): "lemon", "tulsi" is the word, never a DR product's composition
            if r.get("status") == "resolved" and r.get("ingredients") and not r.get("unchecked_parts"):
                m = {i.get("match") for i in r["ingredients"]}
                if not (m <= (self._DR_BRANDISH | self._DR_REPLACE)):
                    return r
            if drconst.light(text) in self._dr_basekeys():
                return r   # fix1 (B2): a line that IS a table molecule name or a base alias key keeps the base reading; no DR product key overrides it
            rec, why = self.drc.match(text, it.get("form"))
            if rec is None:
                if why == "ambiguous":
                    r = dict(r, dr_ambiguous=True)
                return r
            bad = drconst.name_mismatch(rec, self._dr_nametokens(), getattr(self.resolver, "names", None))
            if bad:
                return r   # fix1 (B3): DR's composition contradicts its own product name: the base reading (or 'unresolved') stands
            # fix round 1 (gate B1): a DR drug product is read from DR as in 7.0.0; the name never drops or replaces its composition
                return r   # 7.0.1: DR's composition contradicts the active its own product name states: the base reading stands
            split = self._base_would_split(it, r)
            r2, virt, plan = drconst.apply(self, it, r, rec, items, {"used": used})
            if rec.get("kind") == "otc" and not r2.get("dr_checkable", True):
                return r   # 7.0.1: nothing checkable in the name or in DR's list: the line stays as 6.0.2 read it (unresolved), never resolved on nothing
            if split:   # the base reading split this line into several medicines and checked every pair among them: those alerts stay (no alert is lost)
                r2["dr"]["pairs_among_constituents_kept"] = ("the base reading took this line for several medicines and checked every pair among them; "
                                                              "those pairs stay in the alerts")
            items.extend(virt)
            return r2
        except Exception:
            return r

    def _v6_groups(self, it, r, ings, req, named):
        """ (V6 path): two different medicines named on one line are two lines, never one merged line. A line whose name fields disagree
        (generic against brand, catalog against brand), or whose free text names a medicine its name fields do not, is split into one line per
        source; the answer says so. -> list of ingredient lists (one when nothing disagrees)."""
        try:
            groups = []
            if r.get("sources_disagree") and len({i.get("match") for i in ings}) > 1:
                for mt in ("generic_name", "brand_name"):
                    g = [i for i in ings if i.get("match") == mt]
                    if g:
                        groups.append(g)
            else:
                groups.append(ings)
            txt = (it.get("text") or "").strip()
            if named and txt:
                rt = dict(self.resolver.resolve(txt, code=None, form=it["form"], route=it["route"]))
                have = {i["mol_id"] for i in ings}
                extra = [i for i in (rt.get("ingredients") or []) if i["mol_id"] not in have] if rt.get("status") == "resolved" else []
                if extra and not (have <= {i["mol_id"] for i in rt.get("ingredients") or []}):
                    groups.append(extra)
                elif extra and rt.get("status") == "resolved":
                    groups.append(extra)
            if len(groups) > 1:
                req.setdefault("pre_notes", []).append(
                    "line %s names more than one medicine in its fields (%s); they were checked as separate lines (%s), so a pair between them is checked, and a dose written on the line was not attributed to any of them." % (
                        it["line_id"], " | ".join(" + ".join(str(i.get("name")) for i in g) for g in groups),
                        ", ".join(it["line_id"] if k == 0 else "%s~%d" % (it["line_id"], k + 1) for k in range(len(groups)))))
                return groups
        except Exception:
            pass
        return [ings]

    def _has_rows(self):
        """Fallback when the resolver gives no has_pairs: molecules with any table row."""
        if self._rows is None:
            pairs = getattr(self.engine, "_pairs", None)
            s = set()
            if pairs:
                for a, b in pairs:
                    s.add(a)
                    s.add(b)
            self._rows = s if pairs else False
        return self._rows

    def _no_row_pairs(self, lines, alerts, suppressed_pairs):
        """Cross-line systemic mol pairs with no alert and no suppression record (and no table row)."""
        seen = {tuple(sorted((a["mol_a"], a["mol_b"]))) for a in alerts}
        for sp in suppressed_pairs:
            seen.add(tuple(sorted((sp["mol_a"], sp["mol_b"]))))
        lookup = getattr(self.engine, "lookup", None)
        sys_lines = []
        for ln in lines:
            if self._classify is not None:
                try:
                    if self._classify(ln.get("form"), ln.get("route"), ())["local"]:
                        continue
                except Exception:
                    pass
            sys_lines.append({int(i["mol_id"]) for i in ln["ingredients"]})
        out = set()
        for i in range(len(sys_lines)):
            for j in range(i + 1, len(sys_lines)):
                for x in sys_lines[i]:
                    for y in sys_lines[j]:
                        if x == y:
                            continue
                        k = (x, y) if x < y else (y, x)
                        if k in seen or k in out:
                            continue
                        if lookup is not None and lookup(*k) is not None:
                            continue
                        out.add(k)
        return sorted(out)

    @staticmethod
    def line_form_fields(r, it):
        """(form, route, form_source) the engine sees for a resolved line.
        form_source is the resolver's own value. It is 'request' only where the CLIENT's structured form/route
        produced it; a local word the resolver read from the line's text is never promoted to 'request'. A missing or
        unknown value is 'none' (the engine never treats a line from text as structured)."""
        form, route, fs = r.get("form"), r.get("route"), r.get("form_source")
        if fs not in ("formulary_code", "formulary_exact", "request", "line_word", "none"):
            fs = "none"
        c_form, c_route = (it.get("form") or "").strip(), (it.get("route") or "").strip()
        if fs == "request" and not (c_form or c_route):
            fs = "none"  # 'request' without a client field is not a client field
        if fs in ("line_word", "none", "formulary_code", "formulary_exact") and c_route:
            try:
                from engine.core import STRUCTURED_LOCAL, _norm_val
                from resolver.normalise import canonical_route
                ok = canonical_route(it["route"]) and canonical_route(it["route"]) == route
            except Exception:
                ok = False
            if ok:
                # the client's own route is a structured field: the line is judged on it, and a LOCAL form word that
                # came from the line's text is not a structured field (a plain dosage form stays: it can contradict)
                if fs in ("line_word", "none") and form and _norm_val(form) in STRUCTURED_LOCAL:
                    form = None
                fs = "request"
        return form, route, fs

    def _skin_fields(self, ings, form, route, fs, text=None):
        """fix 24: the engine sees a skin line as one (the resolver's own test, skin_line_kind) whatever the source of its composition: a
        client catalogue row that states a skin form and the topical route, a brand-index or DR line.  Only the engine's copy of form / route /
        form_source changes, and only where the engine would not already know a local kind; the resolved line is echoed untouched."""
        try:
            from engine.core import line_local_kind
            if line_local_kind(form, route, fs) or not self.resolver.skin_line_kind(ings, form, route, text):
                return form, route, fs
        except Exception:
            return form, route, fs
        return "for external use", "topical", "line_word"

    def _did_you_mean(self, r, reason, names, lookups):
        """The did_you_mean names of one unchecked line or part: the resolver's candidates; when there are none, its
        spelling suggestions. A line sent by name fields, and a part of a line, carry no suggestions of their own, so
        each of `names` that was not recognised is read alone for them. Display only: none of this is ever checked.
        `lookups` is the request's remaining number of such extra reads, held in a one-item list."""
        out = (did_you_mean(r.get("part_suggestions") and r.get("suggestions"))
               or did_you_mean(r.get("candidate_sets")) or did_you_mean(r.get("candidates"))
               or did_you_mean(r.get("suggestions")))
        if out or reason not in ("no_match", "combination_component_unresolved"):
            return out
        found = []
        for name in names:
            name = (name or "").strip()
            if name and len(name) <= STRING_MAX and lookups[0] > 0:
                lookups[0] -= 1
                x = self.resolver.resolve(name, code=None, form=None, route=None)
                found.extend(x.get("suggestions") or [a["read_as"] for a in x.get("spelling_assumed") or ()])
        return did_you_mean(found)

    def check(self, raw):
        """bytes -> (status, dict, info). Never a partial answer. info feeds the request log
        (counts + unresolved/no-data names only; never other item text) and the service's unrecognised-name log
        (info["unrecognised"]: the name strings that were not resolved)."""
        t0 = time.perf_counter()
        info = {}
        try:
            req = self.parse(raw)
        except BadRequest as e:
            return 400, self.error(str(e)), info
        except Exception:  # any other parse failure is still a client error, never a dropped connection
            return 400, self.error("bad request"), info
        items, min_grade = req["items"], req["min_grade"]
        info.update(client_ref=req["client_ref"], context_present=req["context_present"], n_items=len(items))
        with v6n.active(req["v6"]):  # the name rescue is a V6-path change only
            return self._check_body(req, self._split_lines(req, items), min_grade, t0, info)

    def _check_body(self, req, items, min_grade, t0, info):
        try:
            resolved, unresolved, lines, nodata, unrecognised = [], [], [], [], []
            not_medicine, skipped = [], set()
            lookups = [SPELLING_LOOKUPS_MAX]
            dr_used = {it["line_id"] for it in items}
            ungraded_only = getattr(self.engine, "ungraded_only_mols", set)()
            for it in items:
                if it.get("dr_virtual"):  # V7 integ hook: a constituent line made from a DR product; read by the V5 layer only
                    resolved.append(drconst.virtual_r(it))
                    continue
                got = self._p702_line(req, it, items, dr_used)
                if got[0] == "not_medicine":
                    not_medicine.append(got[1])
                    skipped.add(it["line_id"])
                    continue
                r, cat_r, named = got[1:]
                # fix 3: _p702_line answers a bool (from the client catalogue); the checks below test `cat_r is None`. Without this the
                # several-medicines and name-field-split rules never ran on any line in 7.0.2 (a line of loose reads lost its flag and the
                # pairs among its molecules).
                cat_r = r if cat_r else None
                rm = getattr(self.resolver, "redirect_mols", None)
                if rm is not None and r.get("status") == "resolved":
                    r = rm(r)          # fix 14 (A): vitamin K2 / MK7 -> vitamin K, vitamin B6 -> pyridoxine, fish oils -> omega-3 ... (existing molecules)
                bc = getattr(self.resolver, "brand_conflict", None)
                if bc is not None and r.get("status") == "resolved":
                    c = bc(it.get("brand_name") or it.get("text") or "", r)
                    if c is not None:
                        r["brand_conflict"] = c         # fix 14 (B, D-232): information only, no reading, alert or status depends on it
                r["line_id"] = it["line_id"]
                if it.get("split_from"):
                    r["split_from"] = it["split_from"]
                # echoed untouched, no effect on the check (reserved for v2). `status` is the resolver's own key
                # (resolved/unresolved), so the item's status is echoed as `item_status`.
                r["item_status"], r["start"], r["stop"] = it["status"], it["start"], it["stop"]
                r.setdefault("form_known", None)
                r.setdefault("local_kind", None)  # replaced by the engine's per-line answer below
                shown = it["text"] or (it.get("generic_name") or "").strip() or (it.get("brand_name") or "").strip()
                if (not shown) and (it["code"] or "").strip() and r.get("unresolved_reason") == "empty":
                    r["unresolved_reason"] = "no_match"  # a code-only line with an unknown code: not "empty"
                resolved.append(r)
                if r.get("status") == "resolved":
                    ings = r.get("ingredients") or []
                    f_form, f_route, f_src = self.line_form_fields(r, it)
                    f_form, f_route, f_src = self._skin_fields(ings, f_form, f_route, f_src, it.get("text") or it.get("brand_name") or it.get("generic_name"))
                    if req["v6"] and it.get("generic_not_used"):
                        req.setdefault("pre_notes", []).append("line %s: the generic %r was not used: the catalog id names %s (the catalog id is read first)." % (
                            it["line_id"], it["generic_not_used"], " + ".join(i.get("name") or "?" for i in ings)))
                    groups = self._v6_groups(it, r, ings, req, named) if (req["v6"] and cat_r is None) else [ings]
                    if r.get("dr_nomol"):
                        groups = []  # V7 integ: a DR product with no table molecule has no engine line (its other constituents are read by V5)
                    if len(groups) == 1 and cat_r is None and not named and not self._code_given(it) and not self._cat_row_reads(it, [i for i in ings if not p702.is_excipient(i.get("name"))]) and (not r.get("dr") or (r["dr"] or {}).get("pairs_among_constituents_kept")):   # V7: a line that exactly names a DR product is one product (its composition is DR's), unless the base reading split it (then it splits as before: no alert is lost)
                        groups = self._several_medicines(it, r, ings, groups, req, unresolved)
                    for gi, gings in enumerate(groups):
                        lines.append({"line_id": it["line_id"] if gi == 0 else "%s~%d" % (it["line_id"], gi + 1), "ingredients": gings,
                                      "form": f_form, "route": f_route, "form_source": f_src,
                                      **({"item_id": it["line_id"], "split": True} if len(groups) > 1 else {}),
                                      # the words written about the line, read only for the topical cap (engine.caps)
                                      "written": [it.get(k) for k in ("text", "brand_name", "generic_name", "form")],
                                      "item_status": it.get("status"),      # fix7 (m-b): the aspirin total counts only planned / active lines
                                      # GRADING step 1: what the line-status rules read (origin, dates, PRN, prescribed duration)
                                      "origin": it.get("origin"), "start": it.get("start"), "stop": it.get("stop"),
                                      "prn": it.get("prn"), "duration": it.get("duration"),
                                      # a line with a part left unchecked may be a combination: its dose is nobody's
                                      "dose": None if (r.get("unchecked_parts") or len(groups) > 1) else it["dose"],
                                      # the words the dose rules (engine.dose_rules, D-228) read for the strength and the frequency
                                      "rx": {"frequency": it.get("frequency"), "dosage": it.get("rx_dosage"), "strength": it.get("strength_text"), "text": it.get("text"),
                                             "brand": it.get("brand_name"), "generic": it.get("generic_name")},
                                      "geri": {"prn": it["prn"], "release": it["release"],
                                               "daily_dose": None if (r.get("unchecked_parts") or len(groups) > 1) else it["daily_dose"],
                                               "dose_unit": it["dose_unit"],
                                               "start_date": it["start"][:10] if it["start"] else None,
                                               "route": (it["route"] or "").strip().lower()
                                               if (it["route"] or "").strip().lower() in RULE_ROUTES else None}})
                    for ing in ings:
                        hp = ing.get("has_pairs")
                        if hp is None:
                            rows = self._has_rows()
                            hp = True if rows is False else (int(ing["mol_id"]) in rows)
                        # keyed on GRADED rows: ungraded rows alone never silence the notice
                        reason = ("no table rows" if hp is False
                                  else "no graded table rows" if int(ing["mol_id"]) in ungraded_only else None)
                        if reason:
                            nodata.append({"line_id": it["line_id"], "text": r.get("input", it["text"]),
                                           "mol_id": ing["mol_id"], "name": ing.get("name"),
                                           "reason": reason})
                    for part in r.get("unchecked_parts") or []:
                        # a partly checked line lists each part it could not check, so it cannot be missed
                        unresolved.append({"line_id": it["line_id"], "text": part.get("text"),
                                           "reason": part.get("reason") or "not_checkable_component",
                                           **({"detail": part["detail"]} if part.get("detail") else {}),
                                           "part_of_line": True,
                                           "did_you_mean": self._did_you_mean(
                                               part, part.get("reason"), [part.get("text")], lookups)})
                        unrecognised.append(part.get("text"))
                else:
                    reason = r.get("unresolved_reason") or "no_match"
                    names = [(it.get(k) or "").split(" | ", 1)[0] for k in _NAME_FIELDS] if named else []
                    unresolved.append({"line_id": it["line_id"], "text": shown or (it["code"] or ""),
                                       "reason": reason,
                                       **({"client_catalogue_low_confidence": True} if r.get("client_catalogue_low_confidence") else {}),
                                       "did_you_mean": self._did_you_mean(r, reason, names, lookups)})
                    # the log takes the name strings the resolver read, never a code: with a name field sent, those are
                    # the name fields (text is not read then)
                    if named:
                        unrecognised.extend((it.get(k) or "").split(" | ", 1)[0] for k in _NAME_FIELDS)
                    else:
                        unrecognised.append(it["text"])
            if skipped:
                items = [x for x in items if x["line_id"] not in skipped]    # a not_medicine line is not offered to the layers
            unresolved.extend(req.get("split_unresolved") or [])
            for u in req.get("split_unresolved") or []:
                unrecognised.append(u["text"])
            if getattr(self.engine, "accepts_context", False):
                from engine import grading as _grading
                with _grading.use_flags(req.get("grading_flags")):
                    res = self.engine.check(lines, req.get("context"))
            else:
                res = self.engine.check(lines)
            info_by_line = {d.get("line_id"): d for d in (res.get("lines") or [])}
            for r in resolved:
                d = info_by_line.get(r["line_id"])
                if d is not None:
                    r["form_known"], r["local_kind"] = d.get("form_known"), d.get("local_kind")  # the engine's own value
            all_alerts = _collapse_same_molecule(sorted(res.get("alerts") or [], key=alert_sort_key), req.get("split_notes") or [])
            minor = [a for a in all_alerts if a.get("grade") == "minor"]
            alerts = [a for a in all_alerts if a.get("grade") != "minor"]  # minor is information, never an alert
            for a in all_alerts:
                a["alert_id"] = alert_id(a, info_by_line)
            if min_grade is not None:
                cut = GRADE_RANK[min_grade]
                alerts = [a for a in alerts if GRADE_RANK.get(a.get("grade"), 99) <= cut]
            out = self.base()
            out.update({"refuted": self.refuted,
                        "resolved": [r for r in resolved if not r.get("dr_virtual")], "alerts": alerts,
                        "duplications": res.get("duplications") or [],
                        "information": minor if req["include_minor"] else [],
                        "minor_withheld": 0 if req["include_minor"] else len(minor),
                        "minor_withheld_pairs": [] if req["include_minor"] else [withheld_minor(a) for a in minor],
                        "unresolved": unresolved,
                        "no_interaction_data": nodata,
                        "advisories": [],
                        "suppressed": res.get("suppressed") or {},
                        "suppressed_pairs": res.get("suppressed_pairs") or [],
                        "ungraded_pairs": res.get("ungraded_pairs") or [],
                        "pairs_checked": res.get("pairs_checked", 0)})
            if res.get("grading") is not None:
                out["grading"] = res["grading"]
            if not_medicine:
                out["not_medicine"] = not_medicine       # 7.0.2: only when a line is not a medicine (an answer without one is byte-identical to 7.0.1)
            if req["client_ref"] is not None:
                out["client_ref"] = req["client_ref"]
            if req.get("split_notes"):
                out["split_lines"] = req["split_notes"]
            say_listing(out["alerts"] + out["information"] + out["minor_withheld_pairs"] + out["ungraded_pairs"]
                        + out["suppressed_pairs"], resolved)
            nrp = self._no_row_pairs(lines, all_alerts, res.get("suppressed_pairs") or [])
            # additive: patient-parameter dose advice, apart from every interaction list
            advice, used = self.dosing.advise(
                lines, req["context"], {k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                layers=req["v4"])
            out["dose_advice"] = scrub(advice)
            if used is not None:
                out["dose_advice_context"] = scrub(used)
            # additive: geriatric, allergy and population layers, apart from every interaction list; only when asked
            if req["v4"] and self.layers is None:
                out["v4"] = not_loaded()
            elif req["v4"]:
                out["v4"] = scrub(self.layers.check(
                    lines, req["context"], resolver=self.resolver,
                    local_kinds={k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                    unread_lines=[u.get("text") or "line %s" % u.get("line_id") for u in unresolved]))
                if used is not None:
                    out["dose_advice_context"]["notes"] = dose_notes(out["dose_advice_context"]["notes"])
            # additive: product, herbal and homoeopathy layer, apart from every interaction list; only when asked
            if req["v5"] and self.products is None:
                out["v5"] = v5_not_loaded()
            elif req["v5"]:
                v5 = self.products.check(
                    items, [dict(r, status="unresolved") if r.get("dr_nomol") else r for r in resolved], lines, req["context"],
                    local_kinds={k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                    allergy_layers=self.layers, v4=out.get("v4") if req["v4"] else None, base_alerts=alerts)
                for a in v5["table_alerts"]:
                    a["alert_id"] = alert_id(a, info_by_line)
                v5["table_alerts"] = [publish(a) for a in v5["table_alerts"]]
                out["v5"] = scrub(v5)
            # additive: patient- and dose-aware layer, apart from every interaction list; only when asked
            if req["v6"] and self.v6 is None:
                out["v6"] = v6_not_loaded()
            elif req["v6"]:
                out["v6"] = scrub(self.v6.check(items, lines, req["context"], base_alerts=alerts,
                                                 unread_lines=[u.get("line_id") for u in unresolved]))
                if req.get("pre_notes") and isinstance(out["v6"].get("notes"), list):
                    out["v6"]["notes"].extend(req["pre_notes"])
            if self.drc is not None:  # V7 integ hook: honest gaps, dr_lines, within-product pairs
                alerts = drconst.finish(self, out, resolved, items, req, nodata, alerts)
            needed = {}
            for a in advice:
                if a["needs"]:
                    needed[a["needs"]] = needed.get(a["needs"], 0) + 1
        except ValueError as e:
            if str(e).startswith("duplicate line_id"):
                return 400, self.error("duplicate line_id"), info
            return 500, self.error("internal error while checking; no result produced"), info
        except Exception:  # fail loud, no partial answer, no input echoed
            return 500, self.error("internal error while checking; no result produced"), info
        by_grade = {}
        for a in alerts:
            by_grade[a["grade"]] = by_grade.get(a["grade"], 0) + 1
        info.update(n_resolved=len(lines), n_unresolved=len(unresolved), alerts_by_grade=by_grade,
                    unresolved=[redact(u["text"]) for u in unresolved],
                    no_data=sorted({(n["name"] or "")[:LOG_NAME_MAX] for n in nodata}),
                    no_row_pairs=[list(p) for p in nrp[:LOG_PAIRS_MAX]],
                    no_row_pairs_total=len(nrp),
                    unrecognised=[s for s in unrecognised if isinstance(s, str) and s.strip()],
                    minor_withheld=out["minor_withheld"], needs_input=needed)
        try:  # last step: internal identifiers and paths never leave. A failure here sends nothing
            for k in RECORD_LISTS:
                out[k] = [publish(r) for r in out[k]]
        except Exception:
            return 500, self.error("internal error while checking; no result produced"), info
        out["timing_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return 200, out, info
