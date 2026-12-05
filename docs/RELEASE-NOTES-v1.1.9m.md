# Branch `v1.1.9m`: provenance fields, a three-state answer, and route and dose conditions

This branch is for integration and review. It is not a tagged release. Read
[KNOWN-ISSUES.md](../KNOWN-ISSUES.md) before switching anything on, and read the
"Still open" section at the end of this file.

Reported version strings stay `1.0.1`. The branch is named after the table it
was built and checked against, because the two have to ship together: code from
v1.0.0 ignores the alias kinds and the condition fields this table carries.

## The table this branch goes with

    table      ddi-table-v1.1.9m-db77dcab
    content    a8aa4906d93ba23931af8a05294e01f5b4201442dd9e86e711d0bd2a3d026307
    pairs      195,076
    signed     413 pairs carry a named clinician ruling

The table is distributed as a `.ddipack` file with its `.sha256` sidecar, as
before. It is not in this repository. `scripts/run.sh` refuses to start on a
sidecar mismatch.

The worked examples in `docs/` still show table `v1.1.4b`. The field shapes and
the request and answer formats are current; the specific grades in those
examples are not. Treat them as format examples.

## What is new since v1.0.0

**Every interaction now carries its provenance.** Twelve fields say where a
grade came from and how far it can be trusted: `severity_basis`,
`evidence_strength`, `text_basis`, `source`, `source_edition`,
`source_maintained`, `evidence_verified`, `route_dependence`,
`source_product_id`, `conflicting_assessment`, `qt_category_a` and
`qt_category_b`. A `table_fields` pass-through carries any new table column
through to the client without an API change.

**`conflicting_assessment`** carries a second opinion where an outside regulator
grades a pair differently from us. Both grades ride. Ours is primary and is never
collapsed into the other.

**A three-state answer.** A pair is graded, flagged but ungraded, or has no data.
An ungraded row never suppresses the no-data notice and never looks like a graded
alert. A pair with no row in the table shows nothing, and that is not the same as
safe. `docs/API.md` says so explicitly.

**Route and dose conditions.** A table row can say that an interaction applies
only by a given route, or at or above a given dose. Where the prescription line
says enough to decide, the engine decides. Where it does not, the grade still
fires, with `condition_evaluated: false` and a `condition_text` stating the
threshold, so the prescriber sees both the warning and the proviso. A condition
that is **not** met leaves the pair in `ungraded_pairs` with state
`flagged_ungraded`. It is never silently dropped.

**QT categories.** 78,793 rows carry a QT risk category for one or both drugs,
17,236 for both, from a maintained external list. The category is attribution
only: it does not by itself set a grade.

**`alert_id` now distinguishes a checked condition from an unchecked one.** Two
requests for the same pair get different ids when one evaluated the condition and
the other could not. Without this, a prescriber who dismissed a "we could not
check the route" advisory would have had the real, checked alert suppressed by
their own earlier dismissal. Ids for alerts that carry no condition are unchanged
from v1.0.0.

## Test state on this branch

    modules 55   run 731   passed 633   skipped 98   failed 0   errors 0

The 98 skips are tests that need a table or fixture not present in a clean
checkout: 33 need a named table, 20 need the released pack, 15 need any table, 11
cover older tables or items, and **19 are the silent-miss tests**, whose input
list is formulary item codes held outside this repository.

Those 19 are the omission tests. Omission is the failure mode this product cares
about most, so their absence is the largest gap in this branch's evidence. Do not
read "0 failed" as "omission checked".

## Still open

1. **An asserted no-interaction cannot be expressed.** Two pairs were ruled "we
   checked and found nothing". The engine has no state for that: a grade of
   `none` removes the pair from every list, which is indistinguishable from "we
   have no data". Those two pairs therefore sit in the no-data list. This needs an
   API and engine change, not a table change.
2. **Some clotrimazole products over-warn.** The route gate on clotrimazole is
   correct in principle, but the formulary labels some vaginal tablets as oral, so
   a few products still raise a minor finding where topical exposure is
   negligible. Over-warning, not silence.
3. **The omission tests have not run on this table.** See above.
4. **One inconsistency left in place deliberately.** The generic `iron` entry
   holds a higher grade than the named ferrous salts for the same gut chelation.
   Lowering it belongs to a round that can measure the effect.
