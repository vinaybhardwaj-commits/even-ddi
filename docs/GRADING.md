# Grading upgrade (Veda's logic review, approved 14 Dec 2026)

The rules come from Veda's review of the even-ddi grading logic (topical/route handling, stale carried-forward
lines, label-floor precedence, context rules, class fallback). Vinay Bhardwaj approved every rule on 14 Dec 2026 with no
separate clinician sign-off; the rule files record `approved_by: "Vinay Bhardwaj"`, date `2026-12-14`.

## Where the rules live

| File | What it holds |
|---|---|
| `engine/data/grading/grading_policy.json` | The flags, carried-forward and stopped-line settings, topical word lists and local-product exceptions (LX), label floors, regulator-only list, high-alert list, context lists, class-rule name aliases |
| `engine/data/grading/class_rules.json` | Veda's 38 class rules (fallback for pairs with no table row; CR-RENAL-02 is the three-drug rule) |
| `engine/data/grading/upgrade_data.json` | Veda's local exceptions LX-01..28, route reclassification, safe-to-suppress list and the 59 absorption intervals |

Code: `engine/grading.py` (flags, line status, trail, citations, floors), `engine/topical_policy.py`, `engine/context_rules.py`,
`engine/class_fallback.py`; wired in `engine/core.py` (`Engine.check`), `engine/dose_rules.py` (strength from the product
name), `resolver/normalise.py` (v2 line words and route strings) and `api/core.py`.

## Order of the checks

1. Line status: stopped lines and stale carried-forward lines take part in no pair (`grading.excluded_lines`).
   An SOS / PRN line carried forward from an earlier prescription never takes part, at any age; it counts only when it is
   repeated on the new prescription. A non-SOS carried-forward line counts while `start + duration` covers `context.as_of`;
   with no readable duration, for 30 days after `start`. A pair of two carried-forward lines alone raises no alert
   (`suppressed_pairs` reason `carried_forward_only`). Carried-forward lines are known by `origin` or by line ids `C<n>`.
   Without `context.as_of` the age rules cannot apply and the line is kept.
2. Topical: only active ingredients count (excipients dropped); more line words (gel, wash, paint, serum, vaginal capsule,
   eye gel, dusting powder, rectal gel, mouth paint) and route strings mark a local line; systemic-by-design products are
   never local; Veda's LX exceptions keep named local-product pairs (some shown as information only).
3. Table lookup. A pair with no row is `not_assessed` (count, plus named pairs that involve a high-alert drug), unless one
   of Veda's class rules applies (`grade_basis: class_fallback`, with the rule, tier, citations; low-confidence rules above
   major are shown as information).
4. Label floor and regulator-only: an unsigned regulator-only contraindication shows as major (review); Veda's label floors
   keep their grade.
5. Dose rules (D-228) and context rules CTX-01..08 (daily dose summed over lines; strength read from a product name when
   nothing else gives it).
6. Absorption: the separation interval is per pair; IV-only iron pairs give no alert for oral lines; pairs where separation
   does not fix the problem keep their grade.
7. Display caps change only what is shown; `stored_grade` keeps the clinical grade, and merging picks the strictest
   stored grade.
8. Every alert carries `grade_trail` (step, grade_before, grade_after, rule_id, note) and `source_citation`. An insufficient-evidence
   pair is shown as `unknown` with a sentence, not dropped silently.

## Flags (all default ON)

| Flag | What it does |
|---|---|
| `drop_stopped_lines` | A line with status 'stopped' (or a stop date before as_of) takes part in no pair, except inside the drug's offset window. |
| `carried_forward_duration_or_30d` | A carried-forward (C) line counts only while start + prescribed duration covers as_of; with no readable duration, only for 30 days after start. |
| `carried_forward_prn_never` | A carried-forward SOS/PRN line never takes part in a pair, at any age (owner ruling 14 Dec 2026). |
| `carried_forward_pair_needs_new_line` | A pair (or three-drug alert) needs at least one newly written (L) line. |
| `carried_forward_from_line_id_prefix` | With no explicit 'origin' field, line ids C<n> are carried forward and L<n> newly written (the shadow poller's convention). |
| `topical_active_ingredients_only` | The local rule judges active ingredients only: excipients and ingredients with no ATC code are ignored, and the allowlist of low-absorption topical actives counts as locally acting. |
| `topical_line_words_v2` | LINE_WORDS adds gel, wash, paint, serum, topical, vaginal capsule, eye gel; drops and spray take their kind from the route. |
| `topical_route_as_form_source` | A local Pulse route gives the line its local kind even when the form word came from the text (not only a veto). |
| `topical_local_exceptions` | Veda's local-product exceptions (LX-01..LX-28) keep a pair that local suppression would hide. |
| `topical_reclassify_systemic` | Transdermal, rectal, nasal-systemic, sublingual/buccal and oromucosal miconazole products of listed systemic drugs are never local. |
| `topical_cap_needs_form_or_route` | The topical display cap needs a form or route signal, never the product name alone. |
| `absorption_per_pair_intervals` | The 59 absorption pairs use Veda's per-pair interval and display grade instead of minor + '2 h'. |
| `iv_iron_gate` | Absorption pairs with an IV-only iron product raise no alert. |
| `regulator_only_contraindicated_to_major` | A contraindicated grade resting only on a regulator level (ANSM), unsigned and with no label floor, shows major + review. |
| `label_floor` | Pair-specific label clauses set a contraindicated floor (EMA domperidone list, ketorolac, isotretinoin + tetracyclines, ...). |
| `context_rules` | Veda's pair context rules (domperidone + fluconazole, fibrate + rosuvastatin, atorvastatin + strong inhibitor, linezolid + tricyclic, azithromycin + ergot, LABA duplicate, DOAC + aspirin cap). |
| `strength_from_product_name` | Strength is read from a single-ingredient product name ('Ecosprin 75', 'Rivaflo 2.5mg'). |
| `daily_dose_sum_across_lines` | Dose rules sum the daily dose of the same drug over every line of the prescription. |
| `not_assessed_pairs` | A pair with no table row is reported as not_assessed (counted; named when a drug is high-alert). |
| `class_fallback` | Veda's 38 class rules grade a pair with no table row (basis class_fallback, with citations). |
| `three_drug_rules` | CR-RENAL-02 (NSAID + ACE-I/ARB/ARNI + diuretic) is an additive three-drug alert, even when the pair has a row. |
| `triple_antithrombotic_flag` | Anticoagulant + aspirin + P2Y12 inhibitor: the anticoagulant + aspirin alert is tagged triple therapy. |
| `display_caps_display_only` | Caps change the shown tier only; stored_grade keeps the clinical grade and merging uses it. |
| `overlay_tags` | DR overlay grades are tagged single_source/unreviewed; AI and panel grades unreviewed. |
| `grade_trail` | Every alert carries grade_trail (step, grade_before, grade_after, rule_id, note) and source_citation. |
| `insufficient_as_unknown` | An insufficient pair is shown as 'unknown: not enough evidence to grade', never as safe. |
| `fenofibrate_rosuvastatin_no_alert` | Fenofibrate + rosuvastatin raises no alert at any dose, with or without a written dose (Vinay Bhardwaj, 14 Dec 2026: standard practice in India). Overrides D-228 and CTX-02 for this pair only; gemfibrozil + statin rules are unchanged. |
| `india_practice_regrade` | Veda's India-practice regrade: 246 listed pairs go to no alert, minor or moderate when the dose, age, route, eGFR, history or specialty condition of the rule holds and can be checked. Default on. Never raises a grade; signed pairs are never lowered below their signed grade and the locked contraindicated list wins (Vinay Bhardwaj, 14 Dec 2026, Veda's regrade). |
| `fda_crosscheck` | Veda's FDA cross-check (RC-01..RC-16): raises the listed pairs with FDA section 4 support to contraindicated (a stated prophylactic heparin dose keeps major), lowers 4 pairs with no source, adds finerenone rows, keeps label-confirmed regulator-only rows out of VR-B2, lets a label floor alert on a pair with no table row, withdraws CTX-04. Default on (Vinay Bhardwaj, 15 Dec 2026). |

Turn flags off for a process with `DDI_GRADING_FLAGS="name=0,other=0"` (`all=0` turns every flag off, then later names
turn single flags back on), or for one request with `options.grading_flags: {"name": false}`. With every flag off the
answer is the v7.0.2 answer apart from the added `grading` summary.

## Owner decisions that override a rule

- Vinay Bhardwaj, 14 Dec 2026: fenofibrate + rosuvastatin is standard practice in India; no alert at any dose. The pair is
  removed before D-228 and CTX-02 run, whatever the dose, with or without a written dose, and for a fixed-dose combination
  beside the other drug. It shows in `suppressed_pairs` with reason `owner_decision_no_alert`. Gemfibrozil + statin
  rules are unchanged. Flag `fenofibrate_rosuvastatin_no_alert` (default on); rule data: `owner_no_alert_pairs` in
  `grading_policy.json`.

## India-practice regrade (flag `india_practice_regrade`, default on)

**Approval:** Vinay Bhardwaj, 14 Dec 2026, Veda's India-practice regrade, shipped without clinician review at the owner's request.

Veda's regrade covers 385 pairs: 66 go to no alert, 59 to minor, 122 to moderate and 138 are kept. The layer
(`engine/india_practice.py`, rule data `engine/data/grading/india_practice.json`, ids `IP-001` to `IP-246`) runs after the
context rules (step 6, trail step `6_india_practice`) and before the display caps, so `stored_grade` holds the regraded grade.

- **A rule** names a pair, the grade it lowers to and one or more branches. A branch lists conditions; the first branch whose
  conditions are **all true** decides. Where the data says "otherwise keep", a rule whose conditions do not hold keeps the current grade.
- **A condition that cannot be checked keeps the current grade.** A dose that cannot be read (no strength, no frequency, a
  product name with several strengths and no generic names to give them to), an age or eGFR that is absent, a `diagnoses`
  list that is absent, a course length that is absent, or a `specialty` that is absent are all "cannot be checked".
  A branch with one unknown condition is never passed over in favour of a later branch.
- **Never raises.** A rule applies only when its grade is less severe than the alert's grade at that point.
- **No alert** removes the alert. The pair is listed in `suppressed_pairs` with reason `india_practice_no_alert` (counted in
  `suppressed`); its `action_text` starts with the rule id.
- **A regraded alert** carries `india_practice: {rule_id, from, to}`, the trail step `6_india_practice`, the rule's
  `action_text` (or its advice sentence) with `text_basis: "india_practice"`, and `source_citation` with
  `basis: "india_practice"` and Veda's citations as `{key, text}`.
- **Precedence.** The locked contraindicated list is never touched. A pair with a clinician-signed grade is lowered at most to
  its signed grade and never removed: of the 246 pairs, four signed major pairs (ofloxacin + ondansetron, azithromycin +
  fluconazole, budesonide + clarithromycin, ketoconazole + tacrolimus) keep their signed grade; ofloxacin + domperidone is signed
  moderate and follows its rule. Fenofibrate + rosuvastatin stays with the owner's own no-alert record
  (`owner_decision_no_alert`); its rule IP-003 is recorded but not indexed. Class-fallback and three-drug alerts have no table
  row and are not touched.

### Conditions

| Condition | How it is read |
|---|---|
| Dose a day ("25 mg a day or less") | Daily dose of that drug, summed over every line of the prescription (`daily_dose_sum_across_lines`). Statin lines without a schedule are read once daily. "Below 1 g" is strict. |
| Dose per administration, administrations | Strength x units per dose x the largest slot of the grid; number of administrations on a dosing day. |
| Dose a week (methotrexate) | Only for a line with a weekly frequency ("once a week", "twice weekly"); a daily or unreadable frequency is unknown. |
| Single dose | `stat`, "single dose", a duration of one day, "once" with no duration. More than one day or more than one administration is false. |
| Age | `context.age_years`. |
| eGFR | `context.egfr`, else `context.crcl`. |
| Course length | The item's `duration`. Absent is unknown. |
| Topical, skin, eye, ear, nasal, vaginal, inhaled | **Positive evidence** only: the engine's known local kind, a local route or form, or a local word on the line (cream, gel, drops, spray, rotacap, a percent strength). An injection or a tablet is never local. No evidence is "not local", so the alert stays. Liquid or solid potassium citrate is read from form words in the same way. |
| "Oral" | The line is not local and not an injection. A line with no form words is oral. |
| No other QT drug | No other line holds a `qt_known_risk` drug of `grading_policy.json` (known-risk list only). |
| No antiplatelet, potassium supplement, oestrogen, third CNS depressant | Lists in `india_practice.json` (`lists`); the two drugs of the pair are left out. |
| History (COPD, sleep apnoea, seizure, thrombosis, breast cancer) | `context.diagnoses`, by ICD-10 prefix or by word, in plain strings or `{code, text}`. **If `diagnoses` is absent the condition is unknown and the grade is kept.** A `diagnoses` list that is present and holds none of them is "no history". |
| Fertility specialty | `context.specialty` (new, optional text, see below). |

### `context.specialty` (new, optional)

Letrozole with an oestrogen or a progestin is regraded only for a fertility prescription: `context.specialty` containing
gynaecology, gynecology, obstetrics, reproductive, fertility, infertility, IVF, ob-gyn, assisted reproduction or andrology.
Absent, or any other specialty (oncology and so on), keeps the current grade. For the oestrogen rows a breast cancer diagnosis
(C50, "breast cancer") also keeps the grade; an absent `diagnoses` list does not. The field is listed in `docs/API.md`.

### Readings made in building the rules (each is a reading of Veda's text, not a new clinical rule)

- "Short steroid course" is 14 days or less. "Ear, eye or skin drops: no alert" is read as: either drug of the pair is a local form.
- Amlodipine + hydrocortisone: topical gives no alert, otherwise minor.
- Aspirin + enoxaparin: only the prophylactic part (aspirin 150 mg a day or less and enoxaparin 40 mg a day or less) is checked;
  the alternative "ACS treatment dose on a cardiology or obstetric set" cannot be checked from a request and is dropped.
- Letrozole "drugs used in sequence" cannot be checked; the fertility specialty stands in for it.
- Vaginal-discharge kit (fluconazole + azithromycin): both lines must be single doses; the amounts are not checked.
- Rows whose condition is advice only ("take 2 hours apart", "switch to pantoprazole", "give at the same time", "check trough
  levels") apply their grade unconditionally and show the advice as `action_text`.
- Fluorouracil + folic acid ("none, resolver error") is **not** a grading rule: the resolver bug is fixed instead (below). A blanket
  no-alert would hide real fluorouracil + folic acid pairs.
- The 138 kept pairs are recorded in the data file (`kept`) and changed by nothing. Where a "keep" row says "if one is a gel, no
  alert", the existing topical rule decides, not this layer.

### Related fixes in the same change

- Resolver: a brand family whose every product is a cream, ointment, injection or other non-oral form no longer reads a line that
  writes a tablet or capsule. "Fluo 20mg Tablet" no longer resolves to fluorouracil (it is left unresolved); "Fluoxetine 20 mg" and
  "Fluo cream" are unchanged.
- Dose reading: a plus-separated strength ("40mg+30mg") and a slash strength with a unit on each number ("40mg/30mg") go to the
  generic names in their written order and are unread when there are none (before, the first number was given to every drug); a
  `stat` or single-dose frequency counts as one administration.
- `diagnoses` written as ICD-10 codes E10 to E14 now count as diabetes in the class-fallback rules, as plain strings and as `{code, text}`.

## FDA contraindicated-pair cross-check (flag `fda_crosscheck`, default on)

**Approval:** Vinay Bhardwaj, 15 Dec 2026, Veda's FDA cross-check (RC-01 to RC-16) and the engine fixes found with it. No clinician
sign-off; Vinay approved the signed-rule changes (RC-06, RC-07) and the reversals of the India regrade (RC-01, RC-02).

Veda checked the 283 pairs that stay contraindicated, and the Clear FDA section 4 pairs among Pulse drugs, against the FDA
label workbook and the EU / UK labels. Rule data: `engine/data/grading/fda_crosscheck.json` (ids `FX-01` to `FX-16`, each with
its RC number); code: `engine/fda_crosscheck.py`. The layer runs after the India-practice regrade (trail step `6_fda_crosscheck`).

| Rule | RC | Pairs | Now |
|---|---|---|---|
| FX-01 | RC-01 | tranexamic acid + ethinyl estradiol (Lysteda 4.1) | contraindicated (progestin-only pairs keep the India grades) |
| FX-02 | RC-02 | mifepristone + warfarin, rivaroxaban, apixaban (Mifeprex 4) | contraindicated |
| FX-03 | RC-02 | mifepristone + enoxaparin, heparin, dalteparin | contraindicated; a prophylactic dose the line states keeps major (enoxaparin 40 mg a day or less; dalteparin 5000 units a day or less; heparin 5000 units a dose and 15000 a day or less). A dose that cannot be read counts as a treatment dose (a raise is fail-safe). |
| FX-04 | RC-03 | ranolazine + itraconazole, ketoconazole, clarithromycin | contraindicated |
| FX-05 | RC-04 | finerenone + itraconazole, ketoconazole, clarithromycin, ritonavir, cobicistat, nelfinavir, telithromycin, nefazodone | contraindicated; the table has no finerenone rows, so the rule grades the pair with no row (`grade_basis: label_statement`, `text_basis: fda_crosscheck`) |
| FX-06 | RC-05 | eplerenone + itraconazole, ketoconazole, clarithromycin, spironolactone | contraindicated |
| FX-07 | RC-06 | tizanidine + ciprofloxacin, fluvoxamine | contraindicated (above a signed major) |
| FX-08 | RC-07 | erythromycin + fluconazole | contraindicated (above a signed major) |
| FX-09 | RC-08 | sacubitril + lisinopril, ramipril | contraindicated |
| FX-10 | RC-09 | sumatriptan, zolmitriptan + ergotamine, methylergonovine | contraindicated |
| FX-11 | RC-10 | linezolid + buspirone, trazodone, mirtazapine, doxepin | contraindicated |
| FX-12 | RC-11 | linezolid + atomoxetine, cyclobenzaprine, imipramine, codeine, levodopa | contraindicated |
| FX-13 | RC-12 | formoterol + salmeterol | major (lowered below the signed contraindicated grade: no label contraindicates two LABAs) |
| FX-14 | RC-13 | quinidine + dabigatran (and dabigatran etexilate) | moderate (EU Pradaxa 4.5: no dose change) |
| FX-15, FX-16 | RC-14 | dextran 40 + abciximab; potassium citrate + butylscopolamine | major (no source found) |

- **RC-15 (VR-B2).** A regulator-only contraindicated row that an unconditional raise rule above names is not demoted by VR-B2:
  the alert keeps contraindicated with `fda_crosscheck.vr_b2_exempt: true` and a `5_regulator_only` trail step that says why. Veda
  counted 89 regulator-only rows with strict Clear FDA support below contraindicated; the 11 Pulse pairs are covered (itraconazole +
  solifenacin stays major: renal or hepatic condition). The other 78 are not vetted (opioid class rows, FDC rows) and keep VR-B2.
- **RC-16 / engine issue E1.** A label floor now raises a contraindicated alert for a pair with no table row (lopinavir +
  domperidone under LF-DOMP): `grade_basis: label_statement`, `label_clause`, trail `3_lookup` then `5_label_floor`. The label floor
  wins over the class fallback for that pair.
- **CTX-04 withdrawn.** Linezolid + a tricyclic at 25 mg a day or less is no longer shown as major: the tricyclic labels
  contraindicate MAOIs in section 4. Linezolid + amitriptyline stays contraindicated.
- **A raised alert** carries `fda_crosscheck: {rule_id, rc, from, to}`, the rule's `action_text` with `text_basis: "fda_crosscheck"` and
  `source_citation` with `basis: "fda_crosscheck"` and the label citations as `{key, text}`.
- **Precedence.** A lower rule goes below a signed grade only when the rule says `overrides_signed` (formoterol + salmeterol, the
  owner's explicit lowering). The locked list and methotrexate + trimethoprim are untouched. Fenofibrate + rosuvastatin stays with
  the owner's no-alert record (it is removed before this layer runs).
- **Held (no change):** rifampin + tolvaptan, alfuzosin, alprazolam, silodosin, nifedipine, ranolazine (FDA only; major);
  alfuzosin, alprazolam, silodosin, tolvaptan + strong CYP3A4 inhibitors; potassium chloride / citrate + eplerenone or
  spironolactone; sumatriptan + zolmitriptan; ketorolac + anticoagulants stay contraindicated (UK SmPC 4.3; doubtful call).

### Engine fixes found with the cross-check

- **E2 resolver.** The bare name "Doxepin" and a doxepin capsule line now read as doxepin (the tricyclic). The brand "Doxepin
  Tablet" is still doxylamine + vitamin B6 (S-5), and "doxepin tab" / "doxepin 10mg tablet" / "Doxepin 25 mg" stay could-not-check.
  "Lymecycline" now reads as tetracycline (a tetracycline-lysine prodrug; the table has no lymecycline molecule).
- **E3 policy names.** Policy names that are not the table's preferred name resolve through `class_name_aliases` ("mefenamic acid" ->
  mefenamate, "isosorbide mononitrate" -> isosorbide, "lymecycline" -> tetracycline). `grading.unresolved_policy_names(engine)`
  lists any floor or list name that resolves to nothing; the tests require it to be empty.
- **E6 signed field.** The pack holds `signed` as the strings "true" / "false" and, on some rows, booleans. `engine.core._b` and
  `grading.is_true` return True only for True or the string "true"; a stray value is False (before, it was carried verbatim and
  a truthiness test read it as true). The v6 layer and the overlay builder no longer test the field by truthiness.

## New response fields

- `grading` (top level): `flags`, `excluded_lines` (`line_id`, `reason`), `not_assessed` (`count`, `pairs`), `rules`
  (approval, policy version), `line_notes`.
- Per alert: `grade_trail`, `source_citation`, `stored_grade`, and where they apply `class_rule`, `context_rule`,
  `local_exception`, `overlay_tags`, `kind: "three_drug"` with `line_c` / `mol_c` / `name_c`, `india_practice`, `fda_crosscheck`.
- `ungraded_pairs[]`: `display: "unknown"` and `display_text` for insufficient-evidence pairs.
- Items accept `origin` and `duration`.
