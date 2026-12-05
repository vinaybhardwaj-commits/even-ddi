# Worked example: an inpatient order entry system

**Who this is for:** engineers who connect a hospital ward's order entry system to the checker.
**What you will have:** a design for checking new orders against a patient's active orders, tried on your own computer.

This page is written from the checker's own rules. No ward client exists yet, so treat it as a design to test, not as a copy of working code.

Read [API.md](../API.md) for every field and [INTEGRATION.md](../INTEGRATION.md) for the general rules. This page covers only what is special about a ward.

## Words used on this page

| Word | Meaning |
|---|---|
| Order | One drug order on the ward. It is one line (one entry in `items`) in a request. |
| Order entry | The moment a doctor adds a new order. |
| Background recheck | A check of the whole list that no doctor asked for, for example a timed one. |
| Encounter | One stay or visit of one patient, as your system counts it. |
| PRN | "As needed". |
| Acknowledgement | Your record that a clinician has seen an alert. |
| Opaque id | An id that says nothing about the patient. |

## Before you start

Do steps 1 to 4 of [Set up a test service](../INTEGRATION.md#set-up-a-test-service). You then have a service on port 18210 and your key in `DDI_KEY`. Run every command below in the checker folder, in that second terminal.

The commands were run on Linux with table `ddi-table-v1.1.4b-2933a696` and service `ddi-api-1.0.1`. macOS: not yet tested. Windows: not yet tested.

## The case

A doctor adds **one new order**. The patient already has **15 to 30 active orders**: tablets, injections, infusions, "as needed" (PRN) doses. The check runs again several times a day as orders change.

The question is: **does the new order interact with anything the patient is on?**

## What to send

Send the new order and all active orders in one request, in `items`. Give every order its own `line_id`. Use your own order-line id (it must be opaque and unique in the request).

```bash
cat > ward.json <<'EOF'
{
  "client_ref": "enc-7f3a",
  "items": [
    {"line_id": "ord-901", "text": "Inj Amiodarone", "route": "iv", "dose": "150 mg over 10 min"},
    {"line_id": "ord-412", "text": "Tab Warfarin 5mg", "route": "oral"},
    {"line_id": "ord-415", "text": "Inj Heparin infusion", "route": "iv", "dose": "1000 IU/h"},
    {"line_id": "ord-433", "text": "Tab Paracetamol 500mg", "route": "oral"}
  ]
}
EOF
curl -s -o ward-answer.json -w 'HTTP %{http_code}\n' -m 2 \
  -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d @ward.json http://127.0.0.1:18210/v1/check
```

You should see:

```
HTTP 200
```

Here `ord-901` is the new order. The others are active. The `route` values are shown as the prescriber confirmed them. **Send `form` and `route` only when they are structured values the prescriber confirmed for this line.** If your order form fills in a route by default, leave `route` out.  There is no `options` block: **at order entry you want every alert the screen can show.** (`min_grade` belongs to background rechecks. See below.)

Put your own order-row id in `line_id`. Never a medical record number, a hospital patient number or other patient identifier.

### Put the drug in `text` and the rate in `dose`

The drug name goes in `text`. The dose, the rate and the "over how long" go in `dose`. The service does not use `dose` to change a grade in v1. It only passes it through.

Rate words inside `text` can stop a drug from being recognised. For example, a heparin line written as "Inj Heparin 1000 IU/h" comes back `unresolved` on this table. "Inj Heparin infusion" is found. Keep `text` short: form word and drug name. Check the `unresolved` list on every answer (see below).

### Say what kind of line it is

Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide. Send `code` only if your formulary is the one loaded into the table. See "Send the best description you have" in INTEGRATION.md.

## Show only alerts about the new order

The service compares every line with every other line. With 30 lines (or the 40 measured below) it returns many alerts between the old orders. The ward has already lived with those. The doctor is asking about the new order.

**Filter the alerts by the new order's `line_id`.** Keep an alert when `line_a` or `line_b` equals the `line_id` of a line being ordered now. If the doctor adds several orders at once (an order set, admission orders), pass all their `line_id`s. Drop the rest from the order-entry screen.

Save the filter, with a few lines that print what it keeps:

```bash
cat > new_orders.py <<'EOF'
import json, sys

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

answer = json.load(open(sys.argv[1]))
alerts, dups, unresolved, no_data, suppressed = for_new_orders(answer, sys.argv[2:])
print("alerts in the answer: %d, about the new order(s): %d" % (len(answer["alerts"]), len(alerts)))
for a in alerts:
    print(" ", a["grade"], a["name_a"], "(%s)" % a["line_a"], "+", a["name_b"], "(%s)" % a["line_b"], "action:", a["action"])
    print("    id", a["id"], " alert_id", a["alert_id"])
for d in dups:
    print("duplicate", d["level"], d["name"], d["line_ids"])
for u in unresolved:
    print("NOT CHECKED:", u["line_id"], u["text"], "(%s)" % u["reason"])
for n in no_data:
    print("NOT CHECKED:", n["line_id"], n["name"], "(no interaction data)")
print("suppressed pairs for the pharmacist:", len(suppressed))
EOF
python3 new_orders.py ward-answer.json ord-901
```

You should see:

```
alerts in the answer: 3, about the new order(s): 1
  major amiodarone (ord-901) + warfarin (ord-412) action: change_dose
    id 47-810  alert_id a2-a2838abf891d21de
suppressed pairs for the pharmacist: 0
```

The two other alerts are between orders the patient was already on.

Do not reuse the alert filter on `duplications`: an entry has `line_ids` (a list) and no `line_a` or `line_b`. A duplicate of the new order is an order-entry warning. For example, a new IV amiodarone line while oral amiodarone is active.

Keep the dropped alerts if you want a "whole patient" view for the pharmacist.

*(A request mode that returns only pairs with the new order, `new_items` with `active_items`, is not in `ddi-api-1.0.0`. It is planned for a later version of the service. Check `service_version` in `/v1/version`. Table numbers such as v1.1.4b are separate: they do not tell you which request fields the service accepts. Until then, filter on your side.)*

## Do not show the same alert again and again

The service has no memory. If you recheck the list at 06:00, 10:00 and 14:00, the same alerts come back each time. Remember what the clinician has already acknowledged.

- Store the acknowledgement **per encounter** and **per alert**: (`encounter`, `alert_id`, `line_a`, `line_b`). The encounter comes from your system, the other three from the alert.
- `alert_id` is a stable id of the alert's own content (`a2-` and 16 hex digits; see [API.md](../API.md#alert-fields)). It changes when the grade, the action or the action text for that pair changes, or when what is known about the form of either line changes (`form_known`, `local_kind`), so a changed alert is shown again. `alert_id` alone is not enough: put the two `line_id`s in the key, so that an acknowledgement of one pair of order rows never covers another pair.
- Do **not** key on `id` (`"<mol_a>-<mol_b>"`). It is the same for every pair of lines that holds the same two drugs. Oral amiodarone that was acknowledged against warfarin has the same `id` as a new IV amiodarone order with warfarin. A key on `id` and grade would hide the new order's alert.

**Never suppress an alert that involves the new order's `line_id`.** At order entry, show every alert for the new order, whether or not a similar pair was acknowledged before. Use the acknowledgements only on background rechecks and on the whole-patient view, for alerts between lines that were already there. The same goes for a stopped drug that is ordered again: it is a new line.

Never delete an acknowledgement because the table version changed. If the alert has changed, it has a new `alert_id`.

### See it for yourself

This list adds a second amiodarone order, two paracetamol orders, a heparin line with the rate in `text`, and papain. `o1` (IV amiodarone) is the new order.

```bash
cat > ward2.json <<'EOF'
{"client_ref": "enc-7f3a",
 "items": [
   {"line_id": "o1", "text": "Inj Amiodarone", "route": "iv"},
   {"line_id": "o2", "text": "Tab Amiodarone", "route": "oral"},
   {"line_id": "o3", "text": "Tab Warfarin 5mg", "route": "oral"},
   {"line_id": "o4", "text": "Inj Paracetamol 1g", "route": "iv"},
   {"line_id": "o5", "text": "Tab Paracetamol 500mg", "route": "oral", "status": "prn"},
   {"line_id": "o6", "text": "Inj Heparin 1000 IU/h"},
   {"line_id": "o7", "text": "papain"}
 ]}
EOF
curl -s -o ward2-answer.json -w 'HTTP %{http_code}\n' -m 2 \
  -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d @ward2.json http://127.0.0.1:18210/v1/check
python3 new_orders.py ward2-answer.json o1
python3 new_orders.py ward2-answer.json o2
```

You should see:

```
HTTP 200
alerts in the answer: 4, about the new order(s): 1
  major amiodarone (o1) + warfarin (o3) action: change_dose
    id 47-810  alert_id a2-a2838abf891d21de
duplicate warning amiodarone ['o1', 'o2']
NOT CHECKED: o6 Inj Heparin 1000 IU/h (no_match)
NOT CHECKED: o7 papain (no interaction data)
suppressed pairs for the pharmacist: 0
alerts in the answer: 4, about the new order(s): 1
  major amiodarone (o2) + warfarin (o3) action: change_dose
    id 47-810  alert_id a2-a2838abf891d21de
duplicate warning amiodarone ['o1', 'o2']
NOT CHECKED: o6 Inj Heparin 1000 IU/h (no_match)
NOT CHECKED: o7 papain (no interaction data)
suppressed pairs for the pharmacist: 0
```

Read the `id` and `alert_id` lines. The IV order and the oral order give the **same** `id` and the **same** `alert_id` against warfarin. Only the `line_id`s tell them apart.

## Use `min_grade` on routine rechecks only

When the list is rechecked in the background (not at order entry), you may set `"options": {"min_grade": "major"}`. You get `contraindicated` and `major` alerts only. That keeps the answer short and the screen quiet.

Run the first list again as a background recheck:

```bash
python3 -c 'import json; r = json.load(open("ward.json")); r["options"] = {"min_grade": "major"}; json.dump(r, open("ward-recheck.json", "w"))'
curl -s -m 2 -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d @ward-recheck.json http://127.0.0.1:18210/v1/check \
  | python3 -c 'import json, sys; [print(a["grade"], a["name_a"], "+", a["name_b"], a["action"]) for a in json.load(sys.stdin)["alerts"]]'
```

You should see two alerts. The `moderate` paracetamol alert of the first answer is gone:

```
major amiodarone + warfarin change_dose
major heparin + warfarin monitor
```

**At order entry and at signing, send no `min_grade`.** A `moderate` pair that involves a new order (for example a new paracetamol order with warfarin already active, action `monitor`) disappears when `min_grade` is `major`. Show moderate alerts as a notice, as API.md says.

`min_grade` does not bring minor pairs back, whatever its value: `minor` pairs are never in `alerts`. They come back in `information`, and only with `"include_minor": true`.

## An unresolved active line means a gap

Read `unresolved` and `no_interaction_data` on every answer. They list lines the service could not match (`unresolved`), or matched but holds no pairs for (`no_interaction_data`: the table has no interaction rows for that drug).

**For both lists the result is the same: the new order was not checked against that line.** The answer cannot say "no interaction" for it. Show each line, for example: "Not checked against: Inj Heparin 1000 IU/h" or "Not checked: papain (no interaction data)". Both appear in the output under "See it for yourself". Let the doctor fix the name or continue.

The new order itself can be in `no_interaction_data`. Then `alerts` is empty for it, `unresolved` is empty, and nothing was checked. Show "No interaction data: <drug>". Do not show a blank screen.

Do not treat an empty `alerts` list as "safe" when `unresolved` or `no_interaction_data` is not empty.

## PRN and stopped lines

Send PRN orders. A PRN drug can still interact.

Send recently stopped orders if the drug is still acting (for example amiodarone or fluoxetine). Leaving them out hides a real risk.

Each line can carry an optional `status` (`active`, `prn`, `stopped`, `planned` or `held`), and `start` and `stop` dates (ISO 8601 dates or date-times). They are echoed back in `resolved[]`, the status under the name `item_status`. In v1 they are **reserved and have no effect**: the line is checked the same way whatever the value. A stopped line is still checked. Send them if you have them, so that your requests need no change when they start to matter. See [API.md](../API.md).

## Alert levels and failure (clinical decisions)

The first deploying hospital's clinical lead decided these (3 Dec 2026):

- `contraindicated`: the doctor must stop and type a reason to continue. The reason is stored with the order.
- `major`: a pop-up the doctor must acknowledge.
- `moderate`: a notice on screen that does not interrupt.
- `minor`: hidden unless the client asks for it.
- **Fail closed.** The clinical lead chose: block until it answers. An order set or a signing step with medicines is not submitted without an interaction check. If the call fails, times out or returns a non-200, retry once on a second instance or the local library; if that fails too, block with a clear message ("Interaction check unavailable. This order cannot be signed until the check has run.") and alarm whoever is on call. See [INTEGRATION.md](../INTEGRATION.md#if-the-checker-is-down-or-too-slow) and [HOSTING.md](../HOSTING.md).

## Size and speed

This script sends a made-up list of 40 common drugs 50 times, then a list of 200 lines (the same names repeated) 10 times. It waits 0.05 seconds between calls.

```bash
cat > measure.py <<'EOF'
import json, os, statistics, time, urllib.request

DRUGS = """warfarin aspirin clopidogrel heparin enoxaparin amiodarone digoxin metoprolol amlodipine
diltiazem furosemide spironolactone ramipril losartan atorvastatin simvastatin pantoprazole omeprazole
ondansetron domperidone metoclopramide paracetamol tramadol morphine fentanyl midazolam haloperidol
quetiapine sertraline fluoxetine phenytoin carbamazepine levofloxacin ciprofloxacin azithromycin
clarithromycin fluconazole metformin prednisolone ibuprofen""".split()

def run(n, times):
    items = [{"line_id": "ord-%d" % i, "text": DRUGS[i % len(DRUGS)]} for i in range(n)]
    body = json.dumps({"items": items}).encode()
    ms, server = [], []
    for _ in range(times):
        req = urllib.request.Request("http://127.0.0.1:18210/v1/check", data=body, headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + os.environ["DDI_KEY"]})
        t = time.perf_counter()
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
        ms.append((time.perf_counter() - t) * 1000)
        a = json.loads(raw)
        server.append(a["timing_ms"])
        time.sleep(0.05)
    new = [x for x in a["alerts"] if "ord-0" in (x["line_a"], x["line_b"])]
    print("lines %d, calls %d" % (n, times))
    print("  time, request to answer: median %.0f ms, slowest %.0f ms" % (statistics.median(ms), max(ms)))
    print("  time inside the server:  median %.0f ms" % statistics.median(server))
    print("  pairs checked %d, alerts %d, alerts that involve ord-0: %d" % (a["pairs_checked"], len(a["alerts"]), len(new)))
    print("  unresolved %d, no interaction data %d" % (len(a["unresolved"]), len(a["no_interaction_data"])))
    print("  answer size %.0f KB" % (len(raw) / 1000))

run(40, 50)
run(200, 10)
EOF
python3 measure.py
```

On one 8-core Linux computer, with the service on the same machine, you should see numbers like these. Your times will differ:

```
lines 40, calls 50
  time, request to answer: median 44 ms, slowest 52 ms
  time inside the server:  median 35 ms
  pairs checked 780, alerts 371, alerts that involve ord-0: 23
  unresolved 0, no interaction data 0
  answer size 293 KB
lines 200, calls 10
  time, request to answer: median 304 ms, slowest 328 ms
  time inside the server:  median 220 ms
  pairs checked 19500, alerts 9275, alerts that involve ord-0: 115
  unresolved 0, no interaction data 0
  answer size 7029 KB
```

What this means for a ward:

- Most alerts in a long list are between old orders. Here 23 of 371 involved one order. This is why you filter.
- Size and time depend on the list. Drugs that interact often give many more alerts. Measure with your own lists.
- A request takes at most 200 lines. A very long list can give an answer of several megabytes. Set your buffer and timeout limits to allow for it.
- The default limit is 50 requests a second for each key, with a burst of 100. Order entry stays far below it. A timed recheck of every patient at once should pace its calls, or ask the operator for a higher limit.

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

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `curl: (7) Failed to connect to 127.0.0.1 port 18210` | The service is not running, or is still loading. | Start it ([Set up a test service](../INTEGRATION.md#set-up-a-test-service)). On a ward, the order is not checked: fail closed. |
| `"error": "unauthorized"` (401) | The key is missing or wrong. | Set `DDI_KEY` in this terminal. |
| `KeyError: 'DDI_KEY'` from `measure.py` | The variable is not set in this terminal. | Run the `export` line in step 4 of [Set up a test service](../INTEGRATION.md#set-up-a-test-service). |
| `"error": "1 unknown field(s)"` (400) | A top-level field the service does not know, such as `new_items`. | Send all lines in `items` and filter by `line_id`. |
| A drug you know is in `unresolved` | The `text` holds a rate or other extra words, or the name is not known. | Keep form word and drug name in `text`. Put the rate in `dose`. Show the line as not checked. |
| `KeyError: 'line_a'` in your filter | You applied the alert filter to `duplications`. | Filter duplications on `line_ids`. |
| An expected `moderate` alert is missing | The request has `min_grade` set to `major`. | Send no `min_grade` at order entry and signing. |
| `rate limit exceeded` (429) | A timed recheck sent too many calls at once. | Pace the calls. Wait for `Retry-After`. |
| `"error": "too many items (max 200)"` (400) | More than 200 lines. | The order is not checked. Tell the owner of the service. Do not split the list: pairs across the two halves would be missed. |
