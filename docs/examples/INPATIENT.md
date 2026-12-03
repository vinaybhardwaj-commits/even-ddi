# Worked example: an inpatient order entry system

This page shows how a ward system can use the checker. It is written from the checker's own rules. No client code exists yet, so treat it as a design to test, not as a copy of working code.

Read [API.md](../API.md) for every field and [INTEGRATION.md](../INTEGRATION.md) for the general rules. This page covers only what is special about a ward.

## The case

A doctor adds **one new order**. The patient already has **15 to 30 active orders**: tablets, injections, infusions, "as needed" (PRN) doses. The check runs again several times a day as orders change.

The question is: **does the new order interact with anything the patient is on?**

## What to send

Send the new order and all active orders in one request, in `items`. Give every order its own `line_id`. Use your own order-line id (it must be opaque and unique in the request).

```json
{
  "client_ref": "enc-7f3a",
  "items": [
    {"line_id": "ord-901", "text": "Inj Amiodarone", "route": "iv", "dose": "150 mg over 10 min"},
    {"line_id": "ord-412", "text": "Tab Warfarin 5mg", "route": "oral"},
    {"line_id": "ord-415", "text": "Inj Heparin infusion", "route": "iv", "dose": "1000 IU/h"},
    {"line_id": "ord-433", "text": "Tab Paracetamol 500mg", "route": "oral"}
  ]
}
```

Here `ord-901` is the new order. The others are active. The `route` values are shown as the prescriber confirmed them. **Send `form` and `route` only when they are structured values the prescriber confirmed for this line.** If your order form fills in a route by default, leave `route` out.  There is no `options` block: **at order entry you want every alert the screen can show.** (`min_grade` belongs to background rechecks. See below.)

Put your own order-row id in `line_id`. Never a medical record number, a hospital patient number or other patient identifier.

### Put the drug in `text` and the rate in `dose`

The drug name goes in `text`. The dose, the rate and the "over how long" go in `dose`. The service does not use `dose` to change a grade in v1. It only passes it through.

Rate words inside `text` can stop a drug from being recognised. For example, a heparin line written as "Inj Heparin 1000 IU/h" may come back `unresolved`. "Inj Heparin infusion" is found. Keep `text` short: form word and drug name. Check the `unresolved` list on every answer (see below).

### Say what kind of line it is

Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide. Send `code` only if your formulary is the one loaded into the table. See "Send the best description you have" in INTEGRATION.md.

## Show only alerts about the new order

The service compares every line with every other line. With 30 lines (or the 40 measured below) it returns many alerts between the old orders. The ward has already lived with those. The doctor is asking about the new order.

**Filter the alerts by the new order's `line_id`.** Keep an alert when `line_a` or `line_b` equals the `line_id` of a line being ordered now. If the doctor adds several orders at once (an order set, admission orders), pass all their `line_id`s. Drop the rest from the order-entry screen.

```python
def for_new_orders(answer, new_line_ids):
    new = set(new_line_ids)
    alerts = [a for a in answer["alerts"]
              if new & {a["line_a"], a["line_b"]}]
    # Duplications name their lines in `line_ids`, not line_a / line_b.
    dups = [d for d in answer["duplications"]
            if new & set(d["line_ids"])]
    # For a pharmacist: seen but not alerted. Never "no interaction".
    suppressed = [s for s in answer["suppressed_pairs"]
                  if new & {s["line_a"], s["line_b"]}]
    # Never filter these two: show every line in them as "not checked".
    return alerts, dups, answer["unresolved"], answer["no_interaction_data"], suppressed
```

Do not reuse the alert filter on `duplications`: an entry has `line_ids` (a list) and no `line_a` or `line_b`. A duplicate of the new order is an order-entry warning. For example, a new IV amiodarone line while oral amiodarone is active.

Keep the dropped alerts if you want a "whole patient" view for the pharmacist.

*(A request mode that returns only pairs with the new order, `new_items` with `active_items`, is planned for service version `ddi-api-1.0.1`. It is not in `ddi-api-1.0.0`. Check `service_version` in `/v1/version`: table numbers such as v1.0.4 are separate and do not tell you which request fields the service accepts. Until it ships, filter on your side.)*

## Do not show the same alert again and again

The service has no memory. If you recheck the list at 06:00, 10:00 and 14:00, the same alerts come back each time. Remember what the clinician has already acknowledged.

- Store the acknowledgement **per encounter** and **per alert**: (`encounter`, `alert_id`, `line_a`, `line_b`). The encounter comes from your system, the other three from the alert.
- `alert_id` is a stable id of the alert's own content (`a2-` and 16 hex digits; see [API.md](../API.md#alert-fields)). It changes when the grade, the action or the action text for that pair changes, or when what is known about the form of either line changes (`form_known`, `local_kind`), so a changed alert is shown again. `alert_id` alone is not enough: put the two `line_id`s in the key, so that an acknowledgement of one pair of order rows never covers another pair.
- Do **not** key on `id` (`"<mol_a>-<mol_b>"`). It is the same for every pair of lines that holds the same two drugs. Oral amiodarone that was acknowledged against warfarin has the same `id` as a new IV amiodarone order with warfarin. A key on `id` and grade would hide the new order's alert.

**Never suppress an alert that involves the new order's `line_id`.** At order entry, show every alert for the new order, whether or not a similar pair was acknowledged before. Use the acknowledgements only on background rechecks and on the whole-patient view, for alerts between lines that were already there. The same goes for a stopped drug that is ordered again: it is a new line.

Never delete an acknowledgement because the table version changed. If the alert has changed, it has a new `alert_id`.

## Use `min_grade` on routine rechecks only

When the list is rechecked in the background (not at order entry), you may set `"options": {"min_grade": "major"}`. You get `contraindicated` and `major` alerts only. That keeps the answer short and the screen quiet.

```json
{"items": ["...same lines..."], "options": {"min_grade": "major"}}
```

**At order entry and at signing, send no `min_grade`.** A `moderate` pair that involves a new order (for example a new paracetamol order with warfarin already active, action `monitor`) disappears when `min_grade` is `major`. Show moderate alerts as a notice, as API.md says.

`min_grade` does not bring minor pairs back, whatever its value: `minor` pairs are never in `alerts`. They come back in `information`, and only with `"include_minor": true`.

## An unresolved active line means a gap

Read `unresolved` and `no_interaction_data` on every answer. They list lines the service could not match (`unresolved`), or matched but holds no pairs for (`no_interaction_data`: the table has no interaction rows for that drug).

**For both lists the result is the same: the new order was not checked against that line.** The answer cannot say "no interaction" for it. Show each line, for example: "Not checked against: Inj Heparin 1000 IU/h" or "Not checked: amylase (no interaction data)". Let the doctor fix the name or continue.

The new order itself can be in `no_interaction_data`. Then `alerts` is empty for it, `unresolved` is empty, and nothing was checked. Show "No interaction data: <drug>". Do not show a blank screen.

Do not treat an empty `alerts` list as "safe" when `unresolved` or `no_interaction_data` is not empty.

## PRN and stopped lines

Send PRN orders. A PRN drug can still interact.

Send recently stopped orders if the drug is still acting (for example amiodarone or fluoxetine). Leaving them out hides a real risk.

Each line can carry an optional `status` (`active`, `prn`, `stopped`, `planned` or `held`), and `start` and `stop` dates (ISO 8601 dates or date-times). They are echoed back in `resolved[]`, the status under the name `item_status`. In v1 they are **reserved and have no effect**: the line is checked the same way whatever the value. A stopped line is still checked. Send them if you have them, so that your requests need no change when they start to matter. See [API.md](../API.md).

## Alert levels and failure (clinical decisions)

The first deploying hospital's clinical lead decided (3 Dec 2026):

- `contraindicated`: the doctor must stop and type a reason to continue. The reason is stored with the order.
- `major`: a pop-up the doctor must acknowledge.
- `moderate`: a notice on screen that does not interrupt.
- `minor`: hidden unless the client asks for it.
- **Fail closed.** The clinical lead chose: block until it answers. An order set or a signing step with medicines is not submitted without an interaction check. If the call fails, times out or returns a non-200, retry once on a second instance or the local library; if that fails too, block with a clear message ("Interaction check unavailable. This order cannot be signed until the check has run.") and alarm whoever is on call. See [INTEGRATION.md](../INTEGRATION.md#if-the-checker-is-down-or-too-slow) and [HOSTING.md](../HOSTING.md).

## Size and speed

Measured on table `ddi-table-v1.0.4-00ec364c` with a list of 40 items (about 780 pairs):

| What | Median |
|---|---|
| Time, request to answer, on the same machine | about 8 ms (p99 about 10 ms) |
| Time inside the server | about 5 ms (p99 about 6 ms) |
| Pairs checked | about 740 |
| Answer size | about 170 KB (largest seen 217 KB) |

About 260 alerts came back for one 40-item list (a list of 40 items drawn from the drugs that interact most can give 350 to 650), and only about 16 of them involved the one new order. This is why you filter. Make your own measurement on your own lists.

The limit is 200 items per request. Size and time depend on the list: lists of drugs that interact often give far more alerts. A 200-item request takes roughly 150 ms and returns a body of 3 to 6 MB. Allow for that when you set buffer and timeout limits in your EMR.

The default limit is 50 requests a second for each key. Order entry stays far below it. A ward-wide recheck of all patients at one fixed time should pace its calls or ask for a higher limit.

## Duplicates are common on wards

The same drug by two routes, such as paracetamol IV and paracetamol by mouth as needed, comes back in `duplications` with level `warning`. That is fair. Expect it often, and decide how your screen shows it. Filter duplications on `line_ids` (see above).

## Checklist

1. One request: the new order plus all active orders, one `line_id` each (your order-row id, never a patient identifier).
2. Drug in `text`, rate in `dose`. `form` and `route` only when the prescriber confirmed them (never a default); if unsure, leave them out.
3. At order entry: no `min_grade`. Filter `alerts` to the `line_id`s being ordered now (all of them, for an order set), and `duplications` by `line_ids`.
4. Never suppress an alert that involves the new order's `line_id`.
5. Remember acknowledgements per encounter by (`alert_id`, `line_a`, `line_b`), never by `id`. Use them for background rechecks only.
6. `min_grade` `major` on background rechecks only. `minor` only through `include_minor`.
7. Show every `unresolved` line and every `no_interaction_data` line as "not checked". Show `suppressed_pairs` to a pharmacist, never as "no interaction".
8. Send PRN and still-acting stopped lines. `status` is optional and has no effect.
9. If the call fails, the order is **not checked**, and it is not signed (fail closed). Retry once on the second instance or the local library; if that fails too, block with "Interaction check unavailable" and alarm the person on call. Never show "no interactions".
