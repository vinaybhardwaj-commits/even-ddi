# Resolver coverage (P1, R4)

Table: `ddi-table-v1.0.3-f7886242` (CURRENT), refuted=True per its RELEASE.json.  **REAL table**

Inputs are the table's own lines, so this is a self-consistency and coverage check, not a measurement on live prescriptions (the shadow replay does that).

### Formulary item texts, text only (no item code)

2174 lines: 2094 resolved, 80 unresolved.

| tier | lines |
|---|---|
| formulary_code | 2083 |
| brand | 9 |
| fuzzy | 2 |

Unresolved by reason: ambiguous 33, no_match 18, non_drug 29

Agreement with the table's own ingredient list for the same line: 2083 agree, 1 differ.

First differences (text, table mols, resolver mols, tier):

- `ASCORBIC ACID 5 ML` table [6322] resolver [65] (fuzzy)

Top 50 unresolved (every line counts once; sorted by text):

- `ACLARIS` -> no_match (table says: unresolved)
- `ACMIST MOIST` -> non_drug (table says: non_drug)
- `ASTYMIN FORTE CAP` -> no_match (table says: unresolved)
- `BECADEXAMIN SG CAP` -> ambiguous
- `BECADEXAMIN SG CAP` -> ambiguous (table says: combination_component_unresolved)
- `BETd` -> no_match (table says: unresolved)
- `BLYNDS PRO SUNSCREEN` -> no_match (table says: unresolved)
- `BONE C CAP` -> no_match (table says: unresolved)
- `BONMIN K2` -> non_drug (table says: non_drug)
- `BRILANTE MAX SERUM` -> non_drug (table says: non_drug)
- `CARDACE H 5MG TAB` -> ambiguous
- `CARDACE H 5MG TAB` -> ambiguous (table says: combination_component_unresolved)
- `CAVIM 2.5GM` -> no_match (table says: unresolved)
- `CILACAR O MG TAB` -> no_match (table says: unresolved)
- `COGNATE TAB` -> no_match (table says: unresolved)
- `DERMADEW ACNE` -> ambiguous
- `DERMADEW ACNE` -> ambiguous
- `DERMADEW ALOE PLUS` -> non_drug (table says: non_drug)
- `DERMADEW ALOE PLUS` -> non_drug (table says: non_drug)
- `DISPRIN TAB` -> ambiguous
- `DISPRIN TAB` -> ambiguous
- `EASY SIX INJ` -> non_drug (table says: non_drug)
- `ECGLOW G` -> non_drug (table says: non_drug)
- `ECGROW FG SHAMPOO` -> non_drug (table says: non_drug)
- `ENO SACHET` -> non_drug (table says: non_drug)
- `EXCELA RICH` -> non_drug (table says: non_drug)
- `EYEGLOW UNDER EYE GEL` -> non_drug (table says: non_drug)
- `FLORITA CAP` -> no_match (table says: unresolved)
- `FLORITA LL` -> no_match (table says: unresolved)
- `GLOWRIANCE` -> non_drug (table says: non_drug)
- `HEPA MERZ` -> ambiguous
- `HEPA MERZ` -> ambiguous
- `HEPA MERZ` -> ambiguous (table says: combination_component_unresolved)
- `HUMAN MIXTARD` -> ambiguous
- `HUMAN MIXTARD` -> ambiguous
- `HUMAN MIXTARD` -> ambiguous (table says: unresolved)
- `HYDRONIC MOIST` -> non_drug (table says: non_drug)
- `HYDRONIC MOIST` -> non_drug (table says: non_drug)
- `I MOIST` -> ambiguous
- `I MOIST` -> ambiguous (table says: combination_component_unresolved)
- `KOJIC` -> non_drug (table says: non_drug)
- `KZ PLUS` -> ambiguous
- `KZ PLUS` -> ambiguous
- `LACTARE` -> ambiguous (table says: non_drug)
- `LACTO CALAMINE OILY LOTION 30ML` -> non_drug (table says: non_drug)
- `LACTO CALAMINE OILY SKIN LOTION 115ML` -> non_drug (table says: non_drug)
- `LACTO CALAMINE OILY SKIN LOTION 55ML` -> non_drug (table says: non_drug)
- `MENOPACE CAPS` -> no_match (table says: unresolved)
- `MENOPACE ISO TAB` -> no_match (table says: unresolved)
- `MIXTARD` -> ambiguous

### Formulary item texts with item code

2174 lines: 2125 resolved, 49 unresolved.

| tier | lines |
|---|---|
| formulary_code | 2115 |
| brand | 9 |
| fuzzy | 1 |

Unresolved by reason: ambiguous 2, no_match 18, non_drug 29

Agreement with the table's own ingredient list for the same line: 2115 agree, 0 differ.

Top 50 unresolved (every line counts once; sorted by text):

- `ACLARIS` -> no_match (table says: unresolved)
- `ACMIST MOIST` -> non_drug (table says: non_drug)
- `ASTYMIN FORTE CAP` -> no_match (table says: unresolved)
- `BETd` -> no_match (table says: unresolved)
- `BLYNDS PRO SUNSCREEN` -> no_match (table says: unresolved)
- `BONE C CAP` -> no_match (table says: unresolved)
- `BONMIN K2` -> non_drug (table says: non_drug)
- `BRILANTE MAX SERUM` -> non_drug (table says: non_drug)
- `CAVIM 2.5GM` -> no_match (table says: unresolved)
- `CILACAR O MG TAB` -> no_match (table says: unresolved)
- `COGNATE TAB` -> no_match (table says: unresolved)
- `DERMADEW ALOE PLUS` -> non_drug (table says: non_drug)
- `DERMADEW ALOE PLUS` -> non_drug (table says: non_drug)
- `EASY SIX INJ` -> non_drug (table says: non_drug)
- `ECGLOW G` -> non_drug (table says: non_drug)
- `ECGROW FG SHAMPOO` -> non_drug (table says: non_drug)
- `ENO SACHET` -> non_drug (table says: non_drug)
- `EXCELA RICH` -> non_drug (table says: non_drug)
- `EYEGLOW UNDER EYE GEL` -> non_drug (table says: non_drug)
- `FLORITA CAP` -> no_match (table says: unresolved)
- `FLORITA LL` -> no_match (table says: unresolved)
- `GLOWRIANCE` -> non_drug (table says: non_drug)
- `HUMAN MIXTARD` -> ambiguous (table says: unresolved)
- `HYDRONIC MOIST` -> non_drug (table says: non_drug)
- `HYDRONIC MOIST` -> non_drug (table says: non_drug)
- `KOJIC` -> non_drug (table says: non_drug)
- `LACTARE` -> ambiguous (table says: non_drug)
- `LACTO CALAMINE OILY LOTION 30ML` -> non_drug (table says: non_drug)
- `LACTO CALAMINE OILY SKIN LOTION 115ML` -> non_drug (table says: non_drug)
- `LACTO CALAMINE OILY SKIN LOTION 55ML` -> non_drug (table says: non_drug)
- `MENOPACE CAPS` -> no_match (table says: unresolved)
- `MENOPACE ISO TAB` -> no_match (table says: unresolved)
- `NEVLON INTENSE` -> non_drug (table says: non_drug)
- `PRIVISO TAB` -> no_match (table says: unresolved)
- `RUDIMIN 60ML SYP` -> no_match (table says: unresolved)
- `SESGLICOPEEL KH` -> no_match (table says: unresolved)
- `SHAMPOO-MILDY` -> non_drug (table says: non_drug)
- `SISJOINT` -> no_match (table says: unresolved)
- `SKIN BRIGHTENING CREAM-DEPIWHITE` -> non_drug (table says: non_drug)
- `SUNBAN MATTE` -> non_drug (table says: non_drug)
- `SUNBAN PRO` -> non_drug (table says: non_drug)
- `SUNBAN SOFT SPF 50+` -> non_drug (table says: non_drug)
- `SUNBAN ULTRA PRO` -> non_drug (table says: non_drug)
- `TENDOCARE` -> non_drug (table says: non_drug)
- `TENDOCARE FORTE` -> non_drug (table says: non_drug)
- `TENDOCARE TAB` -> non_drug (table says: non_drug)
- `TRICHOSHINE PLUS` -> non_drug (table says: non_drug)
- `VIBACT DS CAP` -> no_match (table says: unresolved)
- `ZINCOVIT` -> no_match (table says: unresolved)

### 5,000 brand names (raw brand_name)

5000 lines: 4891 resolved, 109 unresolved.

| tier | lines |
|---|---|
| brand | 4891 |

Unresolved by reason: ambiguous 10, brand_without_ingredients 99

Agreement with the table's own ingredient list for the same line: 4891 agree, 0 differ.

Top 50 unresolved (every line counts once; sorted by text):

- `ACEBACT 375MG TABLET` -> brand_without_ingredients
- `Alonxit 0.5mg/10mg Tablet` -> brand_without_ingredients
- `Ana 200mg Tablet` -> brand_without_ingredients
- `Anxital M 0.5mg/10mg Tablet` -> brand_without_ingredients
- `Benicard 4mg Tablet` -> brand_without_ingredients
- `Benidin 8 Tablet` -> brand_without_ingredients
- `Benipres 4mg Tablet` -> brand_without_ingredients
- `Cefco 200mg Tablet` -> ambiguous
- `Cefest 200mg Tablet` -> ambiguous
- `Cepo Tablet` -> ambiguous
- `Chirorab Vaccine` -> brand_without_ingredients
- `Chymophage Forte 100000IU Tablet` -> brand_without_ingredients
- `Chymostat Tablet` -> brand_without_ingredients
- `Chymotas Forte Tablet` -> brand_without_ingredients
- `Cilforth 10 Tablet` -> brand_without_ingredients
- `Cipvir 200mg Tablet` -> brand_without_ingredients
- `Clavora Cream` -> ambiguous
- `Conos 25mg Tablet` -> brand_without_ingredients
- `Corvit ME Injection` -> brand_without_ingredients
- `Cosfen Vaginal Capsule` -> brand_without_ingredients
- `DEXTROLYTE P INFUSION` -> brand_without_ingredients
- `DMR Syrup` -> ambiguous
- `Deaxn 0.5mg/10mg Tablet` -> brand_without_ingredients
- `Derest 0.5mg/10mg Tablet` -> brand_without_ingredients
- `Dolestin 250 Tablet` -> brand_without_ingredients
- `Dynalid 100mg Tablet` -> brand_without_ingredients
- `ETILITE 0.5 MG TABLET` -> brand_without_ingredients
- `Eroxy 150mg Tablet` -> brand_without_ingredients
- `Etifree 0.5 Tablet` -> brand_without_ingredients
- `Etisyn 1mg Tablet MD` -> brand_without_ingredients
- `Etomail 0.25mg Tablet` -> brand_without_ingredients
- `Eugraf Gel` -> brand_without_ingredients
- `Eurox 150mg Tablet` -> brand_without_ingredients
- `Ezolent 0.25mg Tablet` -> brand_without_ingredients
- `Ezyser 0.5mg Tablet MD` -> brand_without_ingredients
- `Favicovid 200mg Tablet` -> brand_without_ingredients
- `Flumel 0.5 mg/10 mg Tablet` -> brand_without_ingredients
- `Flutrac 3mg Tablet` -> brand_without_ingredients
- `Fluxtree 0.5mg Tablet` -> brand_without_ingredients
- `Foristal 2.5mg Lontabs` -> brand_without_ingredients
- `Genulid 100mg Tablet` -> brand_without_ingredients
- `Haem UP 20mg Injection` -> brand_without_ingredients
- `Henalog Tablet` -> brand_without_ingredients
- `Humogen-BCG 40mg Injection` -> brand_without_ingredients
- `Ilabest 5mg Tablet` -> brand_without_ingredients
- `Ilabus 10mg Tablet` -> brand_without_ingredients
- `Indither Injection` -> brand_without_ingredients
- `Jeev 3mcg Vaccine` -> brand_without_ingredients
- `Ket- Aminos Tablet` -> brand_without_ingredients
- `Kriptan 20mg Tablet` -> brand_without_ingredients
