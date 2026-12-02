# DDI shadow replay: PAIR-LEVEL REPLAY (Form B)

This is a **pair-level replay, not a per-prescription rate**. Item form is unknown in Form B, so form-condition pairs alert fail-safe and are counted separately.

> **Note.** Table: data/tables/CURRENT (ddi-table-v1.0-2a67417c, refuted). data/tables/STAGING (ddi-table-v1.0.1-77ddf281, not refuted) could not be loaded by engine-v1 at 5e1baca: its local_form_exceptions.csv columns (item, drug_local, local_form, partner, ...) differ from the engine's (local_kind, local_match, partner_match). Rerun on STAGING once the two agree.

> **Note.** The risk file has 500 rows and 16,885 pair-instances (earlier briefs said 489 pairs). Per-100 figures are a LOWER BOUND.

| field | value |
|---|---|
| table_id | ddi-table-v1.0-2a67417c |
| refuted | True |
| input file | /home/eta/wt/ddi-merge-build/.bc/coprescription_risk_pairs_12m.csv |
| input sha256 | 71fe9bee29e24f4cfb64fa7389f6222c4dd3891e6adc1d2e6b5d018b092dc501 |
| form | B (pair-level counts) |
| row counts | 500 rows read, 0 rejected, 498 checked (both names resolved), 2 with an unresolved name; n summed 16885 |
| run time | 2026-12-02T20:55:34+05:30 |
| harness commit | f2ed923d43+uncommitted changes |

## 1. Share of pair-instances that alert, by grade

Denominator: **16885 pair-instances** (sum of n over the 500 rows in the file; no sidecar pair_instances). Each file row counts once, at its highest-grade alert.

| grade | pair-instances | share of denominator |
|---|---|---|
| contraindicated | 1286 | 7.62% |
| major | 277 | 1.64% |
| moderate | 1659 | 9.83% |
| minor | 3295 | 19.51% |
| **any alert** | 6517 | 38.60% |
| resolved, no alert | 10335 | 61.21% |
| not checked: a name unresolved | 33 | 0.20% |

Of the alerting instances, **0 (0.00%)** are form_condition pairs alerted fail-safe (item form unknown), in 0 rows. They are included in the grade counts above and counted separately here.

Duplications (both names resolve to the same molecule): **0 rows, 0 pair-instances** (they overlap the rows above; the engine reports a duplication, never a grade).

Engine suppressed (summed over checked rows): form_condition_not_met=0, insufficient=0, local_route=0, same_line=0

## 2. Per 100 prescriptions: LOWER BOUND

Over **65019 prescriptions** (12 months). **LOWER BOUND**: only risk pairs were counted, and a prescription with several pairs is counted once per pair, so these are pair-instances per 100 prescriptions, not prescriptions with an alert.

| grade | pair-instances | per 100 prescriptions (>=) |
|---|---|---|
| contraindicated | 1286 | 1.98 |
| major | 277 | 0.43 |
| moderate | 1659 | 2.55 |
| minor | 3295 | 5.07 |
| **any alert** | 6517 | 10.02 |

## 3. Alerting pairs ranked by n (top 50 of 289; full list in --json)

| # | drug_a | drug_b | n | grade | action_text | grade_basis | form_cond | fail-safe |
|---|---|---|---|---|---|---|---|---|
| 1 | azithromycin | domperidone | 252 | contraindicated | Do not combine domperidone with azithromycin. | source_stated_regulator |  |  |
| 2 | rosuvastatin | thyroxine | 245 | minor |  | fable_v3 |  |  |
| 3 | domperidone | fluconazole | 188 | contraindicated | Do not combine domperidone with fluconazole. | source_stated_regulator |  |  |
| 4 | mefenamic acid | ofloxacin | 188 | moderate | Monitor for CNS stimulation; avoid in seizure-prone patients. | source_stated |  |  |
| 5 | domperidone | ofloxacin | 186 | contraindicated | Avoid domperidone with ofloxacin. | source_stated_regulator |  |  |
| 6 | domperidone | ondansetron | 168 | contraindicated | Do not combine domperidone with ondansetron. | source_stated_regulator |  |  |
| 7 | dextromethorphan | ibuprofen | 160 | minor |  | fable_v3 |  |  |
| 8 | esomeprazole | naproxen | 138 | moderate |  | source_stated |  |  |
| 9 | glimepiride | rosuvastatin | 136 | minor |  | fable_v3 |  |  |
| 10 | rosuvastatin | telmisartan | 134 | minor |  | fable_v3 |  |  |
| 11 | ofloxacin | ondansetron | 101 | moderate | Monitor ECG and electrolytes if QT risk factors. | source_stated |  |  |
| 12 | ciprofloxacin | domperidone | 100 | contraindicated | Do not combine domperidone with ciprofloxacin. | source_stated_regulator |  |  |
| 13 | esomeprazole | ondansetron | 91 | minor |  | fable_v3 |  |  |
| 14 | esomeprazole | ofloxacin | 87 | minor |  | fable_v3 |  |  |
| 15 | fenofibrate | thyroxine | 87 | minor |  | fable_v3 |  |  |
| 16 | domperidone | esomeprazole | 84 | minor |  | fable_v3 |  |  |
| 17 | azithromycin | ibuprofen | 76 | minor |  | fable_v3 |  |  |
| 18 | clonazepam | sertraline | 71 | moderate |  | source_stated |  |  |
| 19 | domperidone | tramadol | 60 | contraindicated | Monitor ECG if other QT risk factors. | source_stated_regulator |  |  |
| 20 | diclofenac | esomeprazole | 60 | minor |  | fable_v3 |  |  |
| 21 | amitriptyline | naproxen | 59 | minor | Monitor for GI bleeding; consider gastroprotection. | v_signed_source |  |  |
| 22 | glimepiride | telmisartan | 56 | minor |  | fable_v3 |  |  |
| 23 | fenofibrate | glimepiride | 55 | moderate | Monitor blood glucose when starting fenofibrate. | source_stated |  |  |
| 24 | amitriptyline | domperidone | 54 | moderate | Monitor ECG if QT risk factors; keep domperidone dose low. | fable_v3 |  |  |
| 25 | amlodipine | rosuvastatin | 54 | minor |  | fable_v3 |  |  |
| 26 | telmisartan | thyroxine | 54 | minor |  | fable_v3 |  |  |
| 27 | dextromethorphan | ondansetron | 51 | major | Watch for agitation, tremor, sweating or hyperreflexia; stop dextromethorphan if they occur. | source_stated |  |  |
| 28 | fluconazole | ketoconazole | 50 | moderate | Avoid combining two systemic azoles; topical ketoconazole with fluconazole needs no action. | source_stated |  |  |
| 29 | dextromethorphan | esomeprazole | 46 | minor |  | fable_v3 |  |  |
| 30 | domperidone | nortriptyline | 45 | contraindicated | Avoid domperidone with nortriptyline; choose an alternative antiemetic or monitor ECG if unavoidable. | source_stated_regulator |  |  |
| 31 | pregabalin | tramadol | 44 | major | Start pregabalin at the lowest dose; monitor for sedation and respiratory depression, especially in elderly patients. | source_stated |  |  |
| 32 | fenofibrate | telmisartan | 43 | minor |  | fable_v3 |  |  |
| 33 | doxycycline | tinidazole | 42 | minor |  | fable_v3 |  |  |
| 34 | esomeprazole | nortriptyline | 41 | minor |  | fable_v3 |  |  |
| 35 | diclofenac | etoricoxib | 40 | contraindicated |  | source_stated_regulator |  |  |
| 36 | ciprofloxacin | esomeprazole | 40 | minor |  | fable_v3 |  |  |
| 37 | ibuprofen | ondansetron | 40 | minor |  | fable_v3 |  |  |
| 38 | cilnidipine | telmisartan | 39 | minor |  | fable_v3 |  |  |
| 39 | aceclofenac | ibuprofen | 38 | contraindicated | Do not combine ibuprofen with aceclofenac; use a single NSAID at the lowest effective dose. | source_stated_regulator |  |  |
| 40 | glimepiride | insulin | 38 | moderate | Monitor blood glucose closely; reduce glimepiride or insulin dose if hypoglycaemia occurs. | source_stated |  |  |
| 41 | clarithromycin | etoricoxib | 38 | minor |  | fable_v3 |  |  |
| 42 | febuxostat | rosuvastatin | 36 | major | Rosuvastatin 20 mg once daily at most while taking febuxostat. | fable_v3 |  |  |
| 43 | glimepiride | thyroxine | 36 | moderate | Monitor blood glucose when levothyroxine is started or its dose changed. | source_stated |  |  |
| 44 | betamethasone | diclofenac | 35 | moderate | Consider a proton pump inhibitor and watch for GI bleeding during systemic betamethasone with diclofenac. | source_stated |  |  |
| 45 | esomeprazole | rosuvastatin | 35 | minor |  | fable_v3 |  |  |
| 46 | atorvastatin | telmisartan | 34 | minor |  | fable_v3 |  |  |
| 47 | pregabalin | rosuvastatin | 34 | minor |  | fable_v3 |  |  |
| 48 | aspirin | telmisartan | 32 | moderate | Monitor blood pressure and creatinine with analgesic-dose aspirin; low-dose aspirin needs no change. | source_stated |  |  |
| 49 | clonazepam | escitalopram | 32 | moderate | Warn about drowsiness and driving, especially when starting clonazepam. | source_stated |  |  |
| 50 | esomeprazole | ibuprofen | 30 | minor |  | fable_v3 |  |  |

## 4. Unresolved names ranked by summed n (1 names, 2 pairs affected)

| name | summed n | rows | reason |
|---|---|---|---|
| etizolam | 33 | 2 | no_match |

## 5. Pairs with an unresolved name (top 50)

| drug_a | drug_b | n | unresolved |
|---|---|---|---|
| etizolam | sertraline | 25 | etizolam |
| clonazepam | etizolam | 8 | etizolam |

## 6. Duplications (both names -> same molecule)

| drug_a | drug_b | n | molecule |
|---|---|---|---|

