# P4 test packs: results

generated: 2026-12-02 15:58 UTC (seeded; only timings vary). Pointers at run time: {'CURRENT': 'ddi-table-v1.0.3-f7886242', 'STAGING': 'ddi-table-v1.0.3-f7886242'}

## Table `ddi-table-v1.0.3-f7886242` (data/tables/ddi-table-v1.0.3-f7886242) (pointer: CURRENT STAGING)

refuted: True; served by: api=real api.serve /v1 (subprocess, throwaway key); engine=real; resolver=real

| pack | n | pass | fail |
|---|---|---|---|
| T1 GOLDEN | 396 | 369 | 27 |
| T2 PROPERTY | 6630 | 6583 | 47 |
| T3 LOAD | 15000 | 15000 | 0 |
| T4 CDMSS | 209 | 204 | 5 |

### T1 GOLDEN (ddi-table-v1.0.3-f7886242)

signed rows (read from signed_set.csv): 396; engine checks (both orders): 752; resolver-fed checks: 752
rows pass: 369, fail: 27
golden rule counts: signed-grade rows 295/317 pass; regulator-raised listed rows 54/59 pass (== exported grade)

round-4 named golden cases (SSRI + sumatriptan moderate; clotrimazole troche/lozenge b6 alert, cream silent): 20/20 pass

Resolver findings (name did not resolve to its own mol_id; not engine failures): 0

Failures (first 30):
- `{'row': 'amiodarone x moxifloxacin', 'order': 'ab', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'amiodarone x moxifloxacin', 'order': 'ba', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'carbamazepine x tacrolimus', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'carbamazepine x tacrolimus', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'chloroquine x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'chloroquine x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'ciprofloxacin x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'ciprofloxacin x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'erythromycin x moxifloxacin', 'order': 'ab', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'erythromycin x moxifloxacin', 'order': 'ba', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'fluconazole x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'fluconazole x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'haloperidol x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'haloperidol x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'hydroxychloroquine x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'hydroxychloroquine x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'ketoconazole x tacrolimus', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'ketoconazole x tacrolimus', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'phenytoin x tacrolimus', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'phenytoin x tacrolimus', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'propofol x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'propofol x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'rifampin x tacrolimus', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'rifampin x tacrolimus', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('tacrolimus', 'topical', 'topical', 'formulary_item')]"}`
- `{'row': 'sotalol x moxifloxacin', 'order': 'ab', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'sotalol x moxifloxacin', 'order': 'ba', 'expected': 'contraindicated', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'azithromycin x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'azithromycin x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'cilostazol x moxifloxacin', 'order': 'ab', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`
- `{'row': 'cilostazol x moxifloxacin', 'order': 'ba', 'expected': 'major', 'got': 'no alert', 'layer': 'resolver-fed', 'why': "resolver supplied a local form for a bare generic name: [('moxifloxacin', 'drops', 'topical', 'formulary_item')]"}`

note: TABLE FINDING: exception b6 names partner 'cyclosporine' but pairs.csv has no row clotrimazole x cyclosporine, so the exception cannot fire

note: golden rule: == signed_grade for 317 rows (295 pass); == exported grade for the 59 rows listed in signed_raised_by_regulator (54 pass)

note: rows lost in the resolver-fed layer because the resolver gave a bare generic name a local form (formulary item stocks only a local product): 27 of 27 failing rows

note: name-level misses are resolver findings, not engine failures: 0

### T2 PROPERTY (ddi-table-v1.0.3-f7886242)

random+targeted cases: 1086 (seed in notes); checks: 6630

| property | pass | fail |
|---|---|---|
| determinism (same request twice, identical json minus timing_ms) | 600 | 0 |
| duplication flagged for same mol on two lines (level info if a local line, else warning) | 585 | 15 |
| every pair skipped for a local line is listed in suppressed_pairs (or alerted by exception) | 250 | 0 |
| form_condition fail-safe: unknown form -> alert with 'form unknown' note | 24 | 0 |
| form_condition met -> alert, no fail-safe note | 64 | 0 |
| form_condition not met -> no alert | 86 | 0 |
| insufficient never alerts; grade == table grade; mol_a < mol_b | 600 | 0 |
| insufficient pair: no alert (and counted in suppressed.insufficient) | 6 | 0 |
| local lines never alert (except the 5 exceptions, noted) | 250 | 0 |
| local lines never alert except the 5 exceptions (noted in form_note) | 593 | 7 |
| local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver) | 75 | 25 |
| local x local never alerts | 250 | 0 |
| oracle (alerts == independent pairs.csv expectation) | 600 | 0 |
| order invariance (shuffled lines, same alert list) | 600 | 0 |
| sorted (grade rank, mol_a, mol_b, line_a, line_b) | 600 | 0 |
| suppressed.local_route counts the skipped pairs | 250 | 0 |
| suppressed_pairs local_route entries carry local_kind | 250 | 0 |
| symmetry (a,b) == (b,a) | 300 | 0 |
| unresolved lines listed in unresolved[], never dropped, never alerting | 600 | 0 |

Resolver findings (not property failures): 683
- name not resolved to its own mol: 'Rivaroxiban' (resolved)
- name not resolved to its own mol: 'Vasoressin' (resolved)
- name not resolved to its own mol: 'Voricanazole' (resolved)
- name not resolved to its own mol: 'aluminum phosphate' (resolved)
- name not resolved to its own mol: 'aluminum sulfate' (resolved)
- name not resolved to its own mol: 'calcium ascorbate' (resolved)
- name not resolved to its own mol: 'citric acid acetate' (resolved)
- name not resolved to its own mol: 'diatrizoate sodium' (resolved)
- name not resolved to its own mol: 'gemifloxacin mesylate' (resolved)
- name not resolved to its own mol: 'pentetate calcium' (resolved)
- name not resolved to its own mol: 'silver citrate' (resolved)
- name not resolved to its own mol: 'sodium polystyrene sulfonate' (resolved)
- name not resolved to its own mol: 'zinc citrate' (resolved)
- request form not kept: "dragon's blood extract" eye drops -> ophthalmic
- request form not kept: '(-)-ambroxide' nasal spray -> spray
- request form not kept: '.alpha.-ionene' nasal spray -> spray
- request form not kept: '1,2-distearoyllecithin' nasal spray -> spray
- request form not kept: '1,4-sorbitan' cream -> topical
- request form not kept: '1,4-sorbitan' eye drops -> ophthalmic
- request form not kept: '1,4-sorbitan' nasal spray -> spray
- request form not kept: '1,5-pentanediol' cream -> topical
- request form not kept: '2,3 di-o-methyl-d-glucose' eye drops -> ophthalmic
- request form not kept: '2-(MPEG 2000)-N,N-ditetradecylacetamide' cream -> topical
- request form not kept: '2-(perfluorohexyl)ethanol' nasal spray -> spray
- request form not kept: '2-amino-2-methyl-1-propanol' eye drops -> ophthalmic

Failures (first 30):
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 54, 'expected': [(4629, ('L2', 'L4'), 'info'), (5818, ('L0', 'L5'), 'info')], 'got': [(4629, ('L2', 'L4'), 'warning'), (5818, ('L0', 'L5'), 'info')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 55, 'expected': [(4493, ('L0', 'L1'), 'info')], 'got': [(4493, ('L0', 'L1'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 63, 'expected': [(1572, ('L0', 'L4'), 'info')], 'got': [(1572, ('L0', 'L4'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 66, 'expected': [(3081, ('L0', 'L4'), 'info')], 'got': [(3081, ('L0', 'L4'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 82, 'expected': [(5234, ('L0', 'L5'), 'info')], 'got': [(5234, ('L0', 'L5'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 89, 'expected': [(6415, ('L0', 'L3'), 'info')], 'got': [(6415, ('L0', 'L3'), 'warning')]}}`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 93, 'items': [{'line_id': 'L0', 'text': 'troglitazone', 'form': 'patch', 'route': 'transdermal'}, {'line_id': 'L1', 'text': 'kaolin clay', 'form': 'syrup', 'route': 'oral'}, {'line_id': 'L2', 'text': 'hamster skin extract', 'form': 'suppository', 'route': 'rectal'}, {'line_id': 'L3', 'text': 'sh`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 103, 'expected': [(4417, ('L0', 'L2'), 'info')], 'got': [(4417, ('L0', 'L2'), 'warning')]}}`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 127, 'items': [{'line_id': 'L0', 'text': 'shampoo', 'form': 'suppository', 'route': 'rectal'}, {'line_id': 'L1', 'text': 'ipecac', 'form': 'syrup', 'route': 'oral'}, {'line_id': 'L2', 'text': 'xyzzy plugh', 'form': 'inhaler', 'route': 'inhaled'}, {'line_id': 'L3', 'text': 'urokinase', 'form': 'n`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 135, 'expected': [(5960, ('L0', 'L2'), 'info')], 'got': [(5960, ('L0', 'L2'), 'warning')]}}`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 156, 'items': [{'line_id': 'L0', 'text': 'cajuput oil', 'form': 'syrup', 'route': 'oral'}, {'line_id': 'L1', 'text': 'amphotericin B', 'form': 'suppository', 'route': 'rectal'}, {'line_id': 'L2', 'text': 'cucumber fruit oil', 'form': 'tablet', 'route': 'oral'}, {'line_id': 'L3', 'text': 'skin br`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 170, 'expected': [(4256, ('L0', 'L3'), 'info')], 'got': [(4256, ('L0', 'L3'), 'warning')]}}`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 203, 'items': [{'line_id': 'L0', 'text': 'benzenesulfonic acid', 'form': 'pessary', 'route': 'vaginal'}, {'line_id': 'L1', 'text': 'loose oat smut allergenic extract', 'form': 'inhaler', 'route': 'inhaled'}, {'line_id': 'L2', 'text': 'Hippophae rhamnoides seed oil', 'form': 'pessary', 'route': '`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 213, 'expected': [(5858, ('L0', 'L4'), 'info')], 'got': [(5858, ('L0', 'L4'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 220, 'expected': [(4725, ('L0', 'L1'), 'info')], 'got': [(4725, ('L0', 'L1'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 245, 'expected': [(4264, ('L0', 'L3'), 'info')], 'got': [(4264, ('L0', 'L3'), 'warning')]}}`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 343, 'items': [{'line_id': 'L0', 'text': 'procarbazine', 'form': 'syrup', 'route': 'oral'}, {'line_id': 'L1', 'text': 'neostigmine'}, {'line_id': 'L2', 'text': 'coco-glycerides', 'form': 'capsule', 'route': 'oral'}, {'line_id': 'L3', 'text': 'radium', 'form': 'nasal spray', 'route': 'nasal'}, {'`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 355, 'items': [{'line_id': 'L0', 'text': 'Upt Kit', 'form': 'patch', 'route': 'transdermal'}, {'line_id': 'L1', 'text': 'Citrus reticulata fruit oil', 'form': 'tablet', 'route': 'oral'}, {'line_id': 'L2', 'text': 'voriconazole', 'form': 'tablet', 'route': 'oral'}, {'line_id': 'L3', 'text': 'cons`
- `{'property': 'local lines never alert except the 5 exceptions (noted in form_note)', 'detail': {'case': 373, 'items': [{'line_id': 'L0', 'text': 'ropeginterferon alfa-2b', 'form': 'suppository', 'route': 'rectal'}, {'line_id': 'L1', 'text': 'trofinetide', 'form': 'inhaler', 'route': 'inhaled'}, {'line_id': 'L2', 'text': 'phenytoin', 'form': 'syrup', 'route': 'oral'}, {'line_id': 'L3', 'text': 'pot`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 398, 'expected': [(4953, ('L0', 'L5'), 'info')], 'got': [(4953, ('L0', 'L5'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 523, 'expected': [(1297, ('L0', 'L2'), 'info')], 'got': [(1297, ('L0', 'L2'), 'warning')]}}`
- `{'property': 'duplication flagged for same mol on two lines (level info if a local line, else warning)', 'detail': {'case': 559, 'expected': [(6074, ('L0', 'L5'), 'info')], 'got': [(6074, ('L0', 'L5'), 'warning')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 168], 'alerts': ['47-168'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 183], 'alerts': ['47-183'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 290], 'alerts': ['47-290'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 327], 'alerts': ['47-327'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 374], 'alerts': ['47-374'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 393], 'alerts': ['47-393'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 654], 'alerts': ['47-654'], 'resolved_form_route': [('spray', 'nasal')]}}`
- `{'property': 'local profile (skin/eye/nose/vaginal) never alerts end to end (request form+route kept local by resolver)', 'detail': {'profile': 'NOSE', 'form_route': ('nasal spray', 'nasal'), 'pair': [47, 713], 'alerts': ['47-713'], 'resolved_form_route': [('spray', 'nasal')]}}`

note: seed 20261202

### T3 LOAD (ddi-table-v1.0.3-f7886242)

url: ephemeral 127.0.0.1 (real api.serve, throwaway key, --rate unlimited for the run); 5000 requests x 10 items per mode

| mode | ok | errors | wall s | rps | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|
| c=1 | 5000 | 0 | 10.9 | 458.7 | 1.85 | 3.92 | 7.06 | 32.69 |
| c=8 paced 200 rps | 5000 | 0 | 25.02 | 199.8 | 15.73 | 24.89 | 34.49 | 97.23 |
| c=8 saturated | 5000 | 0 | 10.59 | 472.2 | 15.97 | 26.36 | 34.0 | 58.64 |

### T4 CDMSS (ddi-table-v1.0.3-f7886242)

input: /home/eta/ddi-bus/shadow/cdmss_alerts_0.81.21_top.tsv (87 rows); resolution checks 94, of which failing 3

Per-row table-derived expectation (ours = worst alert grade the real API returned; class vs cdmss_grade, weighted by n):

| cdmss | n | item_a | item_b | ours | class | why silent | basis | action_text |
|---|---|---|---|---|---|---|---|---|
| moderate | 61 | Aceclofenac+Paracetamol | Diclofenac+Linseed+Menthol+Methyl Salicyla | contraindicated | ours higher |  | source_stated_regulator | Avoid giving diclofenac and aceclofenac together; use a sing |
| major | 53 | Domperidone+Pantoprazole | Fluconazole+Azithromycin+Secnidazole | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with fluconazole. |
| moderate | 47 | Cyclobenzaprine+Diclofenac diethylamine+Me | Etoricoxib+Thiocolchicoside | silent | ours silent | local_route |  |  |
| moderate | 26 | Diclofenac+Linseed Oil+Menthol+Methyl Sali | Etoricoxib+Thiocolchicoside | silent | ours silent | local_route |  |  |
| major | 26 | Ofloxacin+Ornidazole | Ondansetron | moderate | ours lower |  | source_stated | Monitor ECG and electrolytes if QT risk factors. |
| major | 25 | Domperidone+Pantoprazole | Ondansetron | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| moderate | 24 | Etoricoxib+Thiocolchicoside | Trypsin+Bromelain+Rutoside+Diclofenac | contraindicated | ours higher |  | source_stated_regulator |  |
| moderate | 20 | Gliclazide+Metformin | Insulin Glargine | moderate | same |  | source_stated |  |
| major | 19 | Domperidone+Esomeprazole | Ondansetron | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| major | 15 | Domperidone+Esomeprazole | Ofloxacin+Ornidazole | contraindicated | ours higher |  | source_stated_regulator | Avoid domperidone with ofloxacin. |
| major | 15 | Domperidone+Pantoprazole | Ofloxacin+Ornidazole | contraindicated | ours higher |  | source_stated_regulator | Avoid domperidone with ofloxacin. |
| moderate | 13 | Aceclofenac+Paracetamol+Serratiopeptidase | Aceclofenac+Tizanidine | silent | DUPLICATE | duplicate |  |  |
| moderate | 11 | Ibuprofen+Paracetamol | Ibuprofen+Paracetamol+Chlorzoxazone | silent | DUPLICATE | duplicate |  |  |
| major | 9 | Azithromycin | Domperidone+Pantoprazole | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with azithromycin. |
| moderate | 8 | Gliclazide+Metformin | Insulin Glargine 100 Iu/Ml | moderate | same |  | source_stated |  |
| moderate | 7 | Gliclazide | Insulin Glargine | silent | ours silent | absent |  |  |
| major | 6 | Domperidone 30 Mg+Pantoprazole 40 Mg | Ondansetron 2 Mg | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| major | 6 | Linezolid 600 Mg | Paracetamol+Tramadol (325Mg+37.5Mg) | contraindicated | ours higher |  | source_stated_label_contra | Do not use tramadol during linezolid or within 14 days of it |
| major | 6 | Domperidone 30 Mg+Esomeprazole 40 Mg | Ondansetron 2 Mg | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| major | 5 | Domperidone+Pantoprazole | Norfloxacin+Tinidazole | contraindicated | ours higher |  | source_stated_regulator | Monitor ECG and electrolytes; keep domperidone at 30 mg dail |
| moderate | 5 | Gliclazide | Insulin Soluble(Human Insulin, Regular Ins | silent | ours silent | unresolved |  |  |
| moderate | 5 | Paracetamol+Tramadol (325Mg+37.5Mg) | Pregabalin 75 Mg+Mecobalamin (Methylcobala | major | ours higher |  | source_stated | Start pregabalin at the lowest dose; monitor for sedation an |
| moderate | 5 | Paracetamol+Tramadol (325Mg+37.5Mg) | Pregabalin | major | ours higher |  | source_stated | Start pregabalin at the lowest dose; monitor for sedation an |
| moderate | 5 | Aceclofenac+Paracetamol | Aceclofenac+Tizanidine | silent | DUPLICATE | duplicate |  |  |
| moderate | 5 | Mecobalamin (Methylcobalamin) 750 Mcg+Preg | Zolpidem Tartrate 10 Mg | moderate | same |  | source_stated | Monitor for excess sedation and falls; use the lowest zolpid |
| major | 5 | Azithromycin 500 Mg | Ondansetron 4 Mg | major | same |  | rule_signed | Monitor ECG and electrolytes in at-risk patients; keep singl |
| moderate | 5 | Linseed+Diclofenac+Methyl Salicylate+Menth | Telmisartan 40 Mg | silent | ours silent | local_route |  |  |
| moderate | 5 | Ibuprofen+Paracetamol | Mefenamic Acid+Paracetamol | major | ours higher |  | source_stated_regulator | Do not combine ibuprofen with mefenamic acid; use a single N |
| major | 5 | Ciprofloxacin+Tinidazole | Domperidone+Esomeprazole | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ciprofloxacin. |
| moderate | 5 | Glimepiride+Metformin | Insulin Glargine | moderate | same |  | source_stated |  |
| major | 5 | Domperidone+Pantoprazole | Naproxen+Domperidone | moderate | ours lower |  | source_stated |  |
| moderate | 4 | Gliclazide+Metformin | Human Soluble Insulin 40 Iu/Ml | silent | ours silent | absent |  |  |
| moderate | 4 | Aceclofenac+Paracetamol+Serratiopeptidase | Diclofenac+Linseed Oil+Menthol+Methyl Sali | silent | ours silent | local_route |  |  |
| moderate | 4 | Buprenorphine 5 Mcg | Zolpidem Tartrate 5 Mg | major | ours higher |  | source_stated |  |
| moderate | 4 | Aceclofenac 100 Mg+Paracetamol 325 Mg | Aceclofenac+Paracetamol | silent | DUPLICATE | duplicate |  |  |
| major | 4 | Domperidone+Pantoprazole | Levofloxacin | contraindicated | ours higher |  | source_stated_regulator | Do not give domperidone with levofloxacin; choose a non-QT-p |
| major | 4 | Domperidone | Ondansetron | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| moderate | 4 | Paracetamol+Tramadol (325Mg+37.5Mg) | Zolpidem Tartrate 5 Mg | major | ours higher |  | source_stated | Limit dose and duration (zolpidem 5 mg); monitor for sedatio |
| major | 4 | Domperidone 30 Mg+Esomeprazole 40 Mg | Ofloxacin+Ornidazole (200Mg+500Mg) | contraindicated | ours higher |  | source_stated_regulator | Avoid domperidone with ofloxacin. |
| moderate | 4 | Etoricoxib+Paracetamol (60Mg+325Mg) | Telmisartan 40 Mg | moderate | same |  | source_stated |  |
| major | 4 | Azithromycin | Ondansetron | major | same |  | rule_signed | Monitor ECG and electrolytes in at-risk patients; keep singl |
| major | 3 | Domperidone+Pantoprazole | Fluconazole | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with fluconazole. |
| moderate | 3 | Diclofenac Sodium 75 Mg | Naproxen 500 Mg | major | ours higher |  | source_stated_regulator |  |
| moderate | 3 | Diclofenac+Linseed Oil+Menthol+Methyl Sali | Etoricoxib | silent | ours silent | local_route |  |  |
| moderate | 3 | Aceclofenac 100 Mg+Paracetamol 325 Mg+Serr | Diclofenac Sodium 75 Mg | contraindicated | ours higher |  | source_stated_regulator | Avoid giving diclofenac and aceclofenac together; use a sing |
| major | 3 | Domperidone + Esomeprazole | Ondansetron | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| moderate | 3 | Dicyclomine+Mefenamic Acid | Etoricoxib+Thiocolchicoside | contraindicated | ours higher |  | source_stated_regulator |  |
| moderate | 3 | Dicyclomine+Mefenamic Acid | Ibuprofen+Paracetamol | major | ours higher |  | source_stated_regulator | Do not combine ibuprofen with mefenamic acid; use a single N |
| moderate | 3 | Etoricoxib+Thiocolchicoside | Ibuprofen+Paracetamol | contraindicated | ours higher |  | source_stated_regulator |  |
| moderate | 3 | Etoricoxib+Thiocolchicoside | Naproxen+Domperidone | contraindicated | ours higher |  | source_stated_regulator |  |
| moderate | 3 | Gliclazide+Metformin | Human Biphasic Insulin 30/70 40Iu/Ml | silent | ours silent | absent |  |  |
| moderate | 3 | Glimepiride 3 Mg | Insulin Glargine 100 Iu/Ml | moderate | same |  | source_stated |  |
| moderate | 3 | Glimepiride+ Metformin+ Voglibose (2Mg+500 | Insulin Glargine | moderate | same |  | source_stated |  |
| moderate | 3 | Hydrochlorothiazide+Losartan (12.5Mg+50Mg) | Linseed+Diclofenac+Methyl Salicylate+Menth | silent | ours silent | local_route |  |  |
| moderate | 3 | Mecobalamin (Methylcobalamin) 750 Mcg+Preg | Paracetamol+Tramadol (325Mg+37.5Mg) | major | ours higher |  | source_stated | Start pregabalin at the lowest dose; monitor for sedation an |
| major | 3 | Domperidone + Esomeprazole | Levofloxacin | contraindicated | ours higher |  | source_stated_regulator | Do not give domperidone with levofloxacin; choose a non-QT-p |
| major | 2 | Ciprofloxacin | Domperidone+Pantoprazole | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ciprofloxacin. |
| major | 2 | Naproxen+Domperidone | Ondansetron | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ondansetron. |
| major | 2 | Domperidone+Esomeprazole | Prochlorperazine | silent | ours silent | absent |  |  |
| major | 2 | Fluconazole | Fluconazole+Azithromycin+Secnidazole | major | same |  | rule_signed | Monitor ECG (QTc) and electrolytes in patients with QT risk  |
| major | 2 | Domperidone+Esomeprazole | Naproxen+Domperidone | moderate | ours lower |  | source_stated |  |
| major | 2 | Aspirin 150 Mg | Enoxaparin 40 Mg | major | same |  | source_stated |  |
| moderate | 2 | Aspirin 75 Mg | Ticagrelor 90 Mg | major | ours higher |  | source_stated_regulator | Aspirin 75 to 100 mg daily at most with ticagrelor. |
| major | 2 | Esomeprazole 40 Mg+Levosulpiride 75 Mg | Ondansetron 2 Mg | major | same |  | rule_signed |  |
| major | 2 | Amitriptyline | Paracetamol+Tramadol (325Mg+37.5Mg) | major | same |  | source_stated |  |
| major | 2 | Azithromycin | Rosuvastatin | minor | ours lower |  | fable_v3 |  |
| major | 2 | Aceclofenac+Paracetamol+Serratiopeptidase | Benzyl Nicotinate+Heparin | silent | ours silent | local_route |  |  |
| major | 2 | Duloxetine | Pregabalin+Nortriptyline | major | same |  | source_stated |  |
| major | 2 | Spironolactone+Torasemide | Telmisartan | major | same |  | source_stated | Check potassium and creatinine within 1 week and regularly;  |
| major | 2 | Duloxetine | Paracetamol+Tramadol (325Mg+37.5Mg) | major | same |  | source_stated | Prefer another analgesic; otherwise monitor for serotonin sy |
| major | 2 | Azithromycin | Fluconazole | major | same |  | rule_signed | Monitor ECG (QTc) and electrolytes in patients with QT risk  |
| major | 2 | Levofloxacin | Ondansetron | major | same |  | rule_signed | Monitor ECG and electrolytes if QT risk factors. |
| major | 2 | Metoprolol Succinate+Ramipril | Spironolactone+Torasemide | major | same |  | source_stated |  |
| moderate | 2 | Aspirin | Aspirin+Clopidogrel | major | ours higher |  | source_stated_regulator |  |
| moderate | 2 | Aspirin 150 Mg+Clopidogrel 75 Mg | Ramipril 5 Mg | moderate | same |  | source_stated | With aspirin 500 mg or more per dose, monitor renal function |
| major | 1 | Escitalopram | Fluconazole | major | same |  | rule_signed |  |
| major | 1 | Escitalopram Oxalate | Sertraline | major | same |  | source_stated |  |
| major | 1 | Duloxetine | Tapentadol | major | same |  | source_stated |  |
| major | 1 | Metoclopramide | Ondansetron | silent | ours silent | absent |  |  |
| major | 1 | Itraconazole | Rosuvastatin 10 Mg | minor | ours lower |  | source_stated |  |
| major | 1 | Clarithromycin | Levofloxacin | major | same |  | rule_signed | Monitor ECG (QTc) and electrolytes; avoid if baseline QTc is |
| major | 1 | Domperidone+Naproxen | Methotrexate | major | same |  | source_stated |  |
| major | 1 | Aceclofenac 100 Mg+Paracetamol 325 Mg | Rivaroxaban 10 Mg | major | same |  | source_stated_regulator |  |
| major | 1 | Ondansetron 2 Mg | Tramadol 50 Mg | major | same |  | source_stated | Monitor pain control; tramadol requirement may rise with ond |
| major | 1 | Sacubitril | Torsemide 10 Mg+Spironolactone 25 Mg | silent | ours silent | absent |  |  |
| major | 1 | Caffeine+Ergotamine+Paracetamol+Prochlorpe | Domperidone+Esomeprazole | silent | ours silent | absent |  |  |
| major | 1 | Ciprofloxacin 0.3 % | Domperidone+Naproxen-10Mg+250Mg | contraindicated | ours higher |  | source_stated_regulator | Do not combine domperidone with ciprofloxacin. |

Resolver findings (item strings not fully resolved):
- `Insulin Soluble(Human Insulin, Regular Insulin) 300000% %+Isophane Insulin(Nph) 70 %` unresolved no_match missing ['Insulin Soluble(Human Insulin, Regular Insulin) 300000% %', 'Isophane Insulin(Nph) 70 %']
- `Human Soluble Insulin 40 Iu/Ml` resolved None missing ['Human Soluble Insulin']
- `Human Biphasic Insulin 30/70 40Iu/Ml` resolved None missing ['Human Biphasic Insulin 30/70']

Failures (first 5):
- `{'check': 'line with a local form (skin/eye/ear/nose/vaginal...) never alerts except the 5 exceptions', 'detail': {'row': ['Aceclofenac+Paracetamol', 'Diclofenac+Linseed+Menthol+Methyl Salicylate'], 'alerts': ['246-5891'], 'local': ['B']}}`
- `{'check': 'alerts == table-derived expectation', 'detail': {'row': ['Aceclofenac+Paracetamol', 'Diclofenac+Linseed+Menthol+Methyl Salicylate'], 'expected': [], 'got': [((246, 5891), 'contraindicated')]}}`
- `{'check': 'resolution of every ingredient of the item string', 'detail': {'item': 'Insulin Soluble(Human Insulin, Regular Insulin) 300000% %+Isophane Insulin(Nph) 70 %', 'status': 'unresolved', 'missing': ['Insulin Soluble(Human Insulin, Regular Insulin) 300000% %', 'Isophane Insulin(Nph) 70 %']}}`
- `{'check': 'resolution of every ingredient of the item string', 'detail': {'item': 'Human Soluble Insulin 40 Iu/Ml', 'status': 'resolved', 'missing': ['Human Soluble Insulin']}}`
- `{'check': 'resolution of every ingredient of the item string', 'detail': {'item': 'Human Biphasic Insulin 30/70 40Iu/Ml', 'status': 'resolved', 'missing': ['Human Biphasic Insulin 30/70']}}`

note: Trypsin+Bromelain+Rutoside+Diclofenac resolves to form=tablet route=oral

note: rows 87; item strings resolved fully 91/94

note: weighted by n: DUPLICATE=33, ours higher=323, ours lower=36, ours silent=114, same=86; silent because: absent=19, duplicate=33, local_route=90, unresolved=5

