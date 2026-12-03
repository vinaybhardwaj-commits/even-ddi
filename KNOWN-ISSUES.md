# Known issues in v1.0.0

**v1.0.0 is for integration and testing. Do not switch it on for live prescribing until this file is empty (v1.0.1).**

This list is complete as of the release. It comes from attack testing of the shipped code with the shipped table. The rule for every item is the same:

- **What to do:** show the *could not check* notice (the line in `unresolved` or `no_interaction_data`) to the prescriber or pharmacist. Where an item says the checker is *silent* or gives a *lower grade*, a pharmacist must check that pair by hand. **Do not rely on silence.**

Section A is safe: the checker says it could not read the line. Sections B and C are not: the table data is wrong or incomplete, so the checker may show nothing, or a lower grade, for a real interaction. They are fixed by a table update (v1.0.1), not by new code.

## A. Lines that answer "could not check" (safe)

**What you see:** the line is listed as not checked and is compared with nothing.

1. **Shortened brand names.** A brand written without its variant or form answers *could not check* when the brand has several products with different ingredients. This is deliberate: guessing would sometimes name the wrong drug. Example: `Ecosprin 75`. Other examples: TENGLYN, Cap Fole, Coldex, Zepodox, Bactoking, Rhinosh, Arispod, Zocin, Raycin, TUSQ X 100ML SYP. A variant written out in full (for example Zerodol MR, Pan D, Rabekind DSR, Amlozaar TAB, Dolo 650, Pan 40) is read correctly, and so is `Tab Aspirin 75mg`.
2. **About 20 exact brands and formulary texts also answer "could not check"**, even when written exactly as listed. Named: REMARCH, CROCIN 60 ML SYP, MUCINAC, CIPLADINE, BEVAC, HUMINSULIN, ZYTEE, the brand keys LPG1 and GMP2, ACTH INJECTION (a policy question), and BONE C CAP (the table lists no ingredients for it).
3. **Ward abbreviations** such as `KCL`, `Inj KCl 20 mEq in 500 ml NS`, `Potchlor`, `RL`, `NS 500 ml`, `D5`, and `RL EUROPORT` and `ASHLYTE P` (two table rows disagree on their ingredients).
4. **Names awaiting a pharmacist's confirmation.** Some brand names are held back until a pharmacist confirms which product they mean (for example Tendonet Forte and Nervirun Plus, and brands no reader could establish). They answer *could not check*.

**What to do:** show the notice. Never treat the line as having no interaction.

## B. Silent: the medicine is read as something else, so a real interaction is not shown

Each line below is read as another drug, or part of the product is missing. The missed interaction shown is one example of each.

| Line as written | Read as | Should be | Example of a missed interaction |
|---|---|---|---|
| Doxepin | doxepin | doxylamine + vitamin B6 (a brand called Doxepin) | doxylamine + dextromethorphan (moderate) |
| Procaine | procaine | procaine benzylpenicillin (penicillin G) | penicillin G + amikacin (major) |
| Candid Mouth (paint) | clotrimazole | clotrimazole + lidocaine + choline | lidocaine + acetazolamide (major) |
| Potentox 125 mg/500 mg and 250 mg/1000 mg | amikacin only | amikacin + cefepime | cefepime + chloramphenicol (moderate) |
| Ringer Lactate, Ringer's lactate 1 L, Inj Ringer lactate 500 ml | one molecule with no potassium | calcium chloride + potassium chloride + sodium chloride + lactate | potassium + spironolactone or amiloride (major) |
| Sodium Chloride (a product of glucose + sodium chloride) | sodium chloride | glucose + sodium chloride | one moderate row |
| S AMLODIPINE (four ward forms) | amlodipine | levamlodipine | levamlodipine rows |
| DAILY IRON TAB | iron | ferrous ascorbate + levomefolate | iron-salt rows |
| HAEMACCEL 500ML INF | contains potassium iodide | potassium chloride (the table lists potassium iodide: wrong data) | potassium chloride + spironolactone (major) |
| MOVICOL 13.81GM POWDER | sodium chloride + macrogol | also potassium chloride and sodium bicarbonate (the table row lacks them; the other Movicol entry is right) | potassium + spironolactone, or + ramipril (major) |
| Double-salt texts (37 lines), for example `magnesium sulfate hydrochloride`, `potassium acetate maleate`, `zinc sulphate maleate`, `calcium gluconate HCl`, `thiopental sodium`, `sodium citrate maleate`, `silver nitrate maleate`, `cyproterone acetate sodium`, `estrone sulfate sodium` | the parent ion or the other salt | the salt that was written | the written salt's own rows (major with dolutegravir, captopril, penicillamine, amikacin) |
| ioprost (a misspelling) | latanoprost | iloprost | iloprost + omacetaxine (major) |

Behind several of these the table holds the same drug twice, under two ids, with the interaction rows on only one: thiopental and thiopental sodium; iron sucrose and iron; Ringer lactate and its salts; levamlodipine and amlodipine.

**What to do:** show the notice where there is one. For these drugs a pharmacist must review the prescription by hand. Do not read silence as "no interaction".

## C. Shown at a lower grade than the table holds

| Line | Read as | Should be | Effect |
|---|---|---|---|
| Cyclopam | dicyclomine + simethicone | acetaminophen + dicyclomine | ethanol + acetaminophen is shown lower than major |
| amloride (a misspelling) | atenolol + amlodipine | amiloride | amiloride + spironolactone (contraindicated) is shown lower |

**What to do:** have a pharmacist check these by hand. Do not rely on the grade shown.

## D. Read as written, but not what was meant

These are not wrong drugs: the checker reads the words it was given. The result can still miss part of the product.

1. **`Ispaghula+Lactulose(Lactitol)`** (three ward forms). The text names lactitol, so it is read as ispaghula + lactitol. The product meant is ispaghula + lactulose.
2. **A bare brand stem never adds a variant that was not written.** `syp dapaglyn (500mg)` is read as dapagliflozin only. `dapaglyn` is not `dapaglyn M` (with metformin): write the variant out.

**What to do:** write the full product name, and have a pharmacist review a line that gives only the stem of a brand with variants.

## E. Table v1.0.5 reports `refuted: false`

Table v1.0.5 reports `refuted: false`. Its independent review passed, but the result is not yet written into the table file; v1.0.1 ships a table that reports true. Under the rule in docs/API.md this is one more reason v1.0.0 is for integration and testing, not live prescribing.

## When this file is empty

Table fixes for sections B to D, and the confirmed names in section A, are planned for v1.0.1. When that release has passed testing, this file is emptied and live prescribing can be considered.
