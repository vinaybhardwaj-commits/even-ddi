# Engine notes (P2), round 6 (ORDER 076b)

## Local-form rule (replaces the v1.1 local-route rule and the lead default exception list)
A line is LOCAL when its form/route is one of the closed kinds: skin, eye, ear, nose, mouth_throat, vaginal, wound.
A local line raises NO interaction alert with any other line, whatever the grade, except pairs matched by an exception.
Skipped pairs are counted in `suppressed.local_route` and listed in `suppressed_pairs` (reason `local_route`, `local_kind`).
Inhaled, rectal, transdermal and the vaginal ring are systemic (057). Anything ambiguous or unrecognised is UNKNOWN: it alerts and carries `form_note`.

Allowlist mechanics (fail safe by construction): a route is local only if every token is in the closed local-route list (plus `and`) and the words agree on one kind;
a form is local only if every token is generic (gel, cream, ointment, lotion, drops, topical, skin, external, numbers/units), a site anchor (eye, ear, nasal, mouth, throat, vaginal, pessary, wound, dressing, lozenge, mouthwash, ...)
or a conditional word whose condition holds (tablet/insert/capsule only with a vaginal anchor, spray only with nasal/throat, oral only with gel/paint, buccal only with paste, solution/suspension only with a site anchor, powder only with dusting).
Two different sites in one form ('eye ear drops', 'oral/topical gel') -> UNKNOWN. Nothing is dropped as weak. Prefix/stem matches can never produce a local kind (percutaneous, intracutaneous, intraocular).
A local route must agree with the form: a form that carries any non-local token (tablet, syrup, patch, suppository, unknown word) makes the line UNKNOWN; the generic 'topical' route yields to a specific site form (nasal spray + route topical = nose).
Only the table's own preferred_name/aliases of the line's molecules are stripped from a form string (never request names, never a phrase containing a known route/form word).

## Exceptions (pair level)
Optional table file `local_form_exceptions.csv` (local_kind ';'-list, local_match, partner_match, note; match = mol_id list ';' | class:<tag> | atc:<prefix> | '*' for any partner) replaces the default. Without it, the PRINCIPAL DEFAULT (exactly five):
1 eye: timolol, betaxolol, levobunolol, carteolol x verapamil, diltiazem, digoxin, any atc C07*
2 mouth_throat or vaginal: miconazole x warfarin, acenocoumarol
3 eye: brimonidine x MAOI (class_tags maoi, atc N06AF*/N06AG*, linezolid, methylene blue/methylthioninium)
4 eye: phenylephrine x the same MAOI set (all phenylephrine eye lines; strength is not known to the engine)
5 vaginal estrogens (atc G03C*, estradiol, estriol, estrone, conjugated estrogens) x any partner: systemic for all their pairs
An exception pair alerts at the table grade with form_note "local <kind> form, alert kept by exception <n>". The partner line must itself be non-local (local x local stays silent).

## Duplicates
Run across local and systemic lines. systemic+systemic: level "warning". Any local involved: level "info", message "same ingredient in a local and a systemic product" (two local products: "... in more than one local product"). Duplicates never create suppressed_pairs entries.

## Other
suppressed_pairs entries carry `local_kind` (None unless reason local_route). timing_ms is the only non-deterministic field (`check(..., timing=False)` zeroes it).

## Round 7 additions (ENGINE-FIX6)
- Text hygiene: route/form/name strings are NFKC-normalised, then any character outside ASCII [a-z0-9] plus the listed punctuation (space . , ; : % - / ( ) & + _ ') adds the sentinel token `?` which is in no allowlist, so a line carrying it is never local (alert + form_note). Fullwidth 'ｉｎｊｅｃｔｉｏｎ' is read as 'injection'; Cyrillic/CJK/Devanagari words, zero-width characters and odd symbols can no longer vanish.
- Name stripping can never be the step that makes a line local: only table names/aliases whose every token is a drug-name token (a token of some molecule's preferred_name) and that contain no route/form/dosage word are stripped. Non-local dosage words added: xr, sr, er, cr, sol, effervescent, granules, dispersible, depo, coated, system, bolus, dt, md, odt (plus patch, film, implant, depot, gum, jelly, wafer, spray).
- Exception kind comes from route+form agreement: route 'topical' + form 'eye drops' is an eye line (kind eye), so an exception for eye matches whatever the generic route word was.
- MAO inhibitor set for exceptions (3) and (4) in the built-in default: "lead: MAO-B included, conservative": class_tags maoi, atc N06AF*/N06AG*/N04BD*, linezolid, selegiline, rasagiline, safinamide, moclobemide, methylene blue/methylthioninium.
- local_form_exceptions.csv is read in two layouts: A (local_kind, local_match, partner_match, note) and B, as published in ddi-table-v1.0.1 (item, drug_local, local_form, partner, partner_scope, note, ...): drug_local = mol_ids ';', local_form = ';'-phrases classified by the engine's own form rules (local kinds kept, transdermal ignored, anything else is a load error), partner = mol_ids or 'any', exception n = digits of item (b1 -> 1). Unknown header -> load error.

## Round 8 (ENGINE-FIX7): the pair's form_condition beats the local rule
When a pair row has a form_condition and the line of form_condition_drug (or either line when the drug is empty) is a LOCAL-kind line that MEETS the condition, the pair alerts at the table grade with form_note "local form, alert kept by the pair's form_condition" (the partner line must be non-local; the local x local rule and the exception list are unchanged and checked first). "Meets" is decided from the form words (`local_form_meets`): troche, lozenge(s), mouthwash, oral gel/paint (and the same products worded 'mouth gel/paint/wash') are taken by mouth, so they meet oral_only and systemic_only; only troche and lozenge(s) meet solid_oral_only; iv_only is never met by a local line; every other local form (skin, eye, ear, nose, vaginal, wound, gargle, pastille, throat spray) does not meet, so the normal local rule applies. docs/product/engine-local-condition-decisions.md lists every v1.0.1 pair with a form_condition whose drug has a local-kind formulary item, with the decision.

## Round 8b (ENGINE-FIX7b)
- Built-in exception 6 (ORDER 079e): mouth_throat clotrimazole troches / lozenges / pastilles (the rule carries a required form word: troche(s), lozenge(s), pastille(s)) x tacrolimus, ciclosporin/cyclosporine, sirolimus -> alert at the table grade, note "local mouth_throat form, alert kept by exception 6". Oral gel, mouthwash, paint, vaginal, skin forms of clotrimazole stay silent. Like all built-in rules it applies only when the table has no local_form_exceptions.csv; a table file (v1.0.1 ships one with items b1-b5) replaces the default, so the knowledge track must add a b6 row to it.
- Tedizolid is removed from the MAO-inhibitor set of exceptions (3) and (4) whatever its tag/ATC.
- Pastille(s) count like lozenge for "meets": oral for oral_only/systemic_only and solid oral for solid_oral_only.
- Rule tuples are now (n, kinds, local_ids, partner_ids, note, required_form_words|None).

## Round 9 (ENGINE-FIX8)
- Bare 'mouth' is NOT a local anchor: mouth-local only for the listed product phrases (oral gel, mouth gel, mouthwash/mouth wash, gargle, lozenge(s), pastille, troche, throat spray/paint, oral paint, buccal paste, dental gel, oromucosal). 'mouth', 'by mouth', 'mouth solution/suspension/drops/liquid', 'mouth 5 ml' are oral (systemic).
- local_form_exceptions.csv is validated strictly (published layout): item, drug_local, local_form, partner required and non-empty; every mol_id must exist in molecules.csv; class:/atc: selectors must resolve to >= 1 molecule; partner is ids/selectors or 'any' ('*' is refused); every local_form part must be a local kind or 'transdermal' and at least one local kind must be named; header-only/empty file, short row, missing column, non-b<N> item -> load error naming the row. A UTF-8 BOM is stripped. Exception n = the digits of `item` (b1..b6), not the row number. A 'vaginal; transdermal' row with partner any also covers skin-form estrogens.
- Alerts: `action` is null and `action_missing` true when the grade is contraindicated or major and the table action is empty or 'none' (grade and action_text unchanged); action_missing is false otherwise.
- Default sets: MAOI adds procarbazine; estrogens add esterified estrogens, estrone sulfate, mestranol, quinestrol, estropipate. Rule 5 is now LINE-level: an estrogen on a vaginal or skin local line is treated as transdermal = systemic (so vaginal estrogen + the same estrogen orally is a duplicate at level "warning"; alerts on such lines keep the note "local <kind> form, alert kept by exception 5"). In file mode, any row with partner 'any' acts as this line-level override for its kinds.
- Route 'vaginal' with tablet/insert/capsule/pessary form is a vaginal-local product (076b lists vaginal tablets as local); other non-local words still make it UNKNOWN.

## Round 10 (ENGINE-FIX9): local_form parsing in local_form_exceptions.csv
`local_form` is split on ';' AND '/'. A parenthesised word is a kind hint ((mouth), (eye), (ear), (nose|nasal), (vaginal), (skin), (wound)) that must agree with the kind of every part, else load error; an unknown hint is a load error. Part classification is the engine's own form rules (troche(s)/lozenge(s)/pastille(s) -> mouth_throat). Parts that name a specific PRODUCT word (troche, lozenge, pastille) make a rule that matches only local lines carrying one of those words (b6: troche/lozenge only; pastille and oral gel stay silent); bare kind parts ('eye drops', 'oral gel', 'vaginal') match the whole kind. Strength text ('10%') is carried into the alert note: "local eye form, alert kept by exception 4 (10%)". Rules are namedtuples (n, kinds, local, partner, note, forms, strength).

## Round 11 (ENGINE-FIX10)
- local_form_exceptions.csv (both layouts): a row with more fields than the header -> load error naming the row; empty `atc:` / `class:` selector -> error; item must be b1..b99 (b0, b100, bare digits refused); ids are ASCII digits only (fullwidth/Arabic-Indic refused, no NFKC on ids).
- Decided for you (lead, conservative; extends 076b rule 5): molecules that are SYSTEMIC BY DESIGN keep their alerts on any local line. Built-in set, matched by preferred name or alias (exact, case-insensitive): midazolam, fentanyl, sufentanil, buprenorphine, butorphanol, naloxone, nalbuphine, ketorolac, sumatriptan, zolmitriptan, dihydroergotamine, esketamine, ketamine, desmopressin, oxytocin, calcitonin, nicotine, testosterone, glyceryl trinitrate, nitroglycerin, isosorbide dinitrate, scopolamine, hyoscine, insulin (names starting 'insulin'). Estrogens stay under rule 5 (vaginal/skin only; an estrogen on an eye/nose line is still local). Such a line is treated as systemic (alerts, duplicates at "warning") and the alert note reads "local <kind> form, alert kept: systemic by design". The set is built in (Engine.sysdesign); a file column may override it later. Effect: testosterone gel + warfarin now alerts (was silent in round 7).
