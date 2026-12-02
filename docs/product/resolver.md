# resolver (lane P1): how a drug line becomes molecule ids

`resolver.load(table_dir) -> Resolver`; `Resolver.resolve(text, code=None, form=None, route=None) -> dict` per
`PRODUCT-INTERFACES v1`.  Reads only the table folder (`aliases`, `interaction_links`, `non_drug_terms`, `brands`,
`brand_ingredients`, `formulary_items`, `molecules`, `RELEASE.json`).  Stdlib only, no network, no model.
Same input + table gives byte-identical `json.dumps(sort_keys=True)`; ingredients are sorted by `mol_id`.
`load()` is eager except `brand_ingredients.csv` and the fuzzy / brand-prefix / token indexes; call
`Resolver.warm()` once at service start (cost in `resolver-perf.md`).  `python3 -m resolver.report --table DIR`
regenerates `resolver-perf.md` and `resolver-coverage.md`.

## Normalisation (implemented once, `resolver/normalise.py`)
- **LIGHT** (= the schema's `*_light`): Unicode NFKD, drop combining marks, casefold, every run of non-letter /
  non-digit characters becomes one space, trim.  Letters of any script stay (the real table keeps greek beta).
  Table keys are trusted when a sample of them already equals LIGHT; otherwise every key is re-normalised at load.
  `RELEASE.json` of the staging table documents no normaliser, so none is applied beyond this rule.
- **Variants** tried for every exact tier, most specific first: v1 = LIGHT(text); v2 = v1 without strengths
  (`500 mg`, `125mg/5ml`, `1%`), frequency (`bd`, `1-0-1`, `x 5 days`), form words (`tab`, `syrup`, `inj` ...) and release
  modifiers (`sr er xl xr cr`); v3 = v2 without bare numbers (`dolo 650` -> `dolo`).

## Tier order (DDI-API-SPEC section 5), with the choices made
1. Formulary item code (request `code`, case-insensitive), then formulary item text (`item_light`).  Tier name `formulary_code`
   for both.  An item that exists but has no molecules never resolves a line; it only supplies form/route and, if its
   `unresolved_reason` is `non_drug`, the reason.
2. Exact alias.  Several molecules for one alias: `confirmed_fix` rows win (tier `confirmed_fix`), otherwise the alias is
   **ambiguous** (never a guess).
3. `interaction_links` (tier `interaction_link`), per spec after the alias tier.  Note: if a name is both an alias and a link
   source the alias wins; the knowledge track should not put such names in `aliases.csv`.
4. Brand (`brand_light`, several products with one name must agree on ingredients, else ambiguous).  Inside steps 1-4 the
   variants are tried one after another (variant-major), so a specific key beats a stripped one.
5. `non_drug_terms` -> unresolved `non_drug` (checked on all variants before anything fuzzy).
6. **Brand family** (my addition, tier `brand`): a query of >= 4 chars that is a whole-word prefix of brand names
   (`Crocin` of `crocin advance tablet`) resolves to the smallest ingredient set that every member contains (`Crocin` ->
   paracetamol, `Telma` -> telmisartan).  No such set -> not used.  This is what lets bare brand names work.
7. Combination: split on `+ & , / ;` and ` and `, strengths removed first; each part resolved by steps 1-5 (no fuzzy per part).
   Any part failing -> the line is unresolved (never a partial ingredient list).  FDC suffix words `AV H LS MR D DSR CV`
   as the last word: the suffix adds ingredients the table has not told us about, so `Telmisartan H` is
   **unresolved / ambiguous** unless a brand row names it (`Telma H` resolves).  `MR` is treated as an FDC suffix too
   (Zerodol MR is not Zerodol), so `Metformin MR` is unresolved/ambiguous: flagged below.
8. Token-boundary longest match over alias + brand keys (hash probes on word n-grams, same result as a trie, no build
   cost; single words < 4 chars never match).  Leftover words must be numbers or noise words (`forte`, `prolonged`,
   `release`, `ip`, ...); an unknown extra word makes the line unresolved so an ingredient is never dropped silently.
9. Fuzzy: edit distance 1 for >= 6 chars, 2 for >= 10 (shorter never), on the form-stripped key, same number of words,
   over alias, brand and non-drug keys (<= 48 chars).  Exactly one best answer, else unresolved `ambiguous`; a query whose fragments match > 1,500 keys is not fuzzed (latency bound, stays `no_match`).
10. Unresolved reason: `non_drug`, `ambiguous`, `empty` (nothing left after stripping), else `no_match`.

## Form and route (feeds the engine's form_condition)
Form: request > formulary item > brand > text parse.  Text words: tablet (tab/tabs/tablet), capsule (cap/caps),
caplet, dispersible, chewable, syrup (syp/syr), suspension (susp), solution (soln), elixir, drops, injection (inj, vial,
ampoule), infusion, cream, gel, ointment (oint), lotion, spray, inhaler, powder, sachet; `dispersible`/`chewable`/`caplet`
win over `tablet`.  Solid oral = tablet|capsule|caplet|dispersible|chewable; liquid oral = syrup|suspension|solution|
drops(oral)|elixir.  Table forms are passed through the same canonical names (`tab` -> `tablet`, others kept verbatim).
A brand with several products whose forms differ gives no brand form (falls to text).
Route: request > item > brand > explicit word in the text (`oral po iv im sc topical eye ear nasal vaginal rectal`) >
`oral` implied by a text-parsed tablet/capsule/caplet/dispersible/chewable/syrup/elixir/suspension/granules/sachet/oral gel,
and by `drops` with no eye/ear/nose word (fail-safe); `parenteral` for an injection form (see round 4); else `null`.
A bare `solution` implies no route.

## Open issues found on the staging table `ddi-table-v0.9-6d1dfe31` (for the knowledge track)
- `interaction_links.csv` is empty: `estrone sulfate` resolves to its own molecule (6018), not estrone.
- `Vitamins` is a molecule (6490, name_only) with an alias and is not in `non_drug_terms.csv`, so it resolves.
  V's answer ("Vitamins" unresolved) needs a `non_drug_terms` row (and the alias removed).
- Extra `generic_text` / `generic_light` columns in `formulary_items.csv` are ignored by the resolver (not in schema v1; round 4 removed the
  generic-text form inference, a free-text line never inherits a form from a formulary generic).

## Round 2 (v1.1, ADD-069/071) changes
- **Forms**: `gel cream ointment lotion liniment paste paint` -> form `topical`; eye/ear words with a form word -> `ophthalmic` / `otic`
  (table form `eye`/`ear`/`nasal` mapped the same way); route follows (`topical`, `ophthalmic`, `otic`, `nasal`). A table route
  `topical` on a nasal/eye/ear item becomes that site.
- **ingredient_rule** (form_source `ingredient_rule`, after request/item/brand, before text): any ingredient among methyl
  salicylate, menthol, linseed (oil), benzyl nicotinate, capsaicin, camphor, wintergreen oil -> form+route `topical`; a bare
  `<eye-drop active> N %` line (ciprofloxacin, ofloxacin, moxifloxacin, tobramycin, timolol, ... `EYE_DROP_ACTIVES`) -> `ophthalmic`.
- **Route vocabulary**: table `parenteral` -> null (iv|im unknown), `inhalation` -> `inhaled`, `intravenous/intramuscular/
  subcutaneous` -> iv/im/sc; other table routes pass through.
- **Release words** `MR SR ER XR CR XL OD DR ODT LA PR` are stripped (never a combination); with no other form word they give form
  `tablet` (`ODT` -> `dispersible`).  Ingredient-bearing suffixes `H AV LS D DSR CV` still need a brand row or are unresolved/ambiguous.
- **Noise vocabulary** removed before the tiers: strengths (`mg mcg g kg ml l iu u units meq mmol %`, `a/b` pairs, bracketed strengths),
  frequency (`od bd bid tds tid qid qds qd sos prn stat hs daily weekly once twice nocte mane bedtime`, `1-0-1`, `x 5 days`, `for 2 weeks`),
  instructions (`after/before/with food|meals`, `empty stomach`, `at night`, `if required`, `qty N`, `no. N`), form and route words,
  release words, stray `s`; brackets are kept as words (and tried once more without their contents); `30/70` is not a split.
  Residual unknown words still make the line unresolved.
- **Salts** (`SALT_WORDS`): strip leading/trailing salt words, look the parent up first, keep the full name when the remainder is not
  an alias; ingredient gets `"salt_stripped": true` when that changed the answer. An explicit `interaction_links` row wins over it.
- **Ingredient fields** now always `has_pairs` and `mol_status`; `fuzzy_from_no_data_mol` when a name that landed on a molecule with no
  pair rows was replaced by the single near candidate that has pairs (match `fuzzy`). Table without pairs.csv: has_pairs true.
- **Sources**: folder, pointer file (`STAGING`) or `.ddipack` (via `ddipack.source`, file sha checked, content recompute skipped).
- **Load**: `load()` is ~0.2 s; brands, ingredients, pairs and the fuzzy indexes are lazy; call `warm()` before reporting ready.

## Round 4 (REFUTATION r2: G1-G3) - supersedes the rules above where they differ
- **Form/route sources, honestly**: a form or route comes only from (a) request, (b) a formulary item actually matched (by code or by its full
  item text), (c) a matched brand row, (d) words in the line itself (`text`), (e) `ingredient_rule`.  A free-text generic with no form word gets
  form None, route None (`form_source` None); nothing is inferred from `generic_text`.
- **ingredient_rule** now needs no form word in the line AND skin-only ingredients (methyl salicylate, menthol, linseed, benzyl nicotinate,
  capsaicin, camphor, wintergreen oil) to be at least half of the ingredients, so cough/cold combinations (menthol among 4-5 systemic drugs) are not
  made local, while "Benzyl Nicotinate+Heparin" and the diclofenac gels still are.
- **Injection words** (`inj injection infusion iv im sc vial amp ampoule`, "for injection") anywhere in the line beat solution/drops: form
  `injection`, route `parenteral` (or the explicit `iv`/`im`/`sc`).  A bare `solution` -> route None; `drops` with no eye/ear/nose word -> oral.
- **Brand fuzzy is OFF.**  Fuzzy (edit distance 1 for >= 6 chars, 2 for >= 10) matches generic aliases and non-drug terms only.  A brand-like line
  with no exact brand/alias/formulary hit is unresolved `no_match`, with up to 3 near names in `suggestions` (display only, never used for checking).
  A brand row that exists with no `brand_ingredients` -> unresolved `brand_without_ingredients`.  Name_only upgrades (Rivaroxiban) are unchanged.
- `mouthwash gargle lozenge toothpaste shampoo soap` are form words, never drugs ("Chlorhexidine mouthwash" -> chlorhexidine only).
- **Item 6 (tests r3)**: a form with a site word keeps its kind: `nasal spray`, `nasal drops`, `eye drops`, `ear drops`, `mouth wash`, `oral gel`,
  `vaginal cream` (never a bare `spray`/`ophthalmic`); the route still comes from the site word (eye -> ophthalmic, ear -> otic).  Request forms
  go through the same parser.  Two exact-alias fallbacks need no table row: bracketed INNs ("Insulin Soluble(Human Insulin, Regular Insulin)" ->
  insulin human) and the same words in another order ("Isophane Insulin" = "insulin isophane", unique molecule only).  A name_only exact hit with
  no pair rows and bracketed INNs that do have pairs uses the INNs.  `calcium carbonate` -> mol 121 (preferred name, not the carbonate ion).
