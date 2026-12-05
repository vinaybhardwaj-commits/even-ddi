# Integration guide

**Who this is for:** engineers who connect an EMR (electronic medical record: the system where prescriptions are written) or any prescribing system to the checker.
**What you will have:** a working test call, and a plan for where to call the checker, what to show and how to roll it out.

Read [API.md](API.md) for every field. This page is about how to use the fields well.

Contents: [Words](#words-used-on-this-page) · [Test service](#set-up-a-test-service) · [Where to call](#where-to-call-it) · [What to show](#what-to-show-for-each-part-of-the-answer) · [Failure](#if-the-checker-is-down-or-too-slow) · [Shadow mode](#shadow-mode-first) · [Rollout](#a-suggested-rollout) · [Alert fatigue](#alert-fatigue) · [Send back](#what-to-send-back) · [Worked example](#worked-example-an-outpatient-prescription-screen) · [Test the log](#test-the-shadow-log) · [Troubleshooting](#troubleshooting)

## Words used on this page

| Word | Meaning |
|---|---|
| Line | One drug entry in a request. |
| Table | The file that holds the interaction knowledge. |
| Formulary | A hospital's list of medicines. An item code is the identifier of one entry in it. |
| Resolve | To turn the words of a line into ingredients. |
| Grade | How serious an interaction is: `contraindicated`, `major`, `moderate` or `minor`. |
| API key | A secret string that your server sends with each call. |
| Shadow mode | The checker is called and its answer is logged. The prescriber sees nothing. |
| Fail closed | If no check has run, the prescription is held. |
| Local product | A medicine applied at one place, such as a skin cream or an eye drop. |
| NSAID | A group of anti-inflammatory pain-killers, such as ibuprofen. |

## Set up a test service

You need Linux, `git`, `curl` and Python 3.10 or newer, and a copy of the checker folder. [INSTALL.md](INSTALL.md) explains each step. The commands here were run on Linux. macOS: not yet tested. Windows: not yet tested.

All commands on this page run **inside the checker folder**. They use port 18210 on your own computer, so they do not disturb a service you already run (normally on 18100). A port is a numbered door on your computer.

**1. Download the table** (56 MiB, 59.1 MB; needs the internet once):

```bash
mkdir -p tables keys
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696
for f in ddi-table-v1.1.4b-2933a696.ddipack ddi-table-v1.1.4b-2933a696.ddipack.sha256 RELEASE.json; do
  curl -fsSL -o "tables/$f" "$B/$f"
done
(cd tables && sha256sum ddi-table-v1.1.4b-2933a696.ddipack)
```

On macOS use `shasum -a 256` in place of `sha256sum` (not yet tested). You should see:

```
5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435  ddi-table-v1.1.4b-2933a696.ddipack
```

**2. Make a test key:**

```bash
python3 -m api.keys add --client my-test-client --keys keys/keys.json
```

You should see three lines. Your values differ. Copy the key: it is shown once.

```
key_id: k_<8 characters>
client: my-test-client
key (shown once, store it safely): <your key>
```

**3. Start the service** and leave it running. The long number is the pin: the fingerprint of the table you expect. The service refuses any other table.

```bash
scripts/run.sh --table tables/ddi-table-v1.1.4b-2933a696.ddipack --keys keys/keys.json --port 18210 \
  --expect-content-sha256 d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

After a few seconds you should see:

```
ddi-api listening on 127.0.0.1:18210 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

`refuted` is the table's review flag. Read [KNOWN-ISSUES.md](../KNOWN-ISSUES.md) before any live use.

**4. In a second terminal**, in the same folder, put your key in a variable and ask if the service is up. Replace `<your key>` first.

```bash
export DDI_KEY='<your key>'
curl -s http://127.0.0.1:18210/v1/health
```

You should see one line like this (`loaded_at` differs):

```
{"api_version": "v1", "engine_version": "1.0.1", "loaded_at": "2026-12-03T05:02:47Z", "pairs": 191776, "refuted": false, "service_version": "ddi-api-1.0.1", "signed": 411, "status": "ok", "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

## Where to call it

Call the service **when the prescriber is building or signing an order**. Send every active drug line: regular, as-needed (PRN), local (eye, skin, ear), and recently stopped drugs that may still be acting. Do not choose which lines matter; the service does that.

That means:

- the lines being prescribed now, and
- the patient's other active medicines (current inpatient orders, or the home medicines list).

The service has no memory. It only compares the lines you send in one request. If you send only the new drug, it cannot see the old ones.

Good moments:

1. **On adding a drug to the order** (fast feedback, one alert at a time).
2. **Again on signing the whole order** (the check that counts). Always do this one.

Rules for the call:

- Call from your server, never from a browser. The API key must stay on the server.
- Set a short timeout, such as 2 seconds. A normal answer takes a few milliseconds.
- **If the call fails or times out, the order has not been checked, and it is not submitted** (fail closed: see "If the checker is down or too slow" below). Show "Interaction check unavailable", log the failure and alert whoever is on call. Never show "no interactions".
- Use one `line_id` per order line. Your own order-line id works if it is opaque (it says nothing about the patient). Alerts refer to lines by `line_id`, so you can attach each alert to the right row.
- Put an opaque id in `client_ref` (for example a hash of the encounter). **Never put a name, hospital patient ID, contact number or other patient identifier in `client_ref` or in `text`.**
- Store `table_version` and `engine_version` with the check result, with the time.
- **Show the doctor the grade, the action and the action text.** The fields `grade_basis`, `text_basis` and `evidence` are audit codes for pharmacists and support, not for display to the prescriber. Log them; show them only to a pharmacist who asks why an alert has its grade.

### Send the best description you have

For each line, in order of preference:

1. **A `code`, only if your formulary is the one loaded into the table** (today one hospital's formulary; see [TABLE.md](TABLE.md)). Send it on every line, together with `text`. If your hospital's formulary has not been loaded, do **not** send `code`: a code that equals a different item in the loaded formulary would be read as that item. In v1.0.0 the code wins over the text. In the next version (v1.0.1) a code and a name that disagree are not checked at all (`sources_disagree`, see [API.md](API.md#a-code-and-a-name-that-disagree-sources_disagree)).
2. **`text` plus structured `form` and `route`**, when they are real values (see the rule below).
3. **Free text only.** Works, and is the safe choice when you are unsure.

**The route rule.** Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide.

**Send every line, local products included.** Do not filter local products (a cream, an eye drop, a gel) out yourself. The service decides pair by pair whether a local product can be ignored. It sets a pair aside only when it **knows** the product is local (from a formulary code or exact item, a confirmed `form`/`route`, or a clear word such as "eye drops" or "cream") **and every ingredient** in it acts locally. The set-aside pairs go to `suppressed_pairs`. Some local products do act on the whole body (timolol eye drops with verapamil can slow the heart), and the service keeps those alerts. If it is unsure, it keeps the alert and adds the note "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products." (`form_known: false`). See [API.md](API.md#local-products-eye-drops-creams-gels).

### What to show for each part of the answer

The alert levels below are the decision of the first deploying hospital's clinical lead (3 Dec 2026).

**A line the checker could not check (the fourth client behaviour).** A line in `unresolved` or `no_interaction_data` is shown as a notice that does not interrupt, naming the line and, where the answer gives them, its candidate names (`suggestions`). The prescription can be submitted. The client stores that this line was unchecked, with the prescription. If the checker does not answer at all, the prescription is held (fail closed), unlike a line it could not check.

**Oral and skin NSAID together (decision of the first deploying hospital's clinical lead, 3 Dec 2026).** When a systemic NSAID line and a skin NSAID line (a different molecule) are on one prescription, the answer has a `duplications[]` entry with `kind: "same_class_topical"` and `level: "info"`. Show it as a quiet notice, not a warning and not a block. The text is: "Two NSAIDs prescribed together, one of them topical. Absorption from the skin product is low; consider whether both are needed." The skin line is still set aside from pair alerts as usual.

| In the answer | What the EMR shows |
|---|---|
| `alerts[]` with `contraindicated` | Hard stop. The doctor must type a reason to continue. Store the reason with the prescription. |
| `alerts[]` with `major` | A pop-up the doctor must acknowledge. |
| `alerts[]` with `moderate` | A notice on screen that does not interrupt. |
| `information[]` (`minor`, only if you ask) | Hidden unless the client asks for it. Optional "more" panel for pharmacists. Not an alert. |
| `unresolved[]` | A non-interrupting notice: "Not checked for interactions: <name>", with the candidate names where given. Never hide it. The prescription can be submitted; store that the line was unchecked. |
| `no_interaction_data[]` | "Not checked, no interaction data: <name>". Same as `unresolved[]`: a non-interrupting notice, it does not mean safe, and the line is stored as unchecked. |
| `duplications[]` with `warning` | Duplicate-therapy warning. |
| `duplications[]` with `info` | Quiet note at most. This includes kind `same_class_topical`: a systemic NSAID with a skin NSAID (see below). |
| `suppressed_pairs[]` | Pharmacist view only. These were seen but not alerted (local product, form not matching). **Never show them as "no interaction".** A suppressed pair can hide a real alert if the `form` or `route` you sent was wrong. |
| `action_missing: true` (contraindicated, no action in the table) | Show the grade and "Action needs pharmacist review". Never "no action needed". |
| `action: "review"` (major, no specific action) | Show `action_text` as written: it already says to review. |
| an HTTP error or timeout | The prescription is blocked: "Interaction check unavailable". See "If the checker is down or too slow". |

## If the checker is down or too slow

**Decision: fail closed.** The first deploying hospital's clinical lead chose: block until it answers. A prescription with medicines is not submitted without an interaction check. This replaces the common choice of letting the prescriber continue. It applies once the checker is in the prescribing path (after shadow mode; in shadow mode nothing is shown and nothing is blocked).

What the EMR does:

1. Call with a short timeout (2 seconds). On a failure, a timeout or any non-200 (including 429 and 5xx), try once more on a second instance of the service, or on the local library (see HOSTING.md, "Availability").
2. If every attempt fails, the prescription is **not submitted**. The doctor sees a plain message, for example: "Interaction check unavailable. This prescription cannot be submitted until the check has run. Wait a minute and try again. If it still fails, call <on-call number>." The message does not say "no interactions".
3. The EMR logs the failure and raises an alarm to whoever is on call. A failed service now stops a clinic, so someone must be told at once.
4. A 400 (a request your EMR built wrongly) is a bug on your side. It is blocked in the same way, and it is also an alarm.

The EMR team must rehearse this before go-live: stop the service, then check that a prescription is blocked, the message reads well, the alarm reaches the person on call, and the prescription goes through again when the service is back.

To see what a stopped service looks like, press Ctrl+C in the service terminal. Then run:

```bash
curl -sS -m 2 http://127.0.0.1:18210/v1/health
```

You should see this, and `curl` exits with code 7:

```
curl: (7) Failed to connect to 127.0.0.1 port 18210 after 0 ms: Connection refused
```

Newer versions of `curl` end the line with `Could not connect to server`.

Start the service again with step 3 of [Set up a test service](#set-up-a-test-service).

## Shadow mode first

Before any alert reaches a prescriber, run the checker in **shadow mode**: call it, log the answer, show nothing.

How:

1. In your prescribing flow, after the order is signed, call `/v1/check` in the background (do not delay the order).
2. Write one line per check to your own **shadow log**: a timestamp, an opaque order id, `table_version`, `engine_version`, and the parts of the answer you need: the alerts (grade, drug names, `grade_basis`), the unresolved names, the `no_interaction_data` names, the number of `suppressed_pairs`, the duplicates, the HTTP status. **Do not write patient identifiers into it.**
3. Show the prescriber nothing.
4. Run it for at least two weeks of normal activity.

The log format is JSON Lines: one JSON object per line. [Test the shadow log](#test-the-shadow-log) makes a real line.

### How to read the shadow log

Answer these questions, in this order:

1. **Did it work?** Share of lines with `status` 200. Anything else needs a look. Check timeouts and latency.
2. **How often would it alert?** Alerts per 100 orders, by grade. Compare with how many alerts your current system raises.
3. **What would have fired most?** The 25 most frequent `contraindicated` and `major` pairs. Have a pharmacist read each one and say: right, wrong, or right but unwanted.
4. **What was not checked?** The most frequent names in `unresolved` **and** `no_interaction_data`. These are formulary, spelling or table gaps. Also count `suppressed` and have a pharmacist read a sample: a suppressed pair is not "no interaction".
5. **Is the noise tolerable?** Alerts per order, `moderate` especially.

A starter script that reads such a log, and a way to try it, are under [Test the shadow log](#test-the-shadow-log).

The service's own request log (see [HOSTING.md](HOSTING.md)) holds counts and the unresolved and no-data names too, but not the alert pairs. Keep your own shadow log for the pairs.

The checker folder also has an offline replay tool (`shadow/`) that runs past prescriptions through a table and writes a report. It reads a table folder, so it is used by the team that builds tables, not by hosts.

## A suggested rollout

Move to the next step only when the pharmacy owner has read the shadow results and agrees.

| Step | What prescribers see | Stay here until |
|---|---|---|
| 1. Shadow | Nothing. | Service is stable, unresolved names are understood, and the top contraindicated and major pairs have been read by a pharmacist. |
| 2. Contraindicated only | Hard stop; the doctor types a reason to continue. | Overrides are few and the reasons make sense. |
| 3. Add major | A pop-up the doctor must acknowledge. | Prescribers do not click through without reading (check override rate and time on alert). |
| 4. Add moderate | A notice that does not interrupt. | Stable. |

Keep `minor` hidden. If pharmacists want it, turn on `include_minor` for the pharmacist view only.

Filter by grade in your EMR, not with `options.min_grade`. The shadow log and the pharmacist view still need every grade, and step 4 then needs no change to the request. Use `min_grade` only for background rechecks ([examples/INPATIENT.md](examples/INPATIENT.md)). At order entry and at signing, send no `min_grade`.

## Alert fatigue

People stop reading alerts that fire too often. Keep these habits:

- **Interrupt only for what must be read.** Contraindicated and major interrupt. Moderate does not.
- **Use acknowledgements only for background rechecks and the whole-patient view.** At order entry and at signing, show every alert that involves a line being ordered now, even if it was acknowledged a moment earlier. Remember an acknowledgement by (`alert_id`, `line_a`, `line_b`) in that encounter. Do not use `id` (`"<mol_a>-<mol_b>"`) alone: it is the same for every pair of lines that holds the same two drugs. See [examples/INPATIENT.md](examples/INPATIENT.md).
- **Show the action first.** Put `action_text` in the first line of the alert. For `action_missing`, say that pharmacist review is needed.
- **Send a `code` (only if your formulary is loaded) or confirmed structured form/route** so local products do not raise noise. When unsure, send neither: extra noise is safer than a silenced alert.
- **Show the check was run, but only when it was.** Show "Interaction check done" only when all four hold: the status was 200, you sent every active line, `unresolved` and `no_interaction_data` are both empty, and `pairs_checked` is greater than 0. In every other case show the "not checked" lines instead of the mark.
- **Review override reasons every month.** A pair that is always overridden is either a table problem (report it) or a training problem.

## What to send back

The project improves from your real use. Please send the owners of the repository:

1. **Unresolved names**, with counts, every month. These are drug lines the service could not read. Names only: no patient data. (The request log has them under `unresolved`.) Free-text lines sometimes hold a name or a bed number, so read the list by eye before sending it and remove anything that is not a drug name.
2. **Overrides with reasons**: for each contraindicated or major alert that prescribers overrode, the pair (the alert `id` and the two names), the grade, the override reason text your prescribers chose, and how many times. No patient data.
3. **Wrong grades**: any pair that a pharmacist says is too high or too low, with the pair, the `table_version`, and the reason. See [TABLE.md](TABLE.md) for how a report is handled.
4. **`no_interaction_data` names** and pairs the table had no row for: they are the list of what the table is missing. (In the service's request log the pairs are pairs of molecule ids, as in `mol_a` and `mol_b`.)

The repository is public: an issue is visible to everyone. Attach a file to an issue only when it holds drug names and counts and nothing else. For anything you are unsure about, use the contact the release owner gave you. Do not send patient identifiers or keys.

## Worked example: an outpatient prescription screen

This is a made-up system, to show the mapping. It sends no `code`, because its item codes are not codes of the formulary loaded into the table (see "Send the best description you have").

**Where the call goes.** One call per prescription, at the step where the whole prescription is validated (for example when the doctor presses "Generate"), after the lines are final and before the document is made. Not on every autosave, and not at final submit. Drug pairs need the whole list, so send every line in one request.

**One medicine line of this system, and the request built from it.**

| Field of the line | Goes to | Rule |
|---|---|---|
| `item_code` (a catalogue code) | `code` | Send it ONLY when it is an item code of the formulary loaded into the table, together with `text`. A code the table does not know does not help, and it can change how the line's form is read: leave it out. |
| `generic_name` (the ingredient name), else `brand_name` | `text` | ONE name only. Never join the brand name and the generic name into one text. |
| `brand_name`, when it differs from `generic_name` (optional second try) | `text` | If a line comes back could-not-check (in `unresolved` or `no_interaction_data`) and the brand name differs from the generic name, you may send that line again with `text` = `brand_name`, and accept the answer only if it names every ingredient the generic name lists. Send the other lines with it again: pairs need the whole list. |
| `dosage` | `dose` | Pass it through untouched. v1 does not use `dose` to change a grade. |
| `route` (a catalogue default the doctor may never have seen) | not sent | **Do not send `route` unless the doctor confirmed it for this line.** The service trusts a request route even when it is wrong: a default `topical` on a systemic line moves a real alert into `suppressed_pairs`. A form word in the text ("Tab", "Inj", "Eye Drops") and the item code, when you send one, decide instead. |
| `frequency`, `duration`, instructions | not sent | Free text the checker cannot use. |
| the system's own row id | not sent | Do not use it as `line_id`: use `m` plus the line's position (`m0`, `m1`, ...), so each alert maps to its row. |

Why the generic name first: on real prescriptions, sending the generic name checked slightly more lines than the brand name, and never dropped a listed ingredient; brand names sometimes resolve to a product with fewer ingredients and still say fully checked.

v1.0.0 takes no separate `generic_name` or `brand_name` request fields: an unknown field answers `400`. The next version (v1.0.1) takes both: see [API.md](API.md#separate-name-fields-generic_name-and-brand_name).

Leave out any empty optional value (an empty string counts as absent). Never send `options.min_grade`: ask for everything and filter when you display. Never put patient data in a line or in `client_ref` (use an opaque id, for example a hash of the prescription id).

Save the request and send it. The service from [Set up a test service](#set-up-a-test-service) must be running.

```bash
cat > rx.json <<'EOF'
{"items": [
   {"line_id": "m0", "text": "Warfarin 5mg", "dose": "1 tablet"},
   {"line_id": "m1", "text": "Ecosprn 75", "dose": "1 tablet"},
   {"line_id": "m2", "text": "Aspirin 75mg"},
   {"line_id": "m3", "text": "Diclofenac ointment"}
 ],
 "client_ref": "rx:9f2c61a0"}
EOF
curl -s -o answer.json -w 'HTTP %{http_code}\n' -m 2 \
  -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d @rx.json http://127.0.0.1:18210/v1/check
```

You should see:

```
HTTP 200
```

Print the parts of the answer that matter:

```bash
cat > show.py <<'EOF'
import json, sys
ans = json.load(open(sys.argv[1]))
print("table", ans["table_version"], " engine", ans["engine_version"])
for a in ans["alerts"]:
    print("ALERT", a["grade"], a["name_a"], "(%s)" % a["line_a"], "+", a["name_b"], "(%s)" % a["line_b"])
    print("  action:", a["action"], " alert_id:", a["alert_id"], " form_known:", a["form_known"])
    print("  ", a["action_text"])
for r in ans["resolved"]:
    if r["status"] == "unresolved":
        print("NOT CHECKED", r["line_id"], r["input"], "|", r["unresolved_reason"], "| suggestions:", r.get("suggestions", []))
for n in ans["no_interaction_data"]:
    print("NO INTERACTION DATA", n["line_id"], n["name"])
for s in ans["suppressed_pairs"]:
    print("PHARMACIST REVIEW", s["line_a"], "+", s["line_b"], s["reason"], s["local_kind"])
EOF
python3 show.py answer.json
```

You should see:

```
table ddi-table-v1.1.4b-2933a696  engine 1.0.1
ALERT major aspirin (m2) + warfarin (m0)
  action: avoid  alert_id: a2-d0528008068e3278  form_known: False
   Avoid aspirin with warfarin unless specifically indicated; then low dose, gastroprotection and close INR monitoring.
NOT CHECKED m1 Ecosprn 75 | no_match | suggestions: ['ecosprin 75 tablet']
PHARMACIST REVIEW m2 + m3 local_route skin
PHARMACIST REVIEW m3 + m0 local_route skin
```

What the answer means (table `ddi-table-v1.1.4b-2933a696`, engine 1.0.1, status 200):

- One `major` alert, aspirin (`m2`) with warfarin (`m0`), `action: "avoid"`, `alert_id` `a2-d0528008068e3278`. Both lines resolved from their text. Neither text holds a form word, so the alert has `form_known: false` and a `form_note`.
- `m1` is a misspelt typed brand with no generic name, so the brand is sent: the checker does not guess. It is in `unresolved` (`no_match`), with the suggestion `ecosprin 75 tablet` in `resolved[1].suggestions`. The screen shows "Not checked for interactions: Ecosprn 75" and the prescriber decides.
- `m3` is a skin ointment: its two pairs (with `m2` and with `m0`) are in `suppressed_pairs` with `reason: "local_route"`, `local_kind: "skin"`. The screen shows "Needs pharmacist review". An entry has no names: take them from your own rows `line_a` and `line_b` point to.

**What the prescriber sees, after shadow mode** (the alert levels are the clinical lead's decision, above). `contraindicated`: a stop; the doctor types a reason to continue, and you store it. `major`: a pop-up the doctor must acknowledge. `moderate`: a notice that does not interrupt. `duplications`: a duplicate-therapy warning. `suppressed_pairs`: "Needs pharmacist review". `unresolved` and `no_interaction_data`: a non-interrupting notice "Not checked for interactions: <name>" (with candidate names where given), never hidden; the prescription can be submitted and the line is stored as unchecked. HTTP error or timeout, after the retry: the prescription is blocked with "Interaction check unavailable" (fail closed), never "no interactions". `minor`: hidden. Roll out in the order in "A suggested rollout".

**Timeout and failure.** Call from your server with a 2 second timeout. Retry once on a timeout, a connection error, `429` or `5xx`; do not retry a `400` or `401` (block and alarm: the request or the key is wrong), and do not retry inside the same click. If the call fails, times out or returns a non-200, the prescription has not been checked: retry once (where it applies) on the second instance or the local library, and if that fails too, block the prescription (fail closed), log the failure and alarm the person on call.

**Shadow log, one line per prescription:** time, opaque prescription id, `table_version`, `engine_version`, HTTP status and call time, lines sent / resolved / unresolved, the unresolved names, each alert (grade, the two names, `id`, `alert_id`, `action`), each `suppressed_pairs` entry, duplicates. No patient identifiers. The starter script under "Test the shadow log" reads a log of this shape.

## Test the shadow log

Do the [worked example](#worked-example-an-outpatient-prescription-screen) first: it saves `answer.json`. For what to look for in the report, see [How to read the shadow log](#how-to-read-the-shadow-log).

**1. Write the logger.** It turns one answer into one log line. In your EMR, do the same in your own code.

```bash
cat > shadow_line.py <<'EOF'
import datetime, json, sys
ans = json.load(open(sys.argv[1]))
text = {r["line_id"]: r["input"] for r in ans["resolved"]}
print(json.dumps({
    "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "order": sys.argv[2], "status": int(sys.argv[3]),
    "table": ans["table_version"], "engine": ans["engine_version"],
    "n_items": len(ans["resolved"]),
    "n_resolved": sum(r["status"] == "resolved" for r in ans["resolved"]),
    "alerts": [{"grade": a["grade"], "a": a["name_a"], "b": a["name_b"], "id": a["id"],
                "alert_id": a["alert_id"], "action": a["action"]} for a in ans["alerts"]],
    "unresolved": [u["text"] for u in ans["unresolved"]],
    "no_data": [n["name"] for n in ans["no_interaction_data"]],
    "suppressed": len(ans["suppressed_pairs"]),
    "suppressed_pairs": [[text[s["line_a"]], text[s["line_b"]], s["reason"]] for s in ans["suppressed_pairs"]],
    "dup": [d["name"] for d in ans["duplications"]],
}))
EOF
python3 shadow_line.py answer.json a1f3 200 >> shadow.jsonl
cat shadow.jsonl
```

You should see (your `ts` differs):

```
{"ts": "2026-12-03T05:04:34Z", "order": "a1f3", "status": 200, "table": "ddi-table-v1.1.4b-2933a696", "engine": "1.0.1", "n_items": 4, "n_resolved": 3, "alerts": [{"grade": "major", "a": "aspirin", "b": "warfarin", "id": "69-810", "alert_id": "a2-d0528008068e3278", "action": "avoid"}], "unresolved": ["Ecosprn 75"], "no_data": [], "suppressed": 2, "suppressed_pairs": [["Aspirin 75mg", "Diclofenac ointment", "local_route"], ["Diclofenac ointment", "Warfarin 5mg", "local_route"]], "dup": []}
```

The log holds `status` and the call's answer. This test script does not measure the call time: add that in your own code. When a call fails there is no answer: log the time, the order id and the status, with `"status": 0` for no response.

**2. Write the report script** (Python, standard library):

```bash
cat > read_shadow.py <<'EOF'
import json, collections, sys
grades = collections.Counter(); pairs = collections.Counter(); unres = collections.Counter(); nodata = collections.Counter()
orders = ok = supp = 0
for line in open(sys.argv[1]):
    r = json.loads(line); orders += 1; ok += r["status"] == 200
    for a in r.get("alerts", []):
        pairs[(a["grade"], *sorted((a["a"], a["b"])))] += 1
    for g in ("contraindicated", "major", "moderate"):
        if any(a["grade"] == g for a in r.get("alerts", [])):
            grades[g] += 1
    for u in r.get("unresolved", []): unres[u] += 1
    for n in r.get("no_data", []): nodata[n] += 1
    supp += r.get("suppressed", 0)
print("orders", orders, "ok", ok)
for g in ("contraindicated", "major", "moderate"):
    print("%-16s orders with at least one: %d (%.1f per 100)" % (g, grades[g], 100 * grades[g] / max(orders, 1)))
print("top pairs:");      [print(" ", n, p) for p, n in pairs.most_common(25)]
print("top unresolved (name not read):"); [print(" ", n, u) for u, n in unres.most_common(25)]
print("top no_interaction_data (read, no rows):"); [print(" ", n, u) for u, n in nodata.most_common(25)]
print("suppressed pairs (a pharmacist should read a sample):", supp)
EOF
python3 read_shadow.py shadow.jsonl
```

You should see:

```
orders 1 ok 1
contraindicated  orders with at least one: 0 (0.0 per 100)
major            orders with at least one: 1 (100.0 per 100)
moderate         orders with at least one: 0 (0.0 per 100)
top pairs:
  1 ('major', 'aspirin', 'warfarin')
top unresolved (name not read):
  1 Ecosprn 75
top no_interaction_data (read, no rows):
suppressed pairs (a pharmacist should read a sample): 2
```

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `curl: (7) Failed to connect to 127.0.0.1 port 18210` | The service is not running, or is still loading. | Start it (step 3). Wait for the `listening on` line. In an EMR: the order is not checked, so fail closed. |
| `"error": "unauthorized"` (401) | The key is missing or wrong. A new terminal has no `DDI_KEY`. | Set `DDI_KEY` again (step 4). |
| `"error": "items[0]: 1 unknown field(s)"` (400) | A line has a field the service does not know, such as `generic_name`. | Send only the fields in [API.md](API.md#items-what-you-send). |
| `"error": "items[1].line_id duplicates an earlier line_id"` (400) | Two lines share a `line_id`. | Give each line its own. |
| `"error": "client_ref must be a string of 1-64 characters from A-Z a-z 0-9 . _ : -"` (400) | `client_ref` has a space or another character. | Use an opaque id with those characters only. |
| `"error": "too many items (max 200)"` (400) | More than 200 lines. | Send 200 lines or fewer. |
| `rate limit exceeded` (429) | Too many calls for one key. | Wait for the `Retry-After` time. Retry once. |
| `refusing to start: no sha256 sidecar` | The `.sha256` file is not beside the table. | Download all three files (step 1). |
| `refusing to start: VerifyError: content_sha256 ... is not the expected ...` | The pin does not match this table. | Check the pin and the table file name. Do not remove the pin. |
| `port 18210 is in use` | Another program uses the port. | Stop it, or use another port in step 3 and in every address. |
