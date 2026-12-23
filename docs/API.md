# API guide

**Who this is for:** the programmer who connects a prescribing system to the checker.
**What you will have:** a working request on your own computer, and the meaning of every part of the answer.

Version 1.0.0 is for integration and testing, not for live prescribing. Read [KNOWN-ISSUES.md](../KNOWN-ISSUES.md) first.

Commands were run on Linux. On macOS: **not yet tested** (macOS ships the older shell bash 3.2). On Windows: **not yet tested**.

Contents: [Words](#words-used-here) · [Start a test service](#start-a-test-service) · [Basics](#basics) · [Items](#items-what-you-send) · [POST /v1/check](#post-v1check) · [Your medicine line](#from-your-medicine-line-to-an-item) · [The answer](#reading-the-answer) · [Grades](#grades-and-what-your-system-should-do) · [Actions](#actions) · [Duplicates](#duplicates) · [Unchecked lines](#unchecked-lines-what-your-system-must-show) · [Local products](#local-products-eye-drops-creams-gels) · [Next version (v1.0.1)](#in-the-next-version-v101) · [Other requests](#other-endpoints) · [Without a server](#the-same-request-without-a-server) · [Errors](#errors) · [Troubleshooting](#troubleshooting) · [Limits](#limits) · [Versions](#versioning)

## Words used here

| Word | Meaning |
|---|---|
| API | The set of requests one program can send to another. |
| Service | The checker running as a program that waits for requests. |
| Endpoint | One address of the service, for one kind of request. |
| JSON | A text format for structured data. |
| EMR | The electronic medical record system where prescriptions are written. |
| Table | The one file that holds all the interaction knowledge. See [TABLE.md](TABLE.md). |
| Pin | The table's fingerprint, given to the service so that it refuses any other table. |
| Key | A secret string that your program sends with each request. |
| Header | A named line sent along with a web request, ahead of the data. |
| UTF-8 | The usual standard way to store text as bytes. |
| Variable | A name in your terminal that holds a value, such as `DDI_KEY`. |
| Grade | How serious an interaction is. |
| Ingredient (molecule) | One active drug substance. |
| Formulary | A hospital's own list of medicines and their item codes. |
| Systemic | Reaches the blood, as a tablet or an injection does. |
| Local | Acts where it is put, as an eye drop or a skin cream does. |

## Start a test service

You need `git`, `curl` and Python 3.10 or newer, and a clone (your own copy) of the checker repository. [INSTALL.md](INSTALL.md), steps A1 and A2, gets you there. Run every command on this page from the top folder of the clone, in one terminal window.

**1. Download the table** (56 MiB, 59.1 MB). The `PIN` value is the table's fingerprint.

```bash
mkdir -p "$HOME/ddi-guide/tables"
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696
for f in ddi-table-v1.1.4b-2933a696.ddipack ddi-table-v1.1.4b-2933a696.ddipack.sha256 RELEASE.json; do
  curl -fsSL -o "$HOME/ddi-guide/tables/$f" "$B/$f"
done
export T="$HOME/ddi-guide/tables/ddi-table-v1.1.4b-2933a696.ddipack"
export PIN=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
ls "$HOME/ddi-guide/tables"
```

You should see:

```text
RELEASE.json
ddi-table-v1.1.4b-2933a696.ddipack
ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

**2. Make a key.** The key is shown only once, so this command puts it straight into the variable `DDI_KEY`.

```bash
export DDI_KEY="$(python3 -m api.keys add --client api-guide --keys "$HOME/ddi-guide/keys.json" | sed -n 's/^key (shown once, store it safely): //p')"
echo "key length: ${#DDI_KEY}"
```

```text
key length: 43
```

**3. Start the service.** This guide uses port 18247, so it does not disturb a service you already run (normally on 18100). A port is a numbered door on your computer. `127.0.0.1` means "this computer only".

```bash
export DDI_URL=http://127.0.0.1:18247
python3 -m api.serve --table "$T" --expect-content-sha256 "$PIN" \
  --keys "$HOME/ddi-guide/keys.json" --log "$HOME/ddi-guide/requests.log" \
  --host 127.0.0.1 --port 18247 > "$HOME/ddi-guide/service.out" 2>&1 &
DDI_PID=$!
for i in $(seq 60); do curl -sf "$DDI_URL/v1/health" > /dev/null && break; sleep 1; done
cat "$HOME/ddi-guide/service.out"
```

After about 10 seconds you should see one line:

```text
ddi-api listening on 127.0.0.1:18247 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

`refuted=False` means the table file does not record a passed independent review. It is one reason this release is for testing only. [TABLE.md](TABLE.md#what-refuted-means) explains it.

When you have finished with this page, stop the service with `kill "$DDI_PID"`.

## Basics

- Every path starts with `/v1`. Example: `/v1/check`.
- Send JSON in UTF-8, with a `Content-Length` header (`curl` and the examples below add it). A body sent in pieces ("chunked") is refused.
- Every endpoint except `/v1/health` and `/v1/version` needs your key, in this header:

  ```text
  Authorization: Bearer <your-key>
  ```

  The header `X-API-Key: <your-key>` also works. Use one key for each client system. [HOSTING.md](HOSTING.md) shows how an operator makes keys.
- Every answer is JSON, errors included.
- Every answer carries these four fields:

  | Field | Meaning |
  |---|---|
  | `api_version` | `"v1"`. |
  | `table_version` | The table that produced the answer. |
  | `table_id` | The same value as `table_version`. |
  | `engine_version` | The checker release that produced the answer: `"1.0.0"` (in the next version, v1.0.1: `"1.0.1"`). |

  **Store `table_version` and `engine_version` with every decision you log.**
- The old paths `/check` and `/health` still work. Use `/v1/...` in new code.
- Call the service from your server, never from a web browser. The key must stay secret.

## Items: what you send

A request holds a list called `items`. One item is one prescribed medicine line.

| Field | Type | Rules |
|---|---|---|
| `text` | string | The medicine line, for example `Tab Warfarin 5mg OD`. Needed unless you send `code` (in the next version, v1.0.1: or `generic_name` or `brand_name`). |
| `code` | string | Optional. An item code from the formulary loaded into the table (today one hospital's). **If your formulary is not the loaded one, never send `code`.** From 7.0.2 `code` may also carry a key of the client catalogue map, when the service was started with one (see [V7.0.2](#v702-reading-every-line-the-emr-can-send)). |
| `line_id` | string | Optional. 1 to 128 characters, different on each line. Default: `L0`, `L1`, and so on. Alerts point to lines by this id. Never put a patient identifier in it. |
| `form` | string or null | Optional, for example `tablet` or `eye drops`. See the rule below. |
| `route` | string or null | Optional, for example `oral`, `iv` or `topical` (on the skin). See the rule below. |
| `generic_name`, `brand_name` | string or null | Optional, in the next version (v1.0.1) only. See [Separate name fields](#separate-name-fields-generic_name-and-brand_name). |
| `dose` | string or null | Optional. Accepted, but it changes no grade. |
| `status` | string or null | Optional: `active`, `prn` (as needed), `stopped`, `planned` or `held`. Sent back as `item_status`. **It has no effect: a stopped line is still checked.** |
| `start`, `stop` | string or null | Optional dates such as `2026-12-02` or `2026-12-02T10:30+05:30`. Sent back unchanged. No effect on the check. |

**The rule for `form` and `route`.** Send them only when the prescriber confirmed them for this line. Do not send a catalogue default. The service believes what you send. A wrong `topical` can hide a real alert. When unsure, send neither.

Any other field is refused with error 400. A field named `group` is also refused, in the next version (v1.0.1) too. It is planned for a later version ([ROADMAP-V2.md](ROADMAP-V2.md)).

A line can be sent three ways:

```json
{"text": "Tab Warfarin 5mg OD"}
{"code": "EX-0001"}
{"line_id": "rx1", "text": "Warfarin", "form": "tablet", "route": "oral", "dose": "5 mg"}
```

`EX-0001` is a made-up code. In v1.0.0, if the table knows a code, the code decides the ingredients. In the next version (v1.0.1), a known code sent with a name that points to another drug is not checked ([sources_disagree](#a-code-and-a-name-that-disagree-sources_disagree)). If the table does not know the code, it reads `text`. With a code it does not know and no text, the line comes back unchecked.

## POST /v1/check

`POST` is the kind of web request that sends data. This one checks a list of lines against each other.

| Request field | Rules |
|---|---|
| `items` | Required list, at most 200 items. An empty list is allowed. |
| `options.include_minor` | Optional, `true` or `false` (default). See [Minor](#minor). |
| `options.min_grade` | Optional: `contraindicated`, `major`, `moderate` or `minor`. Keeps only alerts at that grade or worse. **It hides alerts. Do not set it when a prescriber is ordering or signing.** |
| `client_ref` | Optional. Your own reference, 1 to 64 characters from `A-Z a-z 0-9 . _ : -`. Sent back and written to the service's log. **Never a patient identifier.** |
| `context` | Optional object of patient fields, used only for `dose_advice`. It never changes an alert or a grade. See [Patient fields and dose advice](#patient-fields-and-dose-advice). |

### V6 patient- and dose-aware checks

`options.v6: true` adds a `v6` object (enzyme roles of medicine pairs, kidney, liver, age, pregnancy, breastfeeding, stack and pharmacogenomic checks, timing after stopping). It never changes an alert, a grade or any other part of the answer, and it is off by default. It reads the fields of `context` above and the extra fields listed in [docs/V6.md](V6.md), where the request, the response and the meaning of `needs` are described in full.

### Patient fields and dose advice

All patient fields go in `context`. **All are optional.** They are used for `dose_advice`. Four of them (`age_years`, `egfr`, `crcl` and `diagnoses`) and `specialty` are also read by the grading rules of [docs/GRADING.md](GRADING.md), which can lower an alert's grade; nothing else in `context` changes a grade. A value that cannot be read does not fail the request; `dose_advice_context.notes` says so. Notes never repeat a value that was refused. The checker calls no other system: everything it uses is in the request.

| `context` field | Form |
|---|---|
| `age_years` | Number, 0 to 130. |
| `sex` | `male` or `female` (`m`, `f`). |
| `weight_kg`, `height_cm` | Numbers. Height is accepted and used in no calculation. |
| `serum_creatinine` | `{"value": 1.4, "unit": "mg/dL", "date": "2026-11-30"}`. `unit` is `mg/dL` (default) or `umol/L`. A bare number is read as mg per dL. The date is shown back; how old it is is not judged. |
| `egfr` | eGFR, if you have one, mL per min per 1.73 m2. |
| `crcl` | Creatinine clearance, if you have one, mL per min. It is used instead of the calculated one. |
| `child_pugh` | `A`, `B`, `C` or a score 5 to 15. |
| `potassium`, `sodium` | Numbers, mmol per L. Accepted; **no rule uses them yet.** |
| `diagnoses` | List of `{"code": "N18.4", "text": "CKD stage 4"}` (ICD-10 code, text, or both) or plain strings. Accepted; **no rule uses them yet.** |
| `vitals` | `{"systolic_bp": 130, "diastolic_bp": 80, "heart_rate": 72}`. Accepted; **no rule uses them yet.** |
| `specialty` | Text, optional: the prescriber's specialty, for example `gynaecology`, `obstetrics and gynaecology`, `reproductive medicine`, `IVF`. Read only by the India-practice regrade (letrozole with an oestrogen or a progestin, see [docs/GRADING.md](GRADING.md)); absent or any other specialty keeps the earlier grade. |
| `pregnant`, `lactating` | `true` or `false`. Not checked. |

**Current medicines and start dates** are not `context` fields. Send each current medicine as an item beside the new ones, with `"status": "active"` and `"start": "2026-10-01"`. Status and start are echoed back and change nothing in the check.

#### Example: new order with current medicines

```json
{"items": [
   {"line_id": "new1", "text": "Tab Forcan 150", "status": "planned"},
   {"line_id": "cur1", "text": "Tab Warf 5mg", "status": "active", "start": "2026-10-01"},
   {"line_id": "cur2", "text": "Tab Glycomet 500", "status": "active", "start": "2025-04-12"}],
 "context": {"age_years": 68, "sex": "female", "weight_kg": 58, "height_cm": 155,
   "serum_creatinine": {"value": 1.4, "unit": "mg/dL", "date": "2026-11-30"},
   "potassium": 5.1, "sodium": 136,
   "diagnoses": [{"code": "E11.9", "text": "type 2 diabetes"}],
   "vitals": {"systolic_bp": 142, "diastolic_bp": 86, "heart_rate": 78}}}
```

#### Example: no creatinine

```json
{"items": [{"line_id": "a", "text": "metformin"}], "context": {"age_years": 60, "sex": "male"}}
```

The renal entries of `dose_advice` come back with `"status": "needs_value"` and `"needs": "needs eGFR"`, and `dose_advice_context.kidney_function.needs` says `["needs serum creatinine", "needs weight"]`.

#### Kidney function

The checker calculates **eGFR by CKD-EPI 2021 (race-free)**, and **creatinine clearance by Cockcroft-Gault** alongside when a weight is sent (actual weight as sent). Both are rounded to 1 decimal, halves away from zero; `umol/L` is divided by 88.4 and rounded to 2 decimals. Stages are cut at 90, 60, 45, 30 and 15. Neither is calculated under 18 years. A creatinine below 0.1 or above 25 mg per dL is not used.

`dose_advice_context.kidney_function` holds `ckd_epi_2021`, `stage`, `cockcroft_gault`, `conservative` (the lower of the two), `supplied` (the eGFR you sent), `used_for_rules`, `serum_creatinine_date` and `needs`. **When you send an eGFR and a creatinine and the two eGFR values differ, the rules use the lower one.** eGFR rules are compared with the eGFR and creatinine clearance rules with creatinine clearance; one is never used as the other.

#### dose_advice entries

Every checked answer has a `dose_advice` list: renal, hepatic and age statements from product labels for the resolved medicines. It covers only some label statements: **no entry does not mean that no adjustment is needed.**

| `status` | Meaning |
|---|---|
| `applies` | The label's condition is met by the values sent. |
| `applies_if_adult` | Met, but no age was sent. `needs` is `needs age`. |
| `needs_value` | An input is missing. `needs` names it (`needs eGFR`, `needs CrCl`, `needs eGFR or CrCl`, `needs Child-Pugh`, `needs age`, `needs measured GFR`); `missing_fields` lists request fields that would supply it. |
| `measure_differs` | A value is there, but not the measure the label states. `needs` names that one. |
| `cannot_decide` | The label gives no testable condition. Read `evidence_quote`. |
| `check_sentence` | **Shown, not decided.** Either the rule is marked `action: check_sentence` (shown whenever the medicine is there, whatever the patient), or the number matches but the sentence has conditions that were not tested. Read `evidence_quote`. |
| `not_for_this_age_group` | An adult statement, a patient under 18. |

A statement whose tested condition is known not to be met is left out.

### A first request

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"line_id":"rx1","text":"Tab Warfarin 5mg OD"},{"line_id":"rx2","text":"Tab Aspirin 75mg"}],"client_ref":"c7f3a9e1"}' \
  "$DDI_URL/v1/check" > "$HOME/ddi-guide/answer.json"
python3 -c '
import json, sys
a = json.load(open(sys.argv[1]))
for x in a["alerts"]:
    del x["evidence"], x["text_basis"]      # audit fields, left out of this printout
    from engine.emit import PROVENANCE_FIELDS
    for k in PROVENANCE_FIELDS + ("table_fields",):     # provenance fields, left out too
        x.pop(k, None)
del a["resolved"], a["timing_ms"]           # shown separately below; time varies
print(json.dumps(a, indent=1, sort_keys=True))
' "$HOME/ddi-guide/answer.json"
```

You should see:

```text
{
 "advisories": [],
 "alerts": [
  {
   "action": "avoid",
   "action_missing": false,
   "action_text": "Avoid aspirin with warfarin unless specifically indicated; then low dose, gastroprotection and close INR monitoring.",
   "alert_id": "a2-6ff6b35cb68ce487",
   "form_condition": "",
   "form_known": true,
   "form_note": null,
   "grade": "major",
   "grade_basis": "source_stated",
   "id": "69-810",
   "line_a": "rx2",
   "line_b": "rx1",
   "mechanism": "",
   "mol_a": 69,
   "mol_b": 810,
   "name_a": "aspirin",
   "name_b": "warfarin",
   "policy_id": null,
   "review_v": false,
   "rule_ids": [],
   "signed": false
  }
 ],
 "api_version": "v1",
 "client_ref": "c7f3a9e1",
 "duplications": [],
 "engine_version": "1.0.1",
 "information": [],
 "minor_withheld": 0,
 "no_interaction_data": [],
 "pairs_checked": 1,
 "refuted": false,
 "suppressed": {
  "form_condition_not_met": 0,
  "insufficient": 0,
  "local_route": 0,
  "same_line": 0
 },
 "suppressed_pairs": [],
 "table_id": "ddi-table-v1.1.4b-2933a696",
 "table_version": "ddi-table-v1.1.4b-2933a696",
 "unresolved": []
}
```

### Python (no extra packages)

```bash
cat > "$HOME/ddi-guide/check.py" <<'PY'
import json, os, urllib.request

def check(items, **extra):
    body = json.dumps({"items": items, **extra}).encode()
    req = urllib.request.Request(
        os.environ["DDI_URL"] + "/v1/check", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["DDI_KEY"]})
    with urllib.request.urlopen(req, timeout=2) as r:
        return json.load(r)

ans = check([{"line_id": "rx1", "text": "Tab Warfarin 5mg OD"},
             {"line_id": "rx2", "text": "Tab Aspirin 75mg"},
             {"line_id": "rx3", "text": "Tab Paracetamol 500mg"},
             {"line_id": "rx4", "text": "Inj Paracetamol 1 g"},
             {"line_id": "rx5", "text": "xyzzy"}])
for a in ans["alerts"]:
    print(a["grade"], a["line_a"], a["name_a"], "+", a["line_b"], a["name_b"], "->", a["action_text"])
for d in ans["duplications"]:
    print("DUPLICATE", d["level"], d["name"], d["line_ids"])
for u in ans["unresolved"]:
    print("NOT CHECKED (name not recognised):", u["line_id"], u["text"])
for n in ans["no_interaction_data"]:
    print("NOT CHECKED (no interaction data):", n["name"])
for s in ans["suppressed_pairs"]:
    print("FOR THE PHARMACIST (set aside):", s["line_a"], s["line_b"], s["grade"], s["reason"])
print("pairs checked:", ans["pairs_checked"])
print(ans["table_version"], ans["engine_version"])
PY
python3 "$HOME/ddi-guide/check.py"
```

```text
major rx2 aspirin + rx1 warfarin -> Avoid aspirin with warfarin unless specifically indicated; then low dose, gastroprotection and close INR monitoring.
moderate rx3 acetaminophen + rx1 warfarin -> Check INR if paracetamol is taken regularly at 2 g/day or more.
moderate rx4 acetaminophen + rx1 warfarin -> Check INR if paracetamol is taken regularly at 2 g/day or more.
DUPLICATE warning acetaminophen ['rx3', 'rx4']
NOT CHECKED (name not recognised): rx5 xyzzy
pairs checked: 5
ddi-table-v1.1.4b-2933a696 1.0.1
```

An empty `alerts` list is reassuring only when `unresolved` and `no_interaction_data` are empty too, and a pharmacist has read `suppressed_pairs`. When the service answers with an error, Python raises `urllib.error.HTTPError`. Its body is still JSON.

### JavaScript (Node 18 or newer; run here with Node 22)

Node is a program that runs JavaScript outside a browser. Skip this if you do not use it.

```bash
cat > "$HOME/ddi-guide/check.mjs" <<'JS'
const res = await fetch(process.env.DDI_URL + "/v1/check", {
  method: "POST",
  headers: {"Content-Type": "application/json",
            "Authorization": "Bearer " + process.env.DDI_KEY},
  body: JSON.stringify({items: [{line_id: "rx1", text: "Tab Warfarin 5mg OD"},
                                {line_id: "rx2", text: "Tab Aspirin 75mg"}]}),
  signal: AbortSignal.timeout(2000),
});
const a = await res.json();                 // errors are JSON too
if (!res.ok) throw new Error(res.status + " " + a.error);
for (const x of a.alerts) console.log(x.grade, x.name_a, "+", x.name_b);
console.log("not checked:", a.unresolved.length + a.no_interaction_data.length);
console.log("set aside for the pharmacist:", a.suppressed_pairs.length);
JS
node "$HOME/ddi-guide/check.mjs"
```

```text
major aspirin + warfarin
not checked: 0
set aside for the pharmacist: 0
```

**V4 candidate:** allergies, pregnancy, lactation and older-age criteria are answered in a separate `v4` object, only when asked (`options.v4: true`). See [V4.md](V4.md); it replaces what this page says about those fields.

## From your medicine line to an item

This is the accepted way to fill an item. [INTEGRATION.md](INTEGRATION.md#worked-example-an-outpatient-prescription-screen) has the full worked example.

| What your system holds | What you send |
|---|---|
| Generic (ingredient) name | `text`. Send it first. **One name only.** Never join brand and generic names. |
| Brand name | `text`, only when there is no generic name. If a line sent by generic name comes back unchecked, you may send it again by brand name. Accept that answer only if it names every ingredient in the generic name. Send all the other lines again with it. |
| Item code | `code`, only if it is a code in the loaded formulary, together with `text`. Otherwise leave it out. |
| Dose | `dose`, if you like. |
| A default route from your catalogue | Nothing. Send `route` only when the prescriber confirmed it. |
| Frequency, duration, instructions | Nothing. |

From version 1.0.1 an item may also carry `generic_name` and `brand_name` ([separate name fields](#separate-name-fields-generic_name-and-brand_name)). Version 1.0.0 refuses them with error 400.

## Reading the answer

### Top-level fields

| Field | Meaning |
|---|---|
| `alerts` | Interactions graded `contraindicated`, `major` or `moderate`. Worst grade first. |
| `information` | `minor` pairs. Empty unless you set `include_minor`. |
| `minor_withheld` | How many `minor` pairs were left out. |
| `minor_withheld_pairs` | In the next version. Names every `minor` pair left out only because `include_minor` is not set: `line_a`, `line_b`, `mol_a`, `mol_b`, `name_a`, `name_b`, `grade` (`minor`), `alert_id`, and `withheld_by: "include_minor"`. `[]` when `include_minor` is `true`. Its length equals `minor_withheld`. |
| `duplications` | The same ingredient on two lines, and one other case. See [Duplicates](#duplicates). |
| `unresolved` | Lines, or parts of lines, that were **not checked**. A part can carry `detail`: the sentence that says what was missing (`2 of 3 stated strengths`). `text` is always something that was written on the line, never that sentence. |
| `not_medicine` | 7.0.2. Lines that are not a medicine at all (a sunscreen, a shampoo, a brace, a glucometer strip, or a row the client catalogue marks `non_medicine`): `[{line_id, text, kind}]`, `kind` is `non_medicine`, and `basis` says `client_catalogue` or `name_rule`. They are not checked and are never listed in `unresolved`. Present only when there is such a line; absent otherwise, so an answer without one is the same as before. |
| `split_lines` | Only when a line named more than one medicine and was read as several lines. See [One medicine per line](#one-medicine-per-line). Absent otherwise. |
| `no_interaction_data` | Drugs the service knows but has no interaction rows for. **Not checked.** |
| `suppressed_pairs` | Pairs seen but not alerted, each with a reason. **For a pharmacist. Never show them as "no interaction".** |
| `suppressed` | Counts of the pairs not alerted. `same_line` counts pairs inside one combination product; these are only counted. |
| `pairs_checked` | How many drug pairs were looked at. |
| `resolved` | What the service made of each line, in your order. |
| `refuted` | The table's review flag. `false` means the table file records no passed review: do not use it for live prescribing. See [TABLE.md](TABLE.md#what-refuted-means). |
| `advisories` | Reserved. Always `[]`. |
| `client_ref` | Yours, sent back. Present only if you sent it. |
| `timing_ms` | Time the service took, in thousandths of a second. |

New fields may appear in later versions. **Ignore fields you do not know.**

**A pair with no row shows nothing.** When two drugs both have table rows, but the table has no row for the two together (for example salbutamol and warfarin), the answer holds no alert and no information for that pair. This is not a statement that the pair is safe: it means the table holds nothing about it, so do not read the silence as "no interaction".

### Alert fields

**Show the prescriber the grade, the drug names, the `action` and the `action_text`.**

| Field | Meaning |
|---|---|
| `grade` | `contraindicated`, `major` or `moderate` (`minor` only inside `information`). |
| `name_a`, `name_b`, `mol_a`, `mol_b` | The two ingredients: names and number ids. |
| `line_a`, `line_b` | Your two lines. |
| `action` | The kind of action. See [Actions](#actions). |
| `action_text` | The sentence for the prescriber. May be empty. Show it as written. |
| `action_missing` | `true` when a contraindicated pair has no action. No pair in table v1.1.4b does this, but handle it. |
| `id` | `"<mol_a>-<mol_b>"`, smaller number first. Same drugs, same id, whatever the lines. |
| `alert_id` | An id of what the alert says. Store it and compare it; do not take it apart. See below. |
| `signed` | `true` when a physician signed this pair. `false` does not make the alert weaker. |
| `form_known` | `false` when the service could not tell the form of both lines. |
| `form_note` | A note about the form, or `null`. Show it to the pharmacist. |
| `form_condition` | Empty, or a limit on which forms the pair applies to. See [TABLE.md](TABLE.md#local-forms-rule). |
| `review_v` | `true` when a doubt between two grades was settled by taking the more serious one. |
| `mechanism` | A short explanation. Often empty. |
| `grade_basis`, `text_basis`, `evidence`, `rule_ids`, `policy_id` | Audit codes for pharmacists and support staff. Log them. Do not put them on the prescriber's screen. |

### Provenance fields

Every entry of `alerts`, `information`, `ungraded_pairs` and `suppressed_pairs` carries these. A value the table does not hold is `null`; the field is never left out.

| Field | Meaning |
|---|---|
| `text_basis` | Where the action text came from. `model_drafted`: written by an AI model, not copied from a source. `source`: from a source. `clinician_signed`: signed. `generic`: the standard sentence. `none`: no text. `table`: on an alert, the table does not say. `class_rule`: a class-fallback alert (no pair row; see docs/GRADING.md). |
| `severity_basis`, `evidence_strength` | How the severity was reached and how strong the evidence is. |
| `source`, `source_edition`, `source_maintained` | The source of the row, its edition, and whether it is still maintained. `null` means the table does not say. |
| `evidence_verified` | `true`, `false` or `null`. |
| `condition_evaluated`, `condition_text` | `null` unless the table row has a route or dose condition. `false`: the condition could not be checked, so the warning is conditional; show `condition_text`. An entry of `ungraded_pairs` with `state` `flagged_ungraded` is a pair whose condition is not met: no grade, not a statement of safety. The dose is read only from `dose`, as one amount per intake in `mg` or `g`. |
| `route_dependence` | Text on grades that differ by route. |
| `source_product_id` | The source product of the row. |
| `qt_category_a`, `qt_category_b` | QT risk category of `mol_a` and of `mol_b`. |
| `conflicting_assessment` | Another source's assessment, beside ours: `external_source`, `external_edition`, `external_tier` (the source's own words), `external_grade`, `source_maintained`, and any other keys the table holds. **`grade` is ours and is never replaced by it.** |
| `table_fields` | Every other column of the table row, as text (`null` when blank). A column added to a later table appears here. These are audit values: `prior_action` and `prior_action_text` are superseded, and `inherited_grade`, `signed_grade` and `source_level` are not the grade of this entry. |
| `merged_rows` | Only beside `merged_ids`: the other rows folded into this alert, each with its own grade and provenance. |

No AI model name is sent: in a stored value it is replaced by `model`. See [Provenance vocabulary](#provenance-vocabulary).

### Provenance vocabulary

No answer carries a file path or one of our internal identifiers. In interaction records (and in their `table_fields` and `merged_rows`) they are replaced by the words below. `ref-` followed by 10 hex characters is an opaque id: the same internal identifier always gives the same ref, so you can group and compare by it. Do not take it apart. Quote a ref to us and we can look it up. The words say where a value came from; `signed` still says whether a physician signed the pair.

| `grade_basis` | Meaning | Stored as (kind) |
|---|---|---|
| `source_stated` | A source states the grade. | source stated |
| `regulator_source` | A regulator's source states it. | regulator, national register |
| `label_statement` | A product label states it. | label |
| `inherited_label_statement` | Carried over from a label statement. | inherited label |
| `inherited_ungraded` | Carried over, no grade. | inherited |
| `class_rule` | A rule on drug classes. | class rule |
| `clinician_signed_rule` | A class rule a clinician signed. | signed rule |
| `class_peer` | Taken from other members of the class. | class peers |
| `class_imputation` | Imputed from the class. | imputed |
| `derived_rule` | Derived by rule from another list. | derived |
| `clinician_ruling` | A clinician decided it. | signature, ruling |
| `clinician_policy` | A clinician-signed policy. | signed policy |
| `model_assessment` | Assessed by an AI model, not accepted by a clinician. | model grade |
| `second_review` | Changed on second review. | review pass |
| `evidence_panel` | Evidence panel, quotes verified; not accepted by a clinician. | evidence panel |
| `catalogue_add_capped` | 7.0.3 fix 17: the grade was contraindicated, but one molecule of the pair is on its line only because a low client-catalogue row (`client_catalogue_add`) or a table brand read for a uid (`brand_uid_add`) added it; such a molecule never gives contraindicated by itself, it is shown as major. | capped catalogue add |
| `other_basis` | Anything else. | |

`grade_basis_ref` is a ref for the exact stored spelling, or `null` when the word says it all. `text_basis` uses `clinician_signed` for text a clinician signed.

| Field | Public form |
|---|---|
| `rule_ids`, `table_fields.source_rule` | `class_rule:ref-…`; a national register entry is `regulator_source:` and its wording. |
| `policy_id` | `clinician_policy:ref-…` |
| `table_fields.source_layer` | `base_table`, `base_table_pending_review`, `class_rule`, `label_statement`, `label_statement_and_class_rule`, `reference_list`, `regulator_source`, or `other_provenance:ref-…`. |
| `table_fields.evidence_quote_source` | A source label, never a location: `regulator_source:ANSM Thesaurus p.N` or `label_statement:ref-…`. Several are joined by ` \|\| `, in the order of the quotes. |
| `route_dependence`, `statement` | Text; an internal ruling number reads `clinician_ruling`. |

| `evidence` entry | Meaning |
|---|---|
| `label:<hex>`, `ddinter:<grade>`, `onemg:<grade>`, `drugbank:<n>rows`, `crediblemeds:<category>`, `fest:<section>` | Public sources, as stored. |
| `ansm:<grade> (<tier>)`, `ansm:p.…` | ANSM thesaurus, its own wording; a `/` is written ` \| ` or `per`. |
| `regulator_source:…` | Another regulator's grade or page. |
| `label_statement:ref-…` | A product label or its address. |
| `flag:…`, `scope:…`, `section:…`, `sections:…`, `class:…` | Descriptive tags, as stored. |
| `class_peers:<n> of <m>`, `same_substance:<a> and <b>` | Class agreement; two ids of one substance. |
| `class_rule:ref-…`, `inherited_statement:ref-…`, `grade_floor:ref-…` | A rule that applied. |
| `clinician_ruling:ref-…` | A clinician ruling or signature. |
| `model_assessment:ref-…` | An AI model pass. |
| `editorial_record:ref-…` | An internal change record. It is not a clinician ruling. |
| `source_set:ref-…`, `second_review:ref-…`, `other_provenance:ref-…` | A set of sources; a review pass; anything else. |

Two ANSM quotes that have not been verified are sent empty (`table_fields.evidence_quote` is `null`, `evidence_verified` is `false`): calcium with strontium, and sorbitol with calcium polystyrene sulfonate. `evidence_verified: true` with an empty quote is possible: the source names both drugs, and there is no quotable English sentence.

**Caps.** Two rules show an interaction as `minor` although the table grades it higher; the record then carries `cap`
(`rule`, `grade_before`, `action_before`, `action_text_before`, and `risk` for the first), also in
`minor_withheld_pairs`. `topical`: one line is only a gel, cream, ointment, spray, lotion, patch, eye, ear or nose
drop or mouthwash (see the exceptions below), and the risk is a whole-body one (two NSAIDs, bleeding with an antithrombotic, QT, serotonin,
potassium, kidney): `action` `none`, `action_text` "note: topical, low systemic exposure". Pairs held by a local-form
exception rule keep their grade. `absorption`: listed pairs that interact only in the gut: `action`
`separate_timing`, `action_text` "separate doses by 2 h", followed by the table's own interval where it has one.

**Which lines are local for the cap.** A line written in one of those forms is local, whatever its co-ingredients are
(an oil or base with a laxative or mineral code changes nothing). Swallowed, under-the-tongue, buccal, inhaled and
injected products are not. **A product made to act on the whole body through the skin is not local**, decided by its
active drug: fentanyl, buprenorphine, nicotine, estradiol, testosterone, rivastigmine, rotigotine, clonidine, glyceryl
trinitrate, scopolamine or granisetron as a patch, gel, cream, ointment, lotion or spray; likewise selegiline,
methylphenidate, oxybutynin, ethinyl estradiol, norethindrone and norelgestromin. A nasal spray or drop of sumatriptan,
zolmitriptan, midazolam, tapentadol, desmopressin, calcitonin, ketamine, esketamine, butorphanol or oxytocin is not
local either. Alerts on such lines keep the table's grade.

**How `alert_id` is made.** It is `a2-` plus the first 16 characters of the SHA-256 (a standard fingerprint) of this JSON list: `[2, mol_a, mol_b, grade, action, action_text, form_condition, form_known_a, local_kind_a, form_known_b, local_kind_b]`; where `condition_evaluated` is not `null`, its value (`true` or `false`) is added as a last entry, so the checked and the unchecked warning have different ids. The list is written with no spaces, in UTF-8. The four `form_known` and `local_kind` values come from the `resolved` entries of `line_a` and `line_b`. The id changes when the advice changes, or when what is known about either line's form changes. A new table that leaves the advice unchanged keeps it. To remember that a prescriber acknowledged an alert, store `alert_id` with `line_a` and `line_b`.

### resolved

Print what the service made of the second line of the first request:

```bash
python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["resolved"][1], sort_keys=True))' "$HOME/ddi-guide/answer.json"
```

```text
{"form": "tablet", "form_known": true, "form_source": "line_word", "ingredients": [{"has_pairs": true, "match": "exact_alias", "mol_id": 69, "mol_status": "anchored_rxnorm", "name": "aspirin"}], "input": "Tab Aspirin 75mg", "item_status": null, "line_id": "rx2", "local_kind": null, "route": "oral", "start": null, "status": "resolved", "stop": null, "unresolved_reason": null}
```

| Field | Meaning |
|---|---|
| `status` | `resolved` or `unresolved`. This is the service's flag, not your `status`. |
| `ingredients` | One entry for each active ingredient found. |
| `ingredients[].match` | How it was found: `formulary_code`, `exact_alias` (a known name), `brand`, `confirmed_fix`, `interaction_link`, `combination`, `token_longest` (the longest known name inside the text), `spelling_assumed` (a name one letter off, see `spelling_assumed` below) or `fuzzy` (a corrected spelling) or, from 7.0.2, `client_catalogue` (the ingredient came from the client catalogue map). On `fuzzy`, show what was read and ask the prescriber to confirm. Until then, treat the line as unchecked. |
| `ingredients[].has_pairs` | `false` means the table has no rows for this ingredient. |
| `ingredients[].mol_status` | An audit label for the name. |
| `form`, `route` | What the service used. |
| `form_source` | Where the form came from: `formulary_code`, `formulary_exact` (the whole text is a formulary item), `request` (you sent it), `line_word` (a word such as "Tab") or `none`. |
| `form_known`, `local_kind` | Whether the form is known, and for a local product its kind: `skin`, `eye`, `ear`, `nose`, `mouth_throat`, `vaginal` or `wound`. |
| `item_status`, `start`, `stop` | What you sent, unchanged. |
| `unresolved_reason` | Why a line was not read. |
| `candidates` | On some `ambiguous` lines: the possible readings, each a list of ingredient names. **For display only.** |
| `candidate_sets`, `sources_disagree`, `resolved_by`, `code_unknown` | In the next version (v1.0.1). See [Next version](#in-the-next-version-v101). `candidate_sets` is on every unresolved line; the others only when they apply. |
| `suggestions` | On some unchecked lines: names you might have meant. **For display only.** |

## Grades and what your system should do

| Grade | Meaning | What your system should do |
|---|---|---|
| `contraindicated` | Should not be given together. | **Hard stop.** The doctor types a reason to continue. Store it with the prescription. |
| `major` | Serious. Needs action or close watching. | **Pop-up** the doctor must acknowledge before signing. |
| `moderate` | Real, but usually manageable. | **Notice that does not interrupt.** Do not block. |
| `minor` | Low importance. | **Hidden** unless asked for. |

These four behaviours are the clinical decision of the first deploying hospital's clinical lead (3 Dec 2026).

### Minor

`minor` pairs never appear in `alerts`. Ask for them with `include_minor`. Without it, `minor_withheld` counts them and `minor_withheld_pairs` names each one with its lines and grade, so a default request still shows which pairs have a record. This command prints the two parts of the answer without it, then with it:

```bash
for opt in false true; do
  curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
    -d '{"items":[{"text":"Tab Mercaptopurine 50mg"},{"text":"Tab Ciprofloxacin 500mg"}],"options":{"include_minor":'$opt'}}' \
    "$DDI_URL/v1/check" |
  python3 -c 'import json,sys; a=json.load(sys.stdin); print("alerts", len(a["alerts"]), "information", [x["grade"] for x in a["information"]], "minor_withheld", a["minor_withheld"])'
done
```

```text
alerts 0 information [] minor_withheld 1
alerts 0 information ['minor'] minor_withheld 0
```

## Actions

| `action` | Meaning for the prescriber |
|---|---|
| `avoid` | Do not give together, or only as the text allows. |
| `change_dose` | Change the dose of one drug. |
| `cap_dose` | Do not go above a stated dose of one drug. |
| `separate_timing` | Give the drugs at different times. |
| `monitor` | Give, and watch the patient or a blood test. |
| `review` | No specific action is recorded. A pharmacist should review. |
| `none` or empty | No action recorded (moderate and minor only). |
| `null` | A contraindicated pair with no action. `action_missing` is `true`. Say that a pharmacist must review. **Never say "no action needed".** |

Most `major` pairs in table v1.1.4b have `action: "review"` and the same sentence: "Major interaction. Review before prescribing together." They are still real major interactions.

A strongest-grade example:

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Domperidone 10mg"},{"text":"Tab Clarithromycin 500mg"}]}' \
  "$DDI_URL/v1/check" |
python3 -c 'import json,sys
for x in json.load(sys.stdin)["alerts"]: print(x["grade"], x["name_a"], "+", x["name_b"], "|", x["action"], "|", x["action_text"], "| signed", x["signed"])'
```

```text
contraindicated clarithromycin + domperidone | avoid | Avoid the combination; choose an alternative | signed True
```

## Duplicates

Each entry in `duplications` names its lines in `line_ids`.

| Entry | Meaning | What to show |
|---|---|---|
| `level: "warning"` | The same ingredient on two or more systemic lines. | A duplicate-therapy warning. |
| `level: "info"`, no `kind` | The same ingredient, where at least one line is local. | A quiet note at most. |
| `level: "warning"`, `kind: "duplicate_therapy"` | Two different medicines of one therapy (pantoprazole with esomeprazole). `mol_ids` lists both. Any interaction alert for the pair is a separate finding. | A duplicate-therapy warning. |
| `level: "info"`, `kind: "same_class_topical"` | A systemic anti-inflammatory painkiller (NSAID) and a different NSAID on the skin. `mol_ids` lists both. | The `message`, as a quiet notice. |

## Unchecked lines: what your system must show

**An unchecked line was not compared with anything.** This command sends four such lines:

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab"},{"text":"Biphasic Isophane Insulin"},{"text":"Papain"},{"text":"Ecosprn 75"}]}' \
  "$DDI_URL/v1/check" |
python3 -c 'import json,sys
a=json.load(sys.stdin)
for u in a["unresolved"]: print("unresolved:", u["line_id"], repr(u["text"]), u["reason"])
for n in a["no_interaction_data"]: print("no_interaction_data:", n["line_id"], n["name"], "-", n["reason"])
for r in a["resolved"]:
    if r.get("suggestions"): print("suggestions:", r["line_id"], r["suggestions"])
print("alerts:", len(a["alerts"]), "pairs checked:", a["pairs_checked"])'
```

```text
unresolved: L0 'Tab' empty
unresolved: L1 'Biphasic Isophane Insulin' name_only_no_pairs
unresolved: L3 'Ecosprn 75' no_match
no_interaction_data: L2 papain - no table rows
suggestions: L3 ['ecosprin 75 tablet']
alerts: 0 pairs checked: 0
```

| `reason` | Meaning |
|---|---|
| `no_match` | The name is not known. In the next version (v1.0.1), spelling suggestions, if any, are in `did_you_mean`. |
| `empty` | Nothing usable on the line. |
| `non_drug` | A known item that is not a drug, such as a dressing. |
| `ambiguous` | The name fits more than one drug. The service does not guess. |
| `ambiguous_product` | Products of this brand name hold different ingredients and none has the written strength. Nothing is picked; the sets are in `candidate_sets`. From 7.0.2 it is also the answer when the brand reads but a variant word on the line (`Plus`, `D`, `M`, `XT`, `LS`) may add an ingredient the plain brand does not have, or the line states a form (`Gargle`, `Lozenge`) that no product of the brand has. The plain brand is not read in its place. |
| `read_error` | The service failed to read this line. It is not checked; the other lines are. |
| `brand_without_ingredients` | A known brand with no listed ingredients. |
| `name_only_no_pairs` | A known name with no interaction rows. |
| `combination_component_unresolved` | A combination product whose parts could not all be read. |
| `more than one medicine on one line; send one medicine per line` | A part of a line that names several medicines could not be read. Always `part_of_line`. See [One medicine per line](#one-medicine-per-line). |
| `which <class>? name the product` | The line is only a class word: `insulin`, `statin`, `antibiotic` and the like (for example `which insulin? name the product`). No medicine is guessed. Send the product. |
| `not_checkable_component` | One part of a combination could not be checked. |
| `sources_disagree` | In the next version (v1.0.1): the code and a name sent with it point to different drugs. Neither is checked. |
| `not_in_every_product` | In the next version (v1.0.1): an ingredient that only some of the products this name could mean contain; pairs with it were not checked. Always `part_of_line`. |
| `strength_without_ingredient` | The line, or the full name of the product, states more strengths than ingredients were read. Always `part_of_line`. |
| `combination_name_ingredient_missing` | The product name promises more ingredients (`Trio`) than were read. Always `part_of_line`. |
| `variant_ingredient_not_recorded` | A variant name (such as `D`) holds nothing the plain brand does not: what it adds is not recorded. Always `part_of_line`. |

### One medicine per line

Send one medicine on each line. If a free-text line (`text` with no `code` and no name field) names two or more medicines joined by `,`, `+`, `;`, `&`, ` and ` or ` with `, the service reads it as separate lines, so a pair between them is checked. The `/` is not a separator (`sacubitril/valsartan` is one product).

- The line is split when every part that names something resolves to a different medicine, and the whole line is not a known combination product (a formulary item, a brand or a catalog entry that holds exactly those ingredients, for example `amoxicillin + clavulanic acid`, `losartan + hydrochlorothiazide`, `paracetamol and caffeine`). Those stay one product, as before. A part that holds no name (a strength, `1 tab`, `twice daily`) is not a medicine. A line with only one medicine in it is not split. A product listing is not split either: a line with a `|`, a line that names a form (`Capsule`, `Spray`, `Lotion`) on a part that does not resolve, and `<Product> Capsule with a, b & c`.
- Each part gets the line's `line_id` with a suffix: `L3` becomes `L3.1`, `L3.2`. Each appears in `resolved` with `"split_from": "L3"`. A dose written on the line is not given to any part.
- The answer says so, in `split_lines` (absent when nothing was split): one entry per split line, `{"line_id": "L3", "text": "<the line>", "parts": [{"line_id": "L3.1", "text": "..."}, ...], "note": "..."}`. With the V6 option the same note is in `v6.notes`.
- A part that does not resolve is never dropped. It is listed in `unresolved` with its suffixed `line_id`, `"reason": "more than one medicine on one line; send one medicine per line"` and `"part_of_line": true`; the parts that do resolve are still checked. A line where only one part resolves is not split: it is read and listed as before.

A partly checked line appears in `resolved` for the parts read, and in `unresolved` with `"part_of_line": true` for each part not read. Show it as "Not fully checked".

In the next version (v1.0.1), when the products a brand or formulary item name could mean share only some ingredients, only the shared ones are checked: each other ingredient is listed in `unresolved` with `"reason": "not_in_every_product"` and `"part_of_line": true`, and the line in `resolved` carries `"partly_checked": true` (absent otherwise).

A known brand is read when the written strength matches none of its products, as long as those products of the same form hold the same ingredients; the line in `resolved` carries `"strength_not_matched": true` (absent otherwise). When they hold different ingredients the line is not checked: `ambiguous_product`. The nearest strength is never picked. Where the brand is held only in a closely related form (tablet and capsule, spray and drops) with one composition, the line carries `"form_not_matched": true`. `not_in_every_product` is also listed when another record of the same product name and form holds an ingredient the read one lacks. A line that was could-not-check between candidates stays so unless it writes a strength and names the form (or writes a strength with its unit that a product of the name has); one number never turns an ingredient that only some candidates hold into a checked one.

Show every unchecked line with a notice that does not interrupt, for example "Not checked for interactions: Ecosprn 75". The prescription can be submitted. Store that the line was unchecked. This differs from a service that does not answer at all: see [Errors](#errors).

## Local products: eye drops, creams, gels

The service sets a pair aside for a local line **only when both are true**:

1. It **knows** the product is local: from a formulary code or exact formulary item, from a `form` or `route` you sent, or from a clear word such as "eye drops", "cream" or "ointment".
2. **Every ingredient** of the product acts locally.

Otherwise the alert stays. The word "gel" on a generic name is not enough, with one exception: a generic NSAID name with the word gel (diclofenac, ketoprofen, piroxicam, aceclofenac, ibuprofen, naproxen) is read as a skin product, as the same name with "cream" is. A brand read as a skin product is described under "Skin products" below. Some local products keep their alert on purpose, such as timolol eye drops with verapamil.

This command shows the three cases:

```bash
for second in "Diclofenac ointment" "Diclofenac gel"; do
  curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
    -d '{"items":[{"text":"Tab Aspirin 75"},{"text":"'"$second"'"}]}' "$DDI_URL/v1/check" |
  python3 -c 'import json,sys
a=json.load(sys.stdin); print(sys.argv[1], "| alerts:", [(x["grade"], x["form_known"]) for x in a["alerts"]], "| set aside:", a["suppressed_pairs"])' "$second"
done
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Eye drops Timolol 0.5%"},{"text":"Tab Verapamil 40mg"}]}' "$DDI_URL/v1/check" |
python3 -c 'import json,sys
for x in json.load(sys.stdin)["alerts"]: print("Timolol eye drops | alerts:", x["grade"], "|", x["form_note"])'
```

```text
Diclofenac ointment | alerts: [] | set aside: [{'grade': 'major', 'line_a': 'L0', 'line_b': 'L1', 'local_kind': 'skin', 'mol_a': 69, 'mol_b': 246, 'reason': 'local_route'}]
Diclofenac gel | alerts: [('major', False)] | set aside: []
Timolol eye drops | alerts: major | local eye form, alert kept by exception 1
```

An entry in `suppressed_pairs` has `mol_a`, `mol_b`, `line_a`, `line_b`, `grade`, `reason` and `local_kind`, and no drug names: take names from your own lines. `reason` is `local_route`, `form_condition_not_met` or `insufficient` (the sources support no grade).

**A wrong `route` hides a real alert.** Here the second line is sent with a false `topical`:

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Aspirin 75"},{"text":"Diclofenac 50mg","route":"topical"}]}' "$DDI_URL/v1/check" |
python3 -c 'import json,sys
a=json.load(sys.stdin); print("alerts:", len(a["alerts"]), "| set aside:", [(s["grade"], s["reason"]) for s in a["suppressed_pairs"]])'
```

```text
alerts: 0 | set aside: [('major', 'local_route')]
```

## In the next version (v1.0.1)

Everything in this section is **in the next version (v1.0.1)**. The released v1.0.0 does not do it.

### Separate name fields: generic_name and brand_name

| Field | Type | Rules |
|---|---|---|
| `generic_name` | string or null | Optional, in the next version (v1.0.1). The ingredient name or names as your system stores them, several joined with `+`. |
| `brand_name` | string or null | Optional, in the next version (v1.0.1). The product name as your system stores it. Text after the first ` \| ` is ignored. |

An item needs at least one of `text`, `code`, `generic_name` and `brand_name`. A request without the two name fields, or with them `null` or blank, sends nothing new. Release 1.0.0 refuses the two fields with 400.

```json
{"line_id": "rx1", "generic_name": "aceclofenac+paracetamol", "brand_name": "<product name>", "route": "oral"}
```

When either name field holds a value:

1. `text` is not read.
2. A `code` the loaded formulary knows is used with the names. A name that points to a drug outside that item is **not checked** (`sources_disagree`, below). The item's own name or generic text is not a disagreement.
3. `generic_name` is read as a `+` list of ingredients. A part that does not resolve is listed in `unresolved` with `"part_of_line": true`.
4. `brand_name` is read as a product name. There is no spelling correction. A brand name that cannot be read beside a generic name that can is listed in `unresolved`.
5. If both names resolve and they differ, **both** sets of ingredients are checked and the line carries `sources_disagree: true`.
6. A `code` the formulary does not know is ignored, and the line's `resolved[]` entry carries `code_unknown: true`.

`resolved_by` in `resolved[]` says what gave the ingredients, for example `code` or `generic_name+brand_name`. `ingredients[].match` can then be `generic_name` or `brand_name`.

### A code and a name that disagree: sources_disagree

In the next version (v1.0.1) a code does not overrule a name. When a line sends a known `code` with a `text`, `generic_name` or `brand_name` that names a drug outside that item, the line is **not checked**: `status: "unresolved"`, `unresolved_reason: "sources_disagree"`, `sources_disagree: true`. Both readings are in `candidate_sets` and `did_you_mean`. Neither is checked. Show the line as not checked and have the prescriber or pharmacist correct the code or the name.

`sources_disagree: true` on a line that **is** resolved means two sources for it list different ingredients (for example `generic_name` and `brand_name`). Show it to the pharmacist.

### did_you_mean and candidate_sets

Every entry of `unresolved` carries `did_you_mean`: at most 5 names the line might have meant, `[]` when there are none. They are the readings the table holds for the line or, when it holds none, spelling suggestions. A combination is one name with its ingredients joined by ` + `. A suggestion may be a product name.

An unresolved entry of `resolved[]` carries `candidate_sets`: at most 5 readings, each `{"mol_ids": [...], "names": [...]}`, `[]` when there are none.

`candidates` is unchanged from v1.0.0: lists of ingredient names, only on some `ambiguous` lines. A client written for v1.0.0 needs no change. Lines sent by `generic_name` or `brand_name` carry only `candidate_sets`. Lines sent as plain `text` may also carry `suggestions` and `candidate_products`.

**A misspelt name is never read as a different drug.** A line that looks like a generic name with a letter missing or two neighbouring letters swapped, and reads as another drug, is not checked: `unresolved_reason: "ambiguous"`, with the near generic names first and the other reading after them in `candidate_sets`; `resolved[]` also carries `near_generic`. The same holds for a line that matches a brand only inexactly and is within two edits of the name of another medicine. A brand name the table holds, written with any strength or form, reads as that brand, and so does a brand the formulary stocks. This also holds for a brand name that is a medicine's name with a letter missing or swapped, when the line writes the whole brand name: the brand is read and checked, and `resolved[]` carries `also_close_to` (`{"names", "mol_ids", "note"}`), for example `also close to danazol` on `Danzol` (ketoconazole). **Show `note` to the prescriber**, beside the reading. The near generic is never checked. A combination line that is not checked may carry `part_suggestions` (`{"text", "suggestions"}` for each component), and its `did_you_mean` lists them.

**Skin products.** A line read through a brand that says liniment, gel, cream, ointment, lotion or spray, and names no other way in, is handled as a skin line: `form: "for external use"`, `route: "topical"`. The local-form rules decide what that means; an alert stays when any ingredient is not a locally acting drug. A form or route you send, swallowed gels, miconazole gel and sprays of other kinds of drug are left as they were.

**Compositions from a public listing.** When a reading relies on a brand whose ingredients were taken from a public product listing, `resolved[]` carries `composition_source` (`{"note", "mol_ids", "ingredients", "urls"}`), and every alert, information, minor-withheld, ungraded or suppressed pair about such a drug carries `composition_note`, a list of `{"line_id", "note", "urls"}`. **Show `note` to the prescriber.**

**A name one letter off is read, and the answer says so.** When a line, or one component of a combination, holds a name of six or more characters that the table does not hold, one edit (a letter missing, added, changed, or two neighbours swapped) from a generic name, and only that one drug fits, the line is **resolved** and checked. `ingredients[].match` is `spelling_assumed` and `resolved[]` carries `spelling_assumed`, a list of `{"typed", "read_as", "mol_id", "note"}`. **Show `note` to the prescriber**, for example `Spelling assumed: 'metformn' was read as 'metformin', one letter off. Check the name.` It is not resolved, only suggested, when the name is two edits off, when two drugs fit, or when a held name of another drug within two edits starts with the same five characters (`coumari`: `coumarin` or `coumadin`). One shape is read although a rival is two edits off: the name of a medicine the formulary gives systemically with its **last letter** dropped, or **one inner vowel** dropped (`colchicin`, `amlodipin`). It is still only suggested when a held name of another drug is also one edit away (`asprin`, `sertralin`). A misspelt brand name or synonym is suggested, not resolved.

**Procaine.** A concentration (mg/ml, %, percent) or the words local, anaesthetic or anaesthesia read the local anaesthetic. Units, IU, lakh, million units, penicillin or PPF read procaine penicillin G. Anything else, including a bare `Procaine` or `Procaine injection`, checks both and sets `sources_disagree`.

**Nothing in `did_you_mean`, `candidate_sets`, `candidates` or `suggestions` is ever checked for interactions.** The service does not choose one. If one is right, the prescriber corrects the line and the order is sent again.

```json
{"did_you_mean": ["clopidogrel"], "line_id": "L0", "reason": "no_match", "text": "Tab Clopidgril 75mg"}
```

A name that could be several drugs, which was `no_match` in some cases before, is `ambiguous` when the service holds candidate sets for it.

### One alert for one pair: merged_ids

Some tables hold one drug under two ids. In the next version (v1.0.1), when the table marks two ids as the same drug (the same preferred name, or each name listed as an alias of the other), the same two lines get **one** alert for that pair: the most serious grade, then a signed one, then one with specific action text. The alert keeps its own `id` and gains `merged_ids`, the sorted list of the ids folded into it. The field is present only when two or more were folded. Table v1.1.4b marks no two ids this way, so you will not see it with that table.

### form_note wording

When the form of a line is unknown, the alert stays and `form_note` says when it applies. In the next version (v1.0.1), for a pair limited to oral, solid oral or intravenous use, the note names the drug whose form is unknown, where the service can tell which one it is:

| `form_condition` | The sentence in `form_note` |
|---|---|
| `oral_only` | `Applies if <drug> is taken by mouth. Ignore if it is an injection or a skin, eye or ear product.` |
| `solid_oral_only` | `Applies if <drug> is taken by mouth as a tablet, capsule or lozenge. Ignore liquids and injections of it; powders and sachets are not decided and the alert stays.` |
| `iv_only` | `Applies if <drug> is given intravenously.` |
| any other case | `Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products.` |

`form_note` may hold other notes before this sentence, separated by `; `. Show it as written; do not match on its wording.

### The unrecognised-name log (operator how-to)

In the next version (v1.0.1) the operator of the service can have it count the drug names it could not read, so that missing names can be added to a later table. It is **off** unless the environment variable `DDI_UNRECOGNISED_LOG` names a file when the service starts. The library and `ddi-check` never write it.

**Plain service:**

```bash
DDI_UNRECOGNISED_LOG="$(pwd)/unrecognised.tsv" scripts/run.sh --table "$T" --keys keys.json --log requests.log --port 18100
```

After a request with an unknown name, allow 5 seconds, then:

```bash
sort -rn unrecognised.tsv | head
```

The file holds a header line, then one row per distinct string, `count<TAB>string`, sorted by string:

```text
# ddi unrecognised names v1: count<TAB>string
3	xyzzy
```

**systemd:** the unit may write only in its state folder. Add this under `[Service]`, then reload and restart (not run while writing this page):

```text
Environment=DDI_UNRECOGNISED_LOG=/var/lib/ddi-checker/unrecognised.tsv
```

**Docker** (not run while writing this page): create a folder `logs` that your user can write, and add to `docker run`:

```text
-e DDI_UNRECOGNISED_LOG=/tmp/ddi-state/unrecognised.tsv -v "$(pwd)/logs":/tmp/ddi-state
```

- **Counted:** for each unresolved line of an answered `/v1/check`, the name that was not read (`text`; or, on a line that sent a name field, `generic_name` and `brand_name`); for a partly checked line, each part not checked; and the `q` of an unresolved `/v1/resolve`. A `code` is never written. Refused requests are not counted.
- **Not in it:** no time, key id, `client_ref`, `line_id`, dose, form, route, `context` or resolved line.
- **Each string is what the client sent as the drug name.** If someone types a patient detail into a drug field, it lands in this file. Treat it as sensitive and do not publish it. It is created with mode 0600.
- A string is cut at 200 characters. At most 50,000 distinct strings are kept; after that only strings already listed are counted.
- The file is rewritten at most every 5 seconds and when the service stops.
- One file per running service. The service refuses to start if it cannot write the file, or if the file exists and is not one of these logs.
- To start the counts again, stop the service, move the file away and start it.

## V7.0: Data Requisite products in /v1/check, start-up files

These parts are optional. With none of the settings below the service answers exactly as 6.0.1 did.

| Environment variable | What it points to | Pin |
|---|---|---|
| `DDI_DR_PACK` | the Data Requisite (DR) pack, `ddi-drdata-<period>-<hash8>.ddipack` (1.79 GB) | `DDI_DR_CONTENT_SHA256` (required unless `--no-pin-i-know`) |
| `DDI_DR_CONSTITUENTS` | `dr_constituents.sqlite`: each DR product with its constituents (molecule, supplement substance, homeopathic remedy, herb, excipient ...) | `DDI_DR_CONSTITUENTS_SHA256` |
| `DDI_DR_OVERLAY` | `ddi-droverlay-<period>-<hash8>.ddipack`: where Data Requisite and the table disagree, 875 new pairs, 376 raises moderate/minor to major (never lowers a grade, never touches a signed pair, never contraindicated); an alert it changed carries `dr_overlay` and `grade_basis` `dr_raised` or `dr_single_source` | `DDI_DR_OVERLAY_CONTENT_SHA256` (required with the overlay; it refuses another table) |
| `DDI_DR_INDEX` | `ddi-drindex-<hash8>.sqlite`: the pre-built search state, built when the DR pack is built | `DDI_DR_INDEX_SHA256` (file sha256) |

Without the index file the service still starts: it builds the search state in memory (about 75 s extra). An index that was built from another DR pack or other checker packs is refused with a line on stderr, never used.

### A line that names a DR product
A line whose text is exactly a DR product name (spelling, case, spacing and strength words are normalised; two different compositions under one name are never guessed between) is read as that product's constituents. Table molecules become the engine line; supplement, herb and remedy constituents are read by the V5 layer. The base reading of a line is never dropped: a name the checker already read as a brand keeps its molecules and DR's are added; a name read as a plain generic is left alone.
The answer carries `dr_lines` (product id and name, source "Data Requisite Oct 2026", every constituent with kind, target, amount, potency, match method, confidence, the raw DR text and what was done with it) and `no_interaction_data` entries "ingredient not assessed for interactions: <name>" for each constituent no layer holds facts for. That is a gap, not an all-clear. A homeopathic product above X3 / C1 (not mother tincture Q) gets "no pharmacological interaction expected".
Classical formulations (Triphala, Trikatu and others) are expanded into their herbs from AYUSH round 2.

### did_you_mean
Unchanged from 6.0.1: see "did_you_mean and candidate_sets" above. V7 adds no fuzzy name search; a line that matches nothing exactly gets only the resolver's own candidates. A suggestion is never substituted and never checked.

### Start-up
Start-up time is dominated by checks that were already there (table pin recompute, V5 warm-up). The DR pack adds about 12 s on t4 with the index file and about 90 s without it.

## V7.0.2: reading every line the EMR can send

Whatever text or code the EMR sends for a medicine line, the checker reads it, or says plainly that the line is not a medicine. No grade is changed by these rules. With no client catalogue file the answers differ from 7.0.1 only where this section says.

### Client catalogue map (optional)

| Environment variable | What it points to | Pin |
|---|---|---|
| `DDI_CLIENT_CATALOGUE` (or `--client-catalogue`) | a tab-separated file with the header `key_type key kind ingredients form route source evidence confidence` | `DDI_CLIENT_CATALOGUE_SHA256` (or `--client-catalogue-expect-sha256`): the sha256 of the file. Required unless `--no-pin-i-know`; a wrong pin refuses to start. |

`key_type` is `code` or `text`. `kind` is `medicine`, `supplement`, `vaccine` or `non_medicine`. `ingredients` are names joined by ` + `, spelled as the table or Data Requisite spell them. `confidence` is `high` or `low`; an empty `confidence` is read as `low`. A `non_medicine` row of low confidence never hides a line: the line falls through to the normal tiers (its own generic or brand is read if it reads) and carries `client_catalogue_low_confidence: true`; if nothing reads it stays in `unresolved`.

For each line the service looks up, in this order: (1) a `code` row whose key equals the line's `code` (or `uid`, `drug_code`, which the API accepts only with `options.v6: true`; the placeholders `other_medicine` and `other_kx_medicine` are never keys); (2) a `text` row whose key equals the line's text (or `brand_name`) after it is lower-cased, its spaces are collapsed and a trailing pack size (`10s`, `(1 * 10)`, `55gm`) is removed (a number followed by `mg`, `g`, `mcg`, `ml`, `iu` or `%` is a strength and is never removed). **From fix 6 the checker reads first and the row only adds** (the row's ingredients are read exactly as typed ingredient names are): (a) the checker read the line: every ingredient it read stays; a `high` row adds the real substances the checker did not list (never an excipient, flavour, fruit extract, water, aloe, base, fragrance or colour; one substance under two spellings counts once); an added ingredient has `ingredients[].match` `client_catalogue_add` and the line has `client_catalogue_add: true` and `client_catalogue.added`; if a row ingredient is not a checker substance the line is `partly_checked`; a `low` row adds nothing (a loosely read line only carries `client_catalogue_low_confidence` and `client_catalogue.applied: false`); (b) the checker read nothing: a `high` row is read (`match` `client_catalogue`, `resolved_by` says so); a `low` row is read too, but the line is `partly_checked` (an `unresolved` part of reason `client_catalogue_low_confidence`) and carries `client_catalogue_low_confidence: true`; show it as a reading to confirm; a `non_medicine` row puts the line in `not_medicine` only in this case. A row whose ingredients cannot be read is ignored. A line the map names is split exactly as without the map. `GET /v1/version` shows the file name, its `content_sha256` and the number of rows when a map is loaded.

### Lines that are not a medicine

A line on which no ingredient was read, and that is plainly a cosmetic or a device, is listed in `not_medicine`: sunscreen, moisturiser, cleanser, shampoo, conditioner, face or body wash, soap, toner, a serum for skin or hair; a brace, support, stocking, belt, glucometer or test strip, thermometer, lancet. The rules are narrow on purpose: a line that reads as a medicine, even one named like a soap, stays a medicine.

### Stem retry

A line that is `no_match` is retried on its stem before it is given up: pack sizes (`10s`, `(1 * 10)`, `10ml`, `55gm`), form words (`tab`, `cap`, `captab`, `syp`, `susp`, `inj`, `gel`, `cream`, `oint`, `pow`, `drops`, `sachet`, `spray`, `lotion`, `gargle`, `lozenges`), descriptors (`antacid`, `antigas`, `pain relief`, `chewable`, `sugar free`, and `activ` or `active` only when the line without it is a known brand) and flavours (`orange`, `mint`, `lemon`, `strawberry`, `mango`, `pineapple`, `cola`) are taken off, and the brand is looked up again (first with its form word, then without). The form word stays the line's form, so the local-form rules and the form match still use it. The answer says what was done in `resolved[].stem_retry` (`read_as`, `dropped`). A variant word is tried with the name first; it is taken off only when it is `Forte`, `CR`, `SR`, `OD` or `MR` (they add no ingredient) and the plain brand holds one composition. `Plus`, `D`, `M`, `XT` and `LS` may add an ingredient, so a line that reads only without them is `ambiguous_product`. A form word that no product of the brand has (a `Gargle` of a syrup brand) is `ambiguous_product` too. A long title whose first words are a brand that reads (`Shelcal 500 Calcium+Vitamin D3 Tablet`) and whose other words only describe that brand is read as the brand, not split.

A flavour word is never an ingredient: `Limcee Chewable Tablet Orange` is ascorbic acid, not ascorbic acid and orange allergenic extract.

### Titles with a "|"

A product title from a shop (`Triclenz Hair Cleanser | Sulphate Free`) is one line, never split. The text before the first `|` is read first; the whole title is read only when that head does not read (it can be a Data Requisite product name), so the whole title never drops an ingredient the head reads. A line is a list of medicines, not a title, when any text after a `|` reads as a medicine by the full line pipeline (the resolver, the Data Requisite lookup, the stem retry, the brand-prefix rule, or one part of the text split as a list): `Warfarin 5 | Aspirin 75`, `Doxycycline 100 | Digene Antacid Antigas Gel`. Such a line is split and read as before.

### Iron salts

Every oral iron salt (ferrous fumarate, gluconate, ascorbate, bisglycinate; ferric pyrophosphate; carbonyl iron; iron protein succinylate; heme iron polypeptide; polysaccharide iron complex) takes the table rows of `iron` for every partner where it has none of its own: the same rows, the same grade and the same display cap as `iron` (a pair that is shown at most as minor for `iron` is shown at most as minor for the heir). Ferrous sulfate is not a source. An own row is kept. The alert carries `inherited_from: "iron"` and the `form_note` says so. `Iron polymaltose complex` and `ferric hydroxide polymaltose` are read as `iron`.

7.0.3 fix 16: zinc salts (acetate, sulfate, gluconate, citrate, picolinate, aspartate, glycinate, carbonate) take the table rows of `zinc` the same way (`inherited_from: "zinc"`, shown at most major, never above the parent row); zinc oxide, chloride and pyrithione do not. `levonorgestrel` takes the rows of `norgestrel` where it has none (`inherited_from: "norgestrel"`).


### A uid the formulary does not know, and words that are not brands (7.0.3)
A `code` (or `uid`) that the formulary does not hold is no code: the line is read as its text alone (Data Requisite product, brand fixes, line split), and a client catalogue row only adds to it. A line sent with a uid therefore never reads less than the same text sent without it. Food and herb words that are also a brand stem (tulsi, cumin, corn, mace, lime, lemon, lavender, dill, cherry, melon, papad, rasam, palm, reed, beet; `resolver/data/word_not_brand.tsv`) read as nothing; the brand written whole ("Cumin 200 Tablet") still reads.

### Names read as another molecule (7.0.3)
A name the table holds as a second spelling of a molecule that has the pair rows reads as that molecule: vitamin K2 and vitamin MK7 (menaquinone 7) as vitamin K, vitamin B6 as pyridoxine, fish oil(s) as omega-3 fatty acids, D-biotin as biotin, Korean ginseng root extract as ginseng preparation; also folate (folic acid), lactobacillus sporogenes (Bacillus coagulans), soya isoflavone (soy isoflavones), clover and red clover (Trifolium pratense), milk thistle (silymarin), isabgol husk (ispaghula husk). A strength written after a name ("sodium chloride ip 0 65 w v") is dropped. No table row is added or changed (`resolver/data/mol_redirect.tsv`, `alias_extra.tsv`).

**Dose-form words after a medicine name (7.0.5).** A line that names a medicine and then a form word the first reading does not know is read on its stem (`stem_retry.dropped` lists the words taken off; the same guards as before apply, and a line that reads today is never changed). The words, and the `form` the line is given: `patch`, `patches`, `plaster`, `transdermal`, `transdermal patch`, `transdermal system`, `therapeutic system`, `TTS` give `patch`; `suppository`, `supp` give `suppository`; `respule`, `nebule`, `neb`, `nebulisation`, `nebulizer solution`, `rotacap`, `respicap`, `transcap`, `DPI`, `MDI` give `inhaler` (read as inhaled); `PFS`, `pre-filled syringe`, `prefilled pen`, `pen`, `penfill`, `flexpen`, `kwikpen`, `solostar`, `cartridge`, `cart`, `syringe`, `implant`, `depot` give `injection`; `S/L` gives `sublingual`; `N/S` gives `nasal spray`. `gum`, `chewing gum`, `film`, `oral film`, `enema`, `pessary` are taken off and give no form. The form then goes through the policy that exists for the `form` field: transdermal medicines that act on the whole body (fentanyl, buprenorphine, rivastigmine, nitroglycerin, estradiol, nicotine, scopolamine and the others in the grading policy) keep their alerts, and a local patch (diclofenac, ketoprofen, lidocaine, capsaicin, methyl salicylate) stays capped. `TDS` is three times a day, never a form. Instruction words (`HS`, `OD` after a strength, `BD`, `QID`, `SOS`, `stat`, `PRN`, `for 5 days`, `x 5 days`, `once a day`, `at night`, `after food`, `1-0-1`) are taken off in the same second try. A bare form or instruction word is never read as a medicine, and a brand no source knows stays unread.

### brand_conflict: a line whose sources disagree about the medicine (7.0.3, widened in 7.0.5)
A line's `resolved[]` entry (and the `/v1/resolve` answer) carries `brand_conflict` when any source names a different active medicine from the one the checker read for that line. Information only: it never changes a reading, an alert, a grade, a status, a pair or an unresolved entry, and it is absent when every source agrees, so every other answer is unchanged. The checker reports the disagreement; it does not decide it. Show it to the prescriber, who knows which product was meant.

The sources that are looked at, and carried in `sources`:
- `client_catalogue`: the row of the loaded client catalogue for the line's code or text (any confidence; a row that says the item is not a medicine is skipped).
- `dr_product`: the Data Requisite product the text names.
- `dr_brand_family`: used only when no single Data Requisite product was found. The Data Requisite products that carry the same brand words as the line (products of the line's own form first). If any of them agrees with the reading the family agrees; otherwise the closest one is shown, with `n_products`.
- `request_generic`, `request_brand`, `request_text`: each name field you sent, read on its own. When only `text` is sent there is no such source.

A source disagrees when it does not list a molecule the checker read (`disputed`), or lists a known active molecule the checker did not read (`not_read`). Two names that are the same active (a vitamin D form, a B12 form, an iron or calcium salt, omeprazole and esomeprazole) are not a disagreement. Excipients, flavours and bases are ignored, except that a source made only of excipients still counts as a source that lists nothing else. One disagreeing source is enough, even when others agree.

Keys:
- `brand`: the brand words of the line. `table_reading`: the medicines the checker read. `dr_composition`: what Data Requisite lists for the line (empty when Data Requisite is not among the sources). `reading_used`: `"dr"` when every medicine read came from the Data Requisite record, else `"table"`. `note`: one sentence saying what was read and who disagrees. These five keys are as in 7.0.3 for the lines that carried them then.
- `disputed`: `[{name, mol_id, has_pairs, not_listed_by: [source names]}]`, the medicines the checker read that a source does not list. `has_pairs` says whether the checker holds interaction rows for it, so a disagreement on a medicine with rows is the one to look at first.
- `not_read`: `[{name, mol_id, has_pairs, listed_by: [source names]}]`, the medicines a source lists that the checker did not read.
- `sources`: `[{source, name, lists: [names], agrees, ...}]`: the source, the product or row it used, what it lists, and whether it agrees with the reading. A catalogue source adds `confidence` and `basis`; a brand family adds `same_form` (false when no product of the line's own form was found) and `n_products`.

What the caller does with it: nothing automatically. A prescription line that carries it is worth a second look, because the checker's reading may be of a different product from the one meant; the interaction alerts for that line follow the reading as before.

If the comparison itself fails for a line, that line is answered exactly as before and carries `brand_conflict_checked: false`, so a comparison that did not run is never mistaken for one that found nothing. The key is absent otherwise.

A conflict report sees only a disagreement between sources. A product that every source misreads the same way raises none, so the absence of `brand_conflict` means that no source disagreed, not that the reading is right.

### Dose rules for four pairs (D-228)

For four pairs the grade shown depends on the dose written on the lines. The table rows are not changed. Send `dose` (for example `75 mg`) and, for the daily amount, `frequency` (for example `1-0-1`, `BD`, `twice daily`) or `daily_dose` with `dose_unit`. The strength written in the text is read when `dose` is missing. A dose that is not stated, or cannot be read, keeps the higher grade of the pair.

| Pair | Shown grade |
|---|---|
| aspirin + rivaroxaban | `moderate` when rivaroxaban is 2.5 mg per dose (twice daily) and aspirin is at most 100 mg a day; `major` for any other dose |
| aspirin + apixaban | `major` at every dose |
| fenofibrate + rosuvastatin | `contraindicated` at rosuvastatin 40 mg per dose; `moderate` below 40 mg |
| aspirin + ticagrelor | no alert at aspirin at most 100 mg a day (the pair is in `suppressed_pairs` with `reason: dose_rule_no_alert`, counted in `suppressed.dose_rule_no_alert`); `major` above 100 mg a day |

Daily aspirin is the dose times the doses a day (75 mg `1-0-1` is 150 mg a day). A combination product uses its own strength for the named medicine. How the dose is read (fix 5A):
- The amount per dose is the strength times the units per dose: `dosage` or `dose` `2 tablets`, `2 tab`, `1/2 tab`, `half tablet`, `2 caps`, a bare `2` beside a known strength, or `10 ml` against a per-5-ml strength. A count that cannot be read gives the higher branch.
- A grid frequency (`2-0-2`, `0-0-2`, `1-1-1`): the amount per dose is the strength times the largest slot; the amount per day is the strength times the sum of the slots.
- A strength written with a slash (`150/75 mg`, `40/10 mg`) is given to the generic names in their written order when the counts match (`aspirin + clopidogrel` is aspirin 150, clopidogrel 75). Otherwise the dose is unread and the higher branch applies.
- Aspirin per day is summed over every aspirin-containing line of the request (planned and active lines), and that total decides the ticagrelor and the rivaroxaban rules.
- "At most 100 mg a day" is the amount on any dosing day; nothing is averaged (aspirin 150 mg on alternate days, or 325 mg weekly, is above 100).
- Rivaroxaban is moderate only for 2.5 mg per dose twice daily (`BD`, `1-0-1`, `q12h`, `twice daily`). Once daily, any other dose, or an unknown frequency is major.
- A pair inside one combination product (for example a rosuvastatin + fenofibrate tablet alone) raises no alert, as in 7.0.1; the dose rules apply between lines.

A changed alert carries `grade_basis: signed_dose_rule` and `decision: D-228`, and its `action_text` states the dose condition.

## Other endpoints

`GET` is the kind of web request that only reads.

### GET /v1/health (no key)

Use it to watch that the service is up. `loaded_at` will differ for you. `HEAD /v1/health` (and `HEAD /v1/version`) answers `200` with the same headers and no body, for load balancers that probe with `HEAD`.

```bash
curl -s "$DDI_URL/v1/health"; echo
```

```text
{"api_version": "v1", "engine_version": "1.0.1", "loaded_at": "2026-12-03T09:34:44Z", "pairs": 191776, "refuted": false, "service_version": "ddi-api-1.0.1", "signed": 411, "status": "ok", "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

### GET /v1/version (no key)

```bash
curl -s "$DDI_URL/v1/version"; echo
```

```text
{"api_version": "v1", "content_sha256": "d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb", "engine_version": "1.0.1", "pack_format": "ddipack-1", "pinned": true, "resolver_version": "1.0.1", "service_version": "ddi-api-1.0.1", "table_id": "ddi-table-v1.1.4b-2933a696", "table_sha256": "5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

Compare `content_sha256` with the pin published for the table. `pinned: false` means the service was started without a pin: testing only. `pinned: true` says only that the table matched *a* pin, so compare the value yourself.

### GET /v1/resolve (key)

Shows how one name is read, without checking interactions. Send `q` (the text) or `code`; `form` and `route` are optional. In a web address, a space is written `%20`.

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "$DDI_URL/v1/resolve?q=Tab%20Aspirin%2075mg"; echo
```

```text
{"api_version": "v1", "engine_version": "1.0.1", "resolved": {"form": "tablet", "form_source": "line_word", "ingredients": [{"has_pairs": true, "match": "exact_alias", "mol_id": 69, "mol_status": "anchored_rxnorm", "name": "aspirin"}], "input": "Tab Aspirin 75mg", "route": "oral", "status": "resolved", "unresolved_reason": null}, "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

### GET /v1/monograph (key)

A MIMS-style page for one medicine: the product, one section per molecule it holds, the interactions of each molecule from both sources, and cheaper substitutes. It needs the Data Requisite (DR) pack: start the service with `DDI_DR_PACK=<file>.ddipack` and `DDI_DR_CONTENT_SHA256=<pin>` (or `--dr-data` and `--dr-expect-content-sha256`; `--no-pin-i-know` waives the pin for staging). Without the pack the service runs as before, `/v1/health` and `/v1/version` show no `dr_data`, and this endpoint and `/v1/search` answer `503`. With it, both show `dr_data` (table id and content sha256; `/v1/version` adds the period and the file sha256).

Every lookup is deterministic: nothing here calls a model, and **nothing here changes `/v1/check`**. The interaction rows are information only.

| Parameter | Meaning |
|---|---|
| `q` | Required. A brand name, a generic name, or a DR product id (`DRS...` for a drug, `DR...` for an OTC product). |
| `form` (or `strength`) | Optional hint, for example `1000mg` or `suspension`. It narrows a list of several products; when it fits none of them the list is returned whole and `hint_matched` is `false`. |

How `q` is read, in this order: a DR product id; an exact DR product name; the checker's resolver (a brand is matched to DR products by name and molecules, a plain generic name gives the molecule page); a prefix or word-prefix match over DR names. The answer's `status` is one of:

- `ok`: `sections` holds the page. `resolved_as` is `drug`, `otc` or `generic` (a molecule page with no product).
- `choose`: `q` is ambiguous. `candidates` holds up to 10 of `n_matches` products (`id`, `name`, `kind`, `composition`, `form`, `marketer`) and `sections` is empty. Repeat the call with a product id (or a hint).
- `not_found`: nothing matched. `did_you_mean` lists close names; `sections` is empty.

Sections come in a fixed order, and **each one carries a `source`** naming the pack and drop (for example `Data Requisite Oct 2026`, `Even DDI table ddi-table-v1.1.9z2-743085b9`, `Even DDI V6 (ddi-v6data-1-a40703fd)`):

1. `product` (drug): name, id, composition, `ingredients` (each with its strength and resolved molecule), form, pack, quantity, marketer, `mrp`, `classes` (therapeutic, chemical, action), `habit_forming`, `discontinued`, `primary_use`, `how_to_use`, `safety` (alcohol, pregnancy, lactation, driving, kidney, liver: a DR category and text each) and `images`. `discontinued` is always `null`: the DR drop has no such flag.
2. One `molecule` section per molecule (in the order of the product's ingredients), each holding, in this order:
   - `dr_text`: DR uses and how to use, and the six safety advices, from the product itself when it holds only that molecule, else from a representative single-ingredient DR product (`from_product` and `basis` say which). The DR pack does not hold "how it works", "side effects", "introduction" or "benefits" (they were left out when it was built); `not_in_pack` lists them.
   - `v6`: the checker's V6 rows for the molecule: `renal`, `hepatic`, `pregnancy`, `lactation`, `lactmed`, `beers`, `qt`, `anticholinergic_burden`, `pgx_rules`.
   - `allergy`: the V4 cross-reactivity groups the molecule belongs to.
   - `interactions`: `partners`, one row per partner: `checker_grade` and its source reference (`checker_source`, `checker_evidence`, `checker_rule_ids`, `checker_action_text`); `dr_severity` and `dr_advice` (DR's own entry for that partner, the highest severity among DR's single-ingredient products of the molecule); `only_in` (`both`, `checker` or `dr`; DR-only partners such as vaccines have no `partner_id`); and `sources_disagree`, `true` when DR is higher than the checker (Life-threatening is contraindicated, Severe is major, Moderate is moderate, Mild is minor).
3. `substitutes`: other DR products with the same ingredient set and strengths, sorted by MRP (up to 25; `total` is the full count).

An OTC product has `product` and `otc_ingredients` instead: each ingredient is mapped to a V5 remedy or substance and to a table molecule where the existing name lists can.

The molecule sections can be large (a molecule with hundreds of partners is several hundred KB). Example: `Crocin` with the hint `1000mg` (cut here: lists are shortened and the V6 block is left out).

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "$DDI_URL/v1/monograph?q=Crocin&form=1000mg"
```

```text
{
 "api_version": "v1",
 "dr_pack": {
  "content_sha256": "7b6028423f1deaedd97f695937c6573487a0c3b4f802c1c46211af392633f19b",
  "file_sha256": "f8049854fffd726f3627f6a8d739da1d18c59c6b27acec8d58d064a9000d99bb",
  "period": "202610",
  "table_id": "ddi-drdata-202610"
 },
 "engine_version": "6.0.1",
 "hint": "1000mg",
 "hint_matched": true,
 "product_id": "DRS074346",
 "q": "Crocin",
 "resolved_as": "drug",
 "sections": [
  {
   "classes": {
    "action": "Analgesic & Antipyretic-PCM",
    "chemical": "1- hydroxy- 2- unsubstituted benzenoids",
    "therapeutic": "PAIN ANALGESICS"
   },
   "composition": "Paracetamol (1000mg)",
   "country_of_origin": "India",
   "discontinued": null,
   "discontinued_note": "the DR drop carries no discontinued flag",
   "form": "Tablet",
   "habit_forming": "No",
   "how_to_use": "Take this medicine in the dose and duration as advised by your doctor. Swallow it as a whole. Do not...",
   "id": "DRS074346",
   "images": [],
   "ingredients": [
    {
     "molecule": "acetaminophen",
     "molecule_id": 11,
     "name": "Paracetamol",
     "resolve_method": "exact",
     "strength": "1000mg",
     "strength_unit": "mg",
     "strength_value": 1000
    }
   ],
   "kind": "drug",
   "marketer": "GlaxoSmithKline India Pvt. Ltd.",
   "medicine_type": "drugs",
   "mrp": 38.44,
   "mrp_text": "38.44",
   "name": "Crocin 1000mg Tablet",
   "pack": "strip of 10 tablets",
   "package": "Strip",
   "prescription_required": "",
   "primary_use": "Pain relief|Treatment of Fever",
   "quantity": "10",
   "safety": {
    "alcohol": {
     "category": "CAUTION",
     "text": "Alcohol should be used with caution while taking Crocin 1000mg Tablet."
    },
    "driving": {
     "category": "SAFE",
     "text": "Crocin 1000mg Tablet does not usually affect your ability to drive."
    },
    "kidney": {
     "category": "CAUTION",
     "text": "Crocin 1000mg Tablet should be used with caution in patients with severe kidney disease. Dose adjust..."
    },
    "lactation": {
     "category": "SAFE IF PRESCRIBED",
     "text": "Available human data suggest that the drug does not pass into breast milk in clinically significant ..."
    },
    "liver": {
     "category": "UNSAFE",
     "text": "Crocin 1000mg Tablet is unsafe to use in patients with liver disease and should be avoided.<BR>Howev..."
    },
    "pregnancy": {
     "category": "SAFE IF PRESCRIBED",
     "text": "Crocin 1000mg Tablet is generally considered safe to use during pregnancy. Animal studies do not ind..."
    }
   },
   "section": "product",
   "source": "Data Requisite Oct 2026",
   "storage": "Store below 30\u00b0C"
  },
  {
   "mol_id": 11,
   "name": "acetaminophen",
   "section": "molecule",
   "sections": [
    {
     "available": true,
     "basis": "requested product",
     "from_product": {
      "id": "DRS074346",
      "name": "Crocin 1000mg Tablet"
     },
     "how_it_works": null,
     "how_to_use": "Take this medicine in the dose and duration as advised by your doctor. Swallow it as a whole. Do not...",
     "not_in_pack": [
      "how_it_works",
      "side_effects",
      "... (2 more)"
     ],
     "safety": {
      "alcohol": {
       "category": "CAUTION",
       "text": "Alcohol should be used with caution while taking Crocin 1000mg Tablet."
      },
      "driving": {
       "category": "SAFE",
       "text": "Crocin 1000mg Tablet does not usually affect your ability to drive."
      },
      "kidney": {
       "category": "CAUTION",
       "text": "Crocin 1000mg Tablet should be used with caution in patients with severe kidney disease. Dose adjust..."
      },
      "lactation": {
       "category": "SAFE IF PRESCRIBED",
       "text": "Available human data suggest that the drug does not pass into breast milk in clinically significant ..."
      },
      "liver": {
       "category": "UNSAFE",
       "text": "Crocin 1000mg Tablet is unsafe to use in patients with liver disease and should be avoided.<BR>Howev..."
      },
      "pregnancy": {
       "category": "SAFE IF PRESCRIBED",
       "text": "Crocin 1000mg Tablet is generally considered safe to use during pregnancy. Animal studies do not ind..."
      }
     },
     "section": "dr_text",
     "side_effects": null,
     "source": "Data Requisite Oct 2026",
     "uses": "Pain relief|Treatment of Fever"
    },
    {
     "available": true,
     "cross_reactivity_groups": [],
     "section": "allergy",
     "source": "Even DDI V4 (ddi-v4data-1-d2822669)"
    },
    "... (1 more)"
   ],
   "source": "Data Requisite Oct 2026; Even DDI table ddi-table-v1.1.9z2-743085b9"
  },
  "... (1 more)"
 ],
 "sources": [
  "Data Requisite Oct 2026",
  "Data Requisite Oct 2026; Even DDI table ddi-table-v1.1.9z2-743085b9"
 ],
 "status": "ok",
 "table_id": "ddi-table-v1.1.9z2-743085b9",
 "table_version": "ddi-table-v1.1.9z2-743085b9"
}
```

An ambiguous name:

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "$DDI_URL/v1/monograph?q=Crocin"
```

```text
{
 "api_version": "v1",
 "candidates": [
  {
   "composition": "Paracetamol (1000mg)",
   "form": "Tablet",
   "id": "DRS074346",
   "kind": "drug",
   "marketer": "GlaxoSmithKline India Pvt. Ltd.",
   "name": "Crocin 1000mg Tablet"
  },
  {
   "composition": "Paracetamol (500mg)",
   "form": "Tablet",
   "id": "DRS074347",
   "kind": "drug",
   "marketer": "GlaxoSmithKline India Pvt. Ltd.",
   "name": "Crocin Advance 500mg Tablet"
  },
  {
   "composition": "Paracetamol (500mg)",
   "form": "Tablet",
   "id": "DRS074348",
   "kind": "drug",
   "marketer": "GlaxoSmithKline Consumer Healthcare",
   "name": "Crocin Advance Tablet Pack of 7"
  },
  {
   "composition": "Paracetamol (650mg)",
   "form": "Tablet",
   "id": "DRS384034",
   "kind": "drug",
   "marketer": "GlaxoSmithKline India Pvt. Ltd.",
   "name": "Crocin 650mg Tablet"
  },
  {
   "composition": "Paracetamol (650mg)",
   "form": "Tablet",
   "id": "DRS384035",
   "kind": "drug",
   "marketer": "GlaxoSmithKline India Pvt. Ltd.",
   "name": "Crocin 650mg Tablet Pack of 4"
  }
 ],
 "dr_pack": {
  "content_sha256": "7b6028423f1deaedd97f695937c6573487a0c3b4f802c1c46211af392633f19b",
  "file_sha256": "f8049854fffd726f3627f6a8d739da1d18c59c6b27acec8d58d064a9000d99bb",
  "period": "202610",
  "table_id": "ddi-drdata-202610"
 },
 "engine_version": "6.0.1",
 "hint": null,
 "n_matches": 5,
 "q": "Crocin",
 "sections": [],
 "status": "choose",
 "table_id": "ddi-table-v1.1.9z2-743085b9",
 "table_version": "ddi-table-v1.1.9z2-743085b9"
}
```

A name that matches nothing:

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "$DDI_URL/v1/monograph?q=zzqxv"
```

```text
{
 "api_version": "v1",
 "did_you_mean": [],
 "dr_pack": {
  "content_sha256": "7b6028423f1deaedd97f695937c6573487a0c3b4f802c1c46211af392633f19b",
  "file_sha256": "f8049854fffd726f3627f6a8d739da1d18c59c6b27acec8d58d064a9000d99bb",
  "period": "202610",
  "table_id": "ddi-drdata-202610"
 },
 "engine_version": "6.0.1",
 "hint": null,
 "q": "zzqxv",
 "sections": [],
 "status": "not_found",
 "table_id": "ddi-table-v1.1.9z2-743085b9",
 "table_version": "ddi-table-v1.1.9z2-743085b9"
}
```

### GET /v1/search (key)

Type-ahead over DR drug products, OTC products, generic names and the checker's brands. Send `q` (at least 2 characters) and `limit` (default 20, at most 50; a bigger value is cut to 50). Rank: an exact name, then a name that starts with `q`, then a name with a word that starts with each word of `q`; within each rank, the products sharing that name first (popularity), then products with an MRP. Each result holds `id`, `name`, `kind` (`drug`, `otc` or `generic`), `composition` and `form`; DR products also carry `marketer`. A generic's id is `mol:<table id>`; a checker brand that DR does not list is `brand:<n>`. The index is built in memory when the service starts and is never written into the DR pack. A `q` under 2 characters, or a `limit` that is not a number, answers `400`.

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "$DDI_URL/v1/search?q=liv%2052&limit=3"
```

```text
{
 "api_version": "v1",
 "dr_pack": {
  "content_sha256": "7b6028423f1deaedd97f695937c6573487a0c3b4f802c1c46211af392633f19b",
  "file_sha256": "f8049854fffd726f3627f6a8d739da1d18c59c6b27acec8d58d064a9000d99bb",
  "period": "202610",
  "table_id": "ddi-drdata-202610"
 },
 "engine_version": "6.0.1",
 "limit": 8,
 "n": 3,
 "q": "liv 52",
 "results": [
  {
   "composition": "HimsraKasaniKakamachiArjunaKasamardaBiranjasiphaJhabhuka",
   "form": "Syrup",
   "id": "DR305412",
   "kind": "otc",
   "marketer": "Himalaya Wellness Company",
   "name": "Liv.52 DS Syrup | Protect the Liver | Enhance Liver Functions | Supports Liver Health"
  },
  {
   "composition": "",
   "form": "Syrup",
   "id": "DR142618",
   "kind": "otc",
   "marketer": "Himalaya Wellness Company",
   "name": "Himalaya Liv.52 DS Syrup | For Appetite, Growth & Stomach Care"
  },
  {
   "composition": "",
   "form": "Syrup",
   "id": "DR142619",
   "kind": "otc",
   "marketer": "Himalaya Wellness Company",
   "name": "Himalaya Liv.52 DS Syrup | For Appetite, Growth & Stomach Care"
  }
 ],
 "table_id": "ddi-table-v1.1.9z2-743085b9",
 "table_version": "ddi-table-v1.1.9z2-743085b9"
}
```

## The same request without a server

The command line reads the same request and prints the same answer. It needs no key and no running service.

```bash
echo '{"items":[{"text":"Tab Warfarin 5mg"},{"text":"Tab Aspirin 75mg"}]}' |
python3 -m ddi_checker --table "$T" --expect-content-sha256 "$PIN" |
python3 -c 'import json,sys; a=json.load(sys.stdin); print(a["table_version"], [x["grade"] for x in a["alerts"]])'
```

```text
ddi-table-v1.1.4b-2933a696 ['major']
```

Its exit code (the number a command returns) is 0 on success, 2 for a refused request, 3 for a refused table and 1 for any other failure. From Python, without a server:

```bash
python3 -c 'import os
from ddi_checker import open_checker
with open_checker(os.environ["T"], expect_content_sha256=os.environ["PIN"]) as c:
    status, a = c.check_status({"items": [{"text": "Tab Warfarin 5mg"}, {"text": "Tab Aspirin 75mg"}]})
    print(status, a["table_version"], [x["grade"] for x in a["alerts"]])'
```

```text
200 ddi-table-v1.1.4b-2933a696 ['major']
```

[INSTALL.md](INSTALL.md) covers installing these as the command `ddi-check`, and running the service in a container.

## Errors

An error answer holds `error`, a message, and the four common fields. The message does not repeat your input.

| Status | When |
|---|---|
| 400 | The request is wrong: not JSON, no `items` list, more than 200 items, an item without `text` or `code` (in the next version, v1.0.1: without any of `text`, `code`, `generic_name`, `brand_name`), a repeated or too long `line_id`, an unknown field, a bad value, JSON nested more than 32 levels, or a chunked body. |
| 401 | Missing or wrong key. |
| 404 | Unknown path. |
| 405 | Wrong kind of request for the path (`HEAD` is allowed only on `/v1/health`, `/health` and `/v1/version`). |
| 408 | The body did not arrive in time. |
| 411 | No `Content-Length`. |
| 413 | Body over 256 KB (262,144 bytes). |
| 414, 431, 501, 505 | Address too long, headers too large, unknown kind of request, unknown web protocol version. |
| 429 | Too many requests. The `Retry-After` header says how many seconds to wait. |
| 500 | Failure inside the service. No result. |

**On any error or timeout, the prescription has not been checked.** The first deploying hospital's clinical lead decided to fail closed: it is not submitted until a check has run. On a timeout, a failed connection, 429 or 5xx (500 and above), retry once, on a second service or the local library. Do not retry 400 or 401. Show "Interaction check unavailable", never "no interactions". See [INTEGRATION.md](INTEGRATION.md#if-the-checker-is-down-or-too-slow).

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| `curl: (7) Failed to connect to 127.0.0.1 port 18247 ...: Connection refused` (newer `curl`: `Could not connect to server`) | No service is listening there. | Start it (step 3). Read `service.out`. |
| `port 18247 is in use` | Another program, or an earlier copy of the service, has the port. | Stop it, or use another port in step 3 and in `DDI_URL`. |
| `refusing to start: NoPin: no pin: ...` | `PIN` is empty in this terminal. | Run the `export` lines in step 1. |
| `refusing to start: VerifyError: content_sha256 ... is not the expected ...` | The pin and the table do not match. | Check which table you downloaded and which pin you copied. |
| `refusing to start: PackError: no such table folder or pack: ...` | `T` points to no file. | Run step 1 again. |
| `refusing to start: FileNotFoundError: ... keys.json'` | No keys file. | Run step 2. |
| `refusing to start: ValueError: keys file ... must be mode 0600 ...` | Other users may read the keys file. | `chmod 600 "$HOME/ddi-guide/keys.json"` |
| `"error": "unauthorized"` (401) | `DDI_KEY` is empty or wrong, perhaps because you opened a new terminal. | Run step 2 again. |
| `"error": "items[0]: 1 unknown field(s)"` (400) | A field name is misspelt or not in version 1.0.0. | Compare with [Items](#items-what-you-send). |
| `"error": "body is not valid JSON"` (400) | A quoting or comma mistake. | Check the JSON text. |
| `"error": "items is required and must be a list"` (400) | `items` is missing. | Send `{"items": [...]}`. |
| `"error": "items[1].line_id duplicates an earlier line_id"` (400) | Two lines share an id. | Give each line its own id. |
| `"error": "use POST for /v1/check"` (405) | You sent a `GET`. | Send a `POST` with a body. |
| `"error": "rate limit exceeded"` (429) | Too many requests, or too many wrong keys. | Wait the `Retry-After` seconds. Fix the key if it is wrong. |
| `KeyError: 'DDI_KEY'` or `KeyError: 'DDI_URL'` from Python | The variable is not set in this terminal. | Run steps 2 and 3 again. |

## Limits

| Limit | Value |
|---|---|
| Body size | 256 KB (262,144 bytes) |
| Items in one request | 200 |
| JSON nesting | 32 levels |
| Requests for each key | 50 each second, with bursts up to 100. The operator can change this. |
| Wrong keys from one address | 10 each second, with bursts up to 20; then 429 instead of 401. |
| `/v1/health`, `/v1/version` | No limit. |

Speed and sizing: see [HOSTING.md](HOSTING.md).

## Versioning

- `/v1` stays compatible. A breaking change would be `/v2`.
- New answer fields may be added. Ignore those you do not know.
- The table changes more often than the service. A new table can change a grade. `table_version` says which table answered.
- `engine_version` changes with a new checker release.
