# Known issues in v1.0.1

**v1.0.1 is for integration and testing. Do not switch it on for live prescribing until this file is empty.**

This list is for v1.0.1 with table v1.1.4b, and its examples were checked on that table. The released v1.0.0 used table v1.0.5, which has more faults than this list: with that table, read the v1.0.0 list as well. The list is not proof that nothing else is wrong. The rule for every item is the same:

- **What to do:** show the *could not check* or *not fully checked* notice (the line in `unresolved` or `no_interaction_data`) to the prescriber or pharmacist. Where an item says the checker is *silent* or gives the *wrong grade*, a pharmacist must check that pair by hand. **Do not rely on silence.**

Section A is shown to the user: the checker says what it could not read. Sections B, D and F are not: the table or the reading is wrong or incomplete, and nothing may say so. Section G is flagged: the checker covers a wrong table row by checking both readings. Most are fixed table by table, not by new code.

## A. Lines that are not checked, or checked only in part (shown)

**What you see:** the line, or part of it, is listed as not checked. What is listed there is compared with nothing.

1. **Some brand or formulary item names stand for several products.** When every product shares a medicine, that medicine is checked and the line is marked partly checked (`partly_checked`). The other medicines are listed as not checked (`not_in_every_product`): pairs with them are not looked for. Examples: `Pantocid`, `Ondem 4`, `Azithral 500`, `Zyrtec`. `Ondem` is one of these: it is read as ondansetron, because some products sold as Ondem also hold paracetamol. The paracetamol (shown as `acetaminophen`) is listed as not checked, so pairs with it are not looked for. A shared reading treats an isomer as a different medicine (for example cetirizine and levocetirizine), so a brand that mixes them is read partly.
2. **Other shortened names** answer *could not check* when the products they could mean differ. This is deliberate: guessing would sometimes name the wrong drug. Examples: Cap Fole, Syp Coldex, Zepodox, Bactoking, Rhinosh, Arispod, Zocin, Raycin, Okacet, Doxepin, Cyclopam, and the misspellings ioprost and amloride. `Tab Nise 100mg` answers the same (`Nise 100` is read). `Myo MR`, `Myo MR 150` and `Myo MR OD 450`, typed without the hyphen, also answer *could not check*: they are a tolperisone brand that this table also names under an alias for inositol (`Myo-MR 150mg Tablet`, written in full, is read). A variant written out in full (for example Zerodol MR, Pan D, Rabekind DSR, Amlozaar TAB, Dolo 650, Pan 40) is read, and so is `Tab Aspirin 75mg`.
3. **Some brands stay unchecked even though their products share a medicine,** because the table holds one substance under two names (for example Appcyp Syrup, Burnheal Cream, Clavora Cream).
4. **Some exact names also answer "could not check"**, even when written exactly as listed: the brand keys LPG1 and GMP2, and ACTH INJECTION (a policy question).
5. **Ward abbreviations** such as `Inj KCl 20 mEq in 500 ml NS`, `Potchlor`, `RL` and `D5`.
6. **Names awaiting a pharmacist's confirmation.** Some brand names are held back until a pharmacist confirms which product they mean (for example Tendonet Forte and Nervirun Plus, and brands no reader could establish). They answer *could not check*.

**What to do:** show the notice. Never treat the line, or the part not checked, as having no interaction.

## B. Silent: a medicine or a pair is missing, so a real interaction is not shown

| Line as written | What happens | What is missing | Example of a missed interaction |
|---|---|---|---|
| Sodium chloride (any strength, including `NS 500 ml`) | read as sodium chloride; no alert and no notice with the medicines on the right | the table holds no row for these pairs | with fluoxetine, sertraline, escitalopram, duloxetine, venlafaxine or vasopressin |
| Sodium Chloride (a product of glucose + sodium chloride) | read as sodium chloride | glucose | glucose + fluoxetine (moderate) |
| ASHLYTE P (written alone) | read as glucose only | the electrolytes, among them potassium chloride (the formulary item's full text lists them) | potassium + spironolactone |
| Candid Mouth Paint | read as clotrimazole | lidocaine + choline | lidocaine + acetazolamide (moderate) |
| Crocin, Crocin 500 tab | read as paracetamol only | caffeine, which some Crocin products also hold (for example Crocin Pain Relief Tablet) | pairs with caffeine are not looked for |
| A few whole-text salt names, such as `sodium chloride maleate`, `sodium chloride sulfate` and `sodium chloride hydrochloride maleate` | read as sodium chloride, from correction rows in the table itself | whatever the other salt word stood for | pairs of that medicine are not looked for |

**Nimesulide with an anticoagulant.** Nimesulide with warfarin or with rivaroxaban gives no alert and no notice with this table: both medicines are known, but the table holds no row for these pairs. A later table adds these rows. Other NSAIDs with warfarin do alert (ibuprofen and diclofenac with warfarin both show `major`). A pharmacist must check nimesulide with any anticoagulant by hand.

**Fewer ingredients than the product holds.** A few brand products in this table list fewer ingredients than the product holds (for example a metformin + glimepiride tablet read as metformin only). Pairs with the missing ingredient are not found. Fixed table by table.

**Wrong or missing medicine on a brand row.** A few brand rows carry the wrong medicine, or only a label instead of the medicines in the product (for example `Electrolytes` for AROLYTE P INFUSION, which shows as not checked). Fixed table by table.

A brand name that is also an ordinary word ('Match') still reads as its veterinary ingredient when written alone, with a release-variant word such as XR, or inside a combination line; that ingredient has no interaction rows, so no warning is lost, but the line counts as checked.

**What to do:** show the notice where there is one. For these products a pharmacist must review the prescription by hand. Do not read silence as "no interaction".

## C. Shown at a lower grade than the table holds

The two lines listed here for v1.0.0 (Cyclopam and the misspelling amloride) now answer *could not check* (section A).

## D. Read as written, but not what was meant

These are not wrong drugs: the checker reads the words it was given. The result can still miss part of what was meant.

1. **A bare brand stem never adds a variant that was not written.** `syp dapaglyn (500mg)` is read as dapagliflozin only. `dapaglyn` is not `dapaglyn M` (with metformin): write the variant out.
2. **The word `oral` inside a line is not read as the route.** `Betamethasone cream oral` or `Warfarin oral` gives no route from that word. Send the route in its own field, `route`.
3. **A line's words can contradict its form.** If a line's own words contradict its form (for example an injection word on a tablet brand), the checker follows the words. This can take out a by-mouth-only pair: it raises no alert and is listed in `suppressed_pairs`. Send the form and route in their own fields, `form` and `route`.

**What to do:** write the full product name, send the form and route in their own fields, and have a pharmacist review a line that gives only the stem of a brand with variants.

## E. The table's `refuted` flag

Table v1.1.4b reports `refuted: false`. The field is written when the table is built; its review was done separately, after the build, and passed. Check the flag of the table you run (`/v1/version`). Under the rule in docs/API.md a table that reports `false` is for integration and testing, not live prescribing.

## F. Shown at a higher grade than signed

**Domperidone pairs shown as a hard stop.** In this table, domperidone with each of these 21 medicines shows as `contraindicated`, although our clinical lead signed these pairs as a pop-up (`major`): amiodarone, azithromycin, chloroquine, cilostazol, ciprofloxacin, clarithromycin, erythromycin, escitalopram, fluconazole, haloperidol, hydroxychloroquine, ivabradine, levofloxacin, levosulpiride, moxifloxacin, ondansetron, oxaliplatin, propofol, sevoflurane, sotalol, terlipressin. A pair such as `Tab Domstal 10mg` with `Tab Ondem 4mg` (domperidone with ondansetron) shows a `contraindicated` alert, a hard stop, where the agreed grade is lower, a pop-up warning. A later table lowers it.

**What to do:** treat the stop as the cautious reading. Ask a pharmacist before overriding your system's rule for a hard stop.

## G. Wrong table rows that the checker covers (flagged)

**What you see:** both medicines are checked and the line carries `sources_disagree`.

| Line | What the table row holds | What the checker does |
|---|---|---|
| The hospital formulary items for NovoRapid (FlexPen and PenFill) | regular insulin only | also checks insulin aspart and flags the line |
| The hospital formulary items for Human Mixtard 30/70 and Insugen 30/70 injection | regular insulin only | also checks isophane insulin and flags the line |
| Doxepin Tablet | a brand row of that name holds doxylamine + vitamin B6 | also checks doxepin and flags the line; the line is read as three ingredients (doxepin, doxylamine, vitamin B6) and carries `sources_disagree` |

**What to do:** show the flag. A pharmacist confirms which medicine was meant.

## When this file is empty

Table fixes for sections B and F, and the confirmed names in section A, are planned for later tables. When a release with such a table has passed testing, this file is emptied and live prescribing can be considered.

## Added in 6.0.1 fix3
- A DR product name is read only for an exact name (or an exact stem on which every DR product agrees). A brand written with a spelling slip is not matched to DR (fuzzy matching against DR names belongs to V7). Full DR brand coverage belongs to V7.
- A line of marketing text with `|`, `with`, `,` (a product listing) is split into parts; the parts that name no medicine are listed as unresolved.
- Aspirin and clopidogrel written as bare generic names in one line ("aspirin, clopidogrel") are still read as the fixed-dose product; with a strength or a brand on each part they are two products.
- A line that reads as several molecules of a skin, eye, ear or nose product is not split (no systemic pair is checked on it).
