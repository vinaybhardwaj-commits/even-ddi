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

Turn flags off for a process with `DDI_GRADING_FLAGS="name=0,other=0"` (`all=0` turns every flag off, then later names
turn single flags back on), or for one request with `options.grading_flags: {"name": false}`. With every flag off the
answer is the v7.0.2 answer apart from the added `grading` summary.

## Owner decisions that override a rule

- Vinay Bhardwaj, 14 Dec 2026: fenofibrate + rosuvastatin is standard practice in India; no alert at any dose. The pair is
  removed before D-228 and CTX-02 run, whatever the dose, with or without a written dose, and for a fixed-dose combination
  beside the other drug. It shows in `suppressed_pairs` with reason `owner_decision_no_alert`. Gemfibrozil + statin
  rules are unchanged. Flag `fenofibrate_rosuvastatin_no_alert` (default on); rule data: `owner_no_alert_pairs` in
  `grading_policy.json`.

## New response fields

- `grading` (top level): `flags`, `excluded_lines` (`line_id`, `reason`), `not_assessed` (`count`, `pairs`), `rules`
  (approval, policy version), `line_notes`.
- Per alert: `grade_trail`, `source_citation`, `stored_grade`, and where they apply `class_rule`, `context_rule`,
  `local_exception`, `overlay_tags`, `kind: "three_drug"` with `line_c` / `mol_c` / `name_c`.
- `ungraded_pairs[]`: `display: "unknown"` and `display_text` for insufficient-evidence pairs.
- Items accept `origin` and `duration`.
