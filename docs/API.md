# API guide

The service speaks JSON over HTTP. This page lists every endpoint, every field and every error.
The request and answer examples and the health and version samples were run against table `ddi-table-v1.0.5-be889b9e`. That table reports `refuted: false` (see [KNOWN-ISSUES.md](../KNOWN-ISSUES.md)).

Contents: [Basics](#basics) · [Items](#items-what-you-send) · [POST /v1/check](#post-v1check) · [Reading the answer](#reading-the-answer) · [Grades](#grades-and-what-the-emr-should-do) · [Actions](#actions) · [Local products](#local-products-eye-drops-creams-gels) · [Other endpoints](#other-endpoints) · [Errors](#errors) · [Limits](#limits) · [Versioning](#versioning) · [Examples](#full-examples)

## Basics

- Base path: `/v1`. Example: `http://127.0.0.1:18100/v1/check`.
- JSON, UTF-8. Send `Content-Type: application/json` (every curl example here does) and a `Content-Length`. Chunked bodies are refused.
- Every endpoint except `/v1/health` and `/v1/version` needs an API key:

  ```
  Authorization: Bearer <your-key>
  ```

  The header `X-API-Key: <your-key>` also works. Use one key per client system. See [HOSTING.md](HOSTING.md) to create keys.
- Every answer, including every error, is JSON. You never get an HTML error page.
- Every answer carries these four fields:

  | Field | Meaning |
  |---|---|
  | `api_version` | Always `"v1"`. |
  | `table_version` | The table that produced the answer, for example `ddi-table-v1.0.4-00ec364c`. |
  | `table_id` | Same value as `table_version`. |
  | `engine_version` | The checker release that produced the answer, for example `1.0.0`. |

  **Store `table_version` and `engine_version` with any decision you log.** Together they say exactly what produced an answer.
- The old paths `POST /check` and `GET /health` still work as aliases. New code should use `/v1/...`.

## Items: what you send

A request holds a list of `items`. One item is one prescribed drug line. There are three ways to describe an item. Use the most precise one you have.

> **Free text alone works, and is the safe choice when you are unsure.** When the service cannot be sure what form a product has, it keeps the alert and adds a note.
> Send a `code`, on every line, only if your formulary is the one loaded into the table; otherwise send no `code`. Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide. See [Local products](#local-products-eye-drops-creams-gels).

### 1. Free text line

```json
{"text": "Tab Warfarin 5mg OD"}
```

Brand names, generic names, strengths and form words are understood. Examples that resolve: `Tab Aspirin 75mg`, `Tab Paracetamol 500`, `Inj Paracetamol 1g`, `Eye drops Timolol 0.5%`.

### 2. Formulary code

```json
{"code": "EX-0001"}
```

`code` is an item code from the formulary that was loaded into the table (today one hospital's formulary; see [TABLE.md](TABLE.md); `EX-0001` is a made-up example). If your hospital's formulary has not been loaded, do **not** send `code`: send `text` (and `form` and `route` only under the rule below). A code that matches a different item in the loaded formulary is read as that item. If you send both `code` and `text`, the code wins when the table knows it. A code the table does not know, with no text, comes back unresolved (`no_match`).

### 3. Structured

```json
{"line_id": "rx1", "text": "Warfarin", "form": "tablet", "route": "oral", "dose": "5 mg"}
```

| Field | Type | Rules |
|---|---|---|
| `text` | string | The drug line. Optional only if `code` is given. An empty string is allowed and comes back unresolved (`empty`). |
| `code` | string | Optional. An item code from the formulary loaded into the table. Do not send your own hospital's codes unless that formulary is the loaded one. |
| `line_id` | string | Optional, 1 to 128 characters (400 otherwise), unique in the request. Default: `L0`, `L1`, ... by position. Alerts refer to lines by this id. **Put your own order-row id in `line_id`. Never a medical record number, a hospital patient number or other patient identifier.** |
| `form` | string or null | Optional. For example `tablet`, `injection`, `eye drops`. A value you send wins over what the service reads from the text, even a wrong one. Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide. |
| `route` | string or null | Optional. For example `oral`, `iv`, `topical`. Same rule as `form`: send it only when the prescriber confirmed it. A wrong `topical` silences real alerts. |
| `dose` | string or null | Optional. Accepted and passed through. v1 does not use it to change grades. |
| `status` | string or null | Optional: `active`, `prn`, `stopped`, `planned` or `held`. Echoed unchanged in `resolved[]`, under the name `item_status`. **Reserved for v2: it has no effect on the check.** A stopped line is still checked. |
| `start`, `stop` | string or null | Optional ISO 8601 dates (`2026-12-02`) or date-times (`2026-12-02T10:30`, with an optional seconds part and an optional `Z` or `+05:30` offset). A value that is not a real calendar date is refused with 400. Echoed unchanged in `resolved[]`. Reserved for v2, no effect on the check. |

An item `group` label is not accepted yet: it is planned for service version `ddi-api-1.0.1` (the `service_version` in `/v1/version`; table numbers such as v1.0.4 are separate and do not tell you which request fields the service accepts. See [ROADMAP-V2.md](ROADMAP-V2.md)). Until then a line that carries `group` is refused with 400.

Any other key on an item is refused with 400, so a typo cannot silently do nothing.

## POST /v1/check

### Request

```json
{
  "items": [
    {"line_id": "rx1", "text": "Tab Warfarin 5mg OD"},
    {"line_id": "rx2", "text": "Tab Aspirin 75mg"}
  ],
  "options": {"include_minor": false},
  "client_ref": "c7f3a9e1",
  "context": {"age": 71}
}
```

| Field | Rules |
|---|---|
| `items` | Required list. May be empty. At most 200 items. |
| `options.min_grade` | Optional: `contraindicated`, `major`, `moderate` or `minor`. Keeps alerts at that grade or worse. Applies to `alerts` only. **It hides alerts. Do not set it at order entry or at signing.** Use it only for background rechecks (see [INPATIENT.md](examples/INPATIENT.md)). |
| `options.include_minor` | Optional boolean, default `false`. See [minor](#minor). |
| `client_ref` | Optional. 1 to 64 characters from `A-Z a-z 0-9 . _ : -`. It is echoed back and written to the service's request log. **Never put a patient identifier in it.** Use an opaque id. |
| `context` | Optional object. **Reserved.** v1 checks that it is an object and ignores its content. See [reserved fields](#reserved-fields-context-and-advisories). |

Unknown top-level keys, unknown option keys and unknown item keys are refused with 400.

### curl

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"line_id":"rx1","text":"Tab Warfarin 5mg OD"},{"line_id":"rx2","text":"Tab Aspirin 75mg"}]}' \
  http://127.0.0.1:18100/v1/check
```

### Python (standard library only)

```python
import json, os, urllib.request

def check(items, base="http://127.0.0.1:18100", key=None, **extra):
    body = json.dumps({"items": items, **extra}).encode()
    req = urllib.request.Request(
        base + "/v1/check", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + (key or os.environ["DDI_KEY"])})
    with urllib.request.urlopen(req, timeout=2) as r:
        return json.load(r)

ans = check([{"line_id": "rx1", "text": "Tab Warfarin 5mg OD"},
             {"line_id": "rx2", "text": "Tab Aspirin 75mg"}])
for a in ans["alerts"]:
    print(a["grade"], a["name_a"], "+", a["name_b"], "->", a["action_text"])
for u in ans["unresolved"]:
    print("NOT CHECKED (name not recognised):", u["text"])
for n in ans["no_interaction_data"]:
    print("NOT CHECKED (no interaction data):", n["name"])
for s in ans["suppressed_pairs"]:      # for a pharmacist: seen, not alerted. Never "no interaction".
    print("FOR THE PHARMACIST (set aside):", s["line_a"], s["line_b"], s["grade"], s["reason"])
# An empty `alerts` list is only reassuring when `unresolved` and `no_interaction_data`
# are both empty, and a pharmacist has read `suppressed_pairs`.
print(ans["table_version"], ans["engine_version"])
```

An HTTP error raises `urllib.error.HTTPError`. Its body is still JSON: `json.load(err)`.

### JavaScript (Node 18 or newer)

```javascript
async function check(items, extra = {}) {
  const res = await fetch("http://127.0.0.1:18100/v1/check", {
    method: "POST",
    headers: {"Content-Type": "application/json",
              "Authorization": "Bearer " + process.env.DDI_KEY},
    body: JSON.stringify({items, ...extra}),
  });
  const body = await res.json();          // errors are JSON too
  if (!res.ok) throw Object.assign(new Error(body.error), {status: res.status, body});
  return body;
}

check([{line_id: "rx1", text: "Tab Warfarin 5mg OD"}, {line_id: "rx2", text: "Tab Aspirin 75mg"}])
  .then(a => {
    a.alerts.forEach(x => console.log(x.grade, x.name_a, "+", x.name_b, "->", x.action_text));
    a.unresolved.forEach(u => console.log("NOT CHECKED (name not recognised):", u.text));
    a.no_interaction_data.forEach(n => console.log("NOT CHECKED (no interaction data):", n.name));
    // suppressed_pairs: for a pharmacist, seen but not alerted. Never "no interaction".
    a.suppressed_pairs.forEach(s => console.log("FOR THE PHARMACIST (set aside):", s.line_a, s.line_b, s.grade, s.reason));
    // An empty `alerts` list is only reassuring when unresolved and no_interaction_data are both empty.
  });
```

Call the service from your server, not from a browser. The key must stay secret.

## Reading the answer

A real answer (shortened: one of the three alerts, and `resolved` left out) for the request `rx1` "Tab Warfarin 5mg OD", `rx2` "Tab Aspirin 75mg", `rx3` "Tab Paracetamol 500mg", `rx4` "Inj Paracetamol 1 g", `rx5` "xyzzy". The two paracetamol lines also give a `moderate` alert with warfarin each (not shown); the `duplications` entry is for them:

```json
{
  "api_version": "v1",
  "table_version": "ddi-table-v1.0.5-be889b9e",
  "table_id": "ddi-table-v1.0.5-be889b9e",
  "engine_version": "1.0.0",
  "refuted": false,
  "client_ref": "c7f3a9e1",
  "resolved": [ ... one entry per request line, in request order ... ],
  "alerts": [
    {"id": "69-810", "line_a": "rx2", "line_b": "rx1", "mol_a": 69, "mol_b": 810,
     "name_a": "aspirin", "name_b": "warfarin", "alert_id": "a2-6ff6b35cb68ce487",
     "grade": "major", "grade_basis": "source_stated", "signed": false,
     "action": "avoid",
     "action_text": "Avoid aspirin with warfarin unless specifically indicated; then low dose, gastroprotection and close INR monitoring.",
     "action_missing": false, "text_basis": "<audit code>",
     "mechanism": "", "evidence": ["label:3fe286fdcda46888", "ddinter:major", "..."],
     "form_condition": "", "form_known": true,
     "form_note": null,
     "rule_ids": [], "policy_id": null, "review_v": false}
  ],
  "information": [],
  "minor_withheld": 0,
  "duplications": [
    {"mol_id": 11, "name": "acetaminophen", "line_ids": ["rx3", "rx4"], "level": "warning",
     "message": "same ingredient on more than one systemic line"}
  ],
  "unresolved": [{"line_id": "rx5", "text": "xyzzy", "reason": "no_match"}],
  "no_interaction_data": [],
  "advisories": [],
  "suppressed": {"insufficient": 0, "form_condition_not_met": 0, "same_line": 0, "local_route": 0},
  "suppressed_pairs": [],
  "pairs_checked": 5,
  "timing_ms": 1.3
}
```

Keys are sorted. The same input, table and engine give the same JSON, except `timing_ms`.

### Top-level fields

| Field | Meaning |
|---|---|
| `refuted` | `true` for a released table. `true` means an independent reviewer tried to refute the table (find errors) and it passed: it is the good value. `false` means the table has not passed review. Do not run it in production; a host should alert if `/v1/health` shows `refuted: false`. |
| `client_ref` | Your `client_ref`, echoed. The key is present only if you sent one. |
| `resolved` | One entry per request line, in request order. See [resolved](#resolved). |
| `alerts` | Interactions at `contraindicated`, `major` or `moderate`. Sorted: worst grade first, then by molecule ids and line ids. |
| `information` | Minor pairs. Empty unless `include_minor` is `true`. |
| `minor_withheld` | How many minor pairs were left out. `0` when `include_minor` is `true`. |
| `duplications` | The same ingredient on two lines. See [duplicates](#duplicates). |
| `unresolved` | Lines the service could not turn into a drug. See [unresolved](#unresolved-names-what-the-emr-must-show). |
| `no_interaction_data` | Drugs that are known but have no rows in the table. |
| `advisories` | Reserved. Always `[]` in v1. |
| `suppressed`, `suppressed_pairs` | Pairs the engine saw but did not alert, with the reason. **For a pharmacist. Never show them as "no interaction".** `same_line` counts pairs of ingredients inside one combination product: they are one line, so the engine does not alert them. |
| `pairs_checked` | How many drug pairs the engine looked at. |
| `timing_ms` | Server time for this request. |

### Alert fields

**What to show the doctor:** the grade, the `action` and the `action_text`. The `grade_basis`, `text_basis` and `evidence` fields are audit codes for pharmacists and support staff; their values are opaque audit codes from the table build. Keep them in your log and show them only to someone who asks why an alert has its grade; do not put them on the prescriber's screen.

| Field | Meaning |
|---|---|
| `id` | `"<mol_a>-<mol_b>"` with `mol_a` smaller than `mol_b`. The same drug pair always has the same id, on every pair of lines. It does **not** tell two lines with the same two drugs apart. |
| `alert_id` | A stable id of the alert's own content, not of the table release. It is `a2-` followed by the first 16 hex digits of the SHA-256 of this JSON list, written compactly (no spaces, UTF-8, no escaping of non-ASCII): `[2, mol_a, mol_b, grade, action, action_text, form_condition, form_known_a, local_kind_a, form_known_b, local_kind_b]`. `2` is the recipe number. `action` is `null` when it is null. `form_known_a` and `local_kind_a` are the `form_known` and `local_kind` of the line `line_a` (as in `resolved[]`), and `form_known_b` and `local_kind_b` the same for `line_b`; each is `true`, `false` or `null` (`form_known`) and a string or `null` (`local_kind`) exactly as in `resolved[]`. Treat it as an opaque key: store it and compare it, do not parse it. It changes when the pair, the grade, the action, the action text or the form condition changes, and when what is known about the form of either line changes (a topical-looking line whose form is not known gives a different id from the same drug known to be a tablet). So a changed alert gets a new `alert_id`. A new table release that leaves the advice unchanged, for the same lines, keeps it. It is also on every entry of `information`. To remember an acknowledgement, key on `alert_id` together with `line_a` and `line_b`. See [INPATIENT.md](examples/INPATIENT.md). |
| `line_a`, `line_b` | The request lines that hold the two drugs. |
| `mol_a`, `mol_b`, `name_a`, `name_b` | The two ingredients (numeric id and name). |
| `grade` | `contraindicated`, `major` or `moderate`. (`minor` appears only in `information`.) |
| `grade_basis` | Where the grade came from. An audit code for pharmacists and support, not for display. See [TABLE.md](TABLE.md). |
| `signed` | `true` when a physician reviewed and signed this pair. `signed: false` does not make an alert weaker: show it at its grade. |
| `action` | `avoid`, `change_dose`, `cap_dose`, `separate_timing`, `monitor`, `review`, an empty string, or `null`. See [Actions](#actions). |
| `action_text` | The sentence for the prescriber. May be empty. |
| `action_missing` | `true` when the table has no action for a contraindicated pair. Then `action` is `null`. (No pair of table v1.0.4 does this, but a table may, so handle it.) A major pair with no action does not set it: it gets `action: "review"` and the standard sentence (see `text_basis`). |
| `text_basis` | Where the text came from: the table's own label for it (in table v1.0.4 `source`, `v_signed`, `generic`, `none`, or the label of a reviewed draft), or `table` when the table has no label. `generic` means the service-wide standard sentence for a major pair that had no action. Treat every value as a real alert. An audit code for pharmacists and support, not for display. See [TABLE.md](TABLE.md). |
| `mechanism` | A short mechanism, when the table has one. Often empty. |
| `evidence` | Pointers to the sources behind the row, for example `ddinter:major` (DDInter, a public interaction database) or `label:...` (a drug label). **An audit code for pharmacists and support, not for display to the prescriber.** |
| `form_condition` | Empty means the pair applies to any form. Otherwise `solid_oral_only`, `oral_only`, `systemic_only` or `iv_only`. |
| `form_note` | A note about form handling, or `null`. For example `form unknown: alerted fail-safe`. Show it to the pharmacist. |
| `form_known` | `true` when the service knew the form of both lines. When `false`, `form_note` ends with the standard note: "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products." The same flag is on each line in `resolved[]` (below). |
| `rule_ids`, `policy_id` | Audit fields. Ignore them in the UI. |
| `review_v` | `true` when reviewers were unsure between two grades and chose the more serious one. Display only. |

Clients should **ignore unknown fields**. New fields are added without changing `/v1`.

### resolved

Each entry shows what the service made of one line.

```json
{"line_id": "rx2", "input": "Tab Aspirin 75mg", "status": "resolved",
 "ingredients": [{"mol_id": 69, "name": "aspirin", "match": "exact_alias", "has_pairs": true, "mol_status": "anchored_rxnorm"}],
 "form": "tablet", "route": "oral", "form_source": "line_word", "form_known": true, "local_kind": null,
 "item_status": null, "start": null, "stop": null, "unresolved_reason": null}
```

- `status`: `resolved` or `unresolved`. This is the service's own flag for the line. It is **not** your item's `status`.
- `ingredients`: one entry per active ingredient. A combination product has several.
- `match`: how the ingredient was found: `formulary_code`, `exact_alias`, `brand`, `confirmed_fix`, `interaction_link`, `combination`, `token_longest` or `fuzzy`. When any ingredient has `match: "fuzzy"`, show the prescriber what the service read (for example "Read as: haloperidol") so they can correct it, and do not count that line as checked until it is confirmed: a misspelling can turn into a different drug.
- `has_pairs`: `false` means the table has no rows for this ingredient.
- `form`, `route`, `form_source`: the form and route the service used, and where it got them: `formulary_code` (your code matched a formulary item), `formulary_exact` (the whole text matched a formulary item exactly), `request` (you sent `form` or `route`), `line_word` (a form word in the text, such as "tab" or "eye drops"), or `none` (no form known). A brand-name or partial match never supplies a form.
- `form_known`, `local_kind`: for this line, whether the service knew the form (`form_known`) and, for a local product, its kind (`skin`, `eye`, `ear`, `nose`, `mouth_throat`, `vaginal`, `wound`; otherwise `null`). They are the engine's values for the line, passed through by `line_id`. On an unresolved line `form_known` and `local_kind` are `null`.
- `item_status`, `start`, `stop`: what you sent as the item's `status`, `start` and `stop`, echoed untouched (`null` when you sent none). Always present. They have no effect on the check. (Your `status` is echoed as `item_status` because `status` above is the service's flag.)
- `suggestions`: on an unresolved line only: possible intended names, such as `["ecosprin 75 tablet"]`. **Display only.** They are never used to check interactions.

## Grades and what the EMR should do

| Grade | Meaning | What the EMR should do |
|---|---|---|
| `contraindicated` | The pair should not be given together. | **Hard stop.** The doctor must stop and type a reason to continue. Store the reason with the prescription. |
| `major` | A serious interaction. Needs action or close monitoring. | **Pop-up.** The doctor must acknowledge it before signing. |
| `moderate` | A real interaction that is usually manageable. | **Notice on screen that does not interrupt.** Show it in the order screen or the pharmacist's view. Do not block. |
| `minor` | Low clinical importance. | **Hidden** unless the client asks for it. Not in `alerts`. Returned in `information` only when `include_minor` is `true`. |

These four levels are the clinical decision of the first deploying hospital's clinical lead (3 Dec 2026), not a suggestion.

Notes:

- Most `major` pairs in the current table have no specific action text. The service then returns `action: "review"`, `action_text: "Major interaction. Review before prescribing together."` and `text_basis: "generic"`. Show it as it is. The pair is still a real major interaction.
- Every `contraindicated` pair in table v1.0.4 has the action `avoid` and a text. A later table may hold a contraindicated pair with no action. The service then returns `action: null` and `action_missing: true`. **Never show "no action needed" for a contraindicated or major alert.** Show the grade, the drug names and any mechanism. Tell the user the action needs pharmacist review.
- `moderate` pairs often have an empty `action` and `action_text`. Show the two drug names and the grade.

### Minor

`minor` is not an alert. `alerts` never holds it.

- Default: `information` is `[]`. `minor_withheld` says how many minor pairs were left out.
- With `"options": {"include_minor": true}`: the minor pairs appear in `information`, in the same shape as alerts, and `minor_withheld` is `0`.
- `min_grade` does not touch `information`.

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Mercaptopurine 50mg"},{"text":"Tab Ciprofloxacin 500mg"}],"options":{"include_minor":true}}' \
  http://127.0.0.1:18100/v1/check
```

Without `include_minor`, the same request gives `"alerts": []`, `"information": []`, `"minor_withheld": 1`.

## Actions

| `action` | Say to the prescriber |
|---|---|
| `avoid` | Do not give these together (or only if specifically indicated, as the text says). |
| `change_dose` | Adjust the dose of one drug. |
| `cap_dose` | Keep the dose of one drug below a stated maximum. |
| `separate_timing` | Give the two drugs at different times. |
| `monitor` | Allowed, with monitoring (for example INR, a blood-clotting test). |
| `review` | The table has no specific action. Pharmacist review. The text is the standard sentence. |
| `"none"` | The table records "no action". Grade moderate or minor, so treat it like `""`. (A contraindicated pair with this value is returned as `null`; a major pair as `review`.) |
| `""` (empty) | No action in the table, grade moderate or minor. |
| `null` | No action in the table, grade contraindicated, and `action_missing` is `true`. |

`action_text` is the sentence to show. Show `action_text` as written. Do not rewrite it.

## Duplicates

`duplications` lists one ingredient on two or more lines.

- `level: "warning"`: both lines are systemic (taken by mouth or injected, so the drug reaches the blood; for example two paracetamol tablets). Show a duplicate-therapy warning.
- `level: "info"`: one line is a local product (eye drop, gel) and the other is systemic, with the same ingredient, or the same ingredient is in more than one local product. Show a quiet note at most.
- `kind: "same_class_topical"`, `level: "info"`: a systemic NSAID line and a skin line holding a different NSAID. `mol_ids` lists the molecules and `line_ids` the two lines. Show a quiet notice, not a block. The `message` is exactly: `Two NSAIDs prescribed together, one of them topical. Absorption from the skin product is low; consider whether both are needed.` (Other duplications have no `kind`.) The first deploying hospital's clinical lead decided this on 3 Dec 2026.

A duplication names its lines in `line_ids` (a list). It has no `line_a` or `line_b`.

```json
{"level": "info", "line_ids": ["L0", "L1"], "message": "same ingredient in a local and a systemic product", "mol_id": 246, "name": "diclofenac"}
```

## Unresolved names: what the EMR must show

`unresolved` lists every line the service could not turn into a drug.

```json
{"line_id": "rx5", "text": "xyzzy", "reason": "no_match"}
```

| `reason` | Meaning |
|---|---|
| `no_match` | The name is not known. A near-miss may appear in `resolved[].suggestions`. |
| `empty` | Nothing usable on the line (empty text, or only a form word such as "Tab"). |
| `non_drug` | The line is a known non-drug item (a dressing, a vaccine, a consumable). |
| `ambiguous` | The name fits more than one drug. The service does not guess. |
| `brand_without_ingredients` | A known brand whose ingredients the table does not list. |
| `name_only_no_pairs` | The name is known, but only as a label: the table has no interaction rows for it (for example "Biphasic Isophane Insulin"). Not checked. |
| `combination_component_unresolved` | A combination product whose components the table could not all resolve. Not checked. |
| `not_checkable_component` | One part of a combination line could not be checked. See `part_of_line` below. |

A line that is checked only in part is listed twice: once in `resolved` for the parts that were checked, and once in `unresolved` for each part that was not, with `"part_of_line": true` and the text of that part. A `part_of_line` entry is a line that was **partly** checked: show it as "Not fully checked".

**An unresolved line is not checked.** An empty `alerts` list is not a clearance for it. The EMR must show these lines, for example as "Not checked for interactions: xyzzy".

**What the client does with such a line.** Show a notice that does not interrupt, naming the line and its candidate names where given (`suggestions`). The prescription can be submitted. Store with the prescription that this line was unchecked. This is different from a checker that does not answer at all (HTTP error or timeout): then the prescription is held (fail closed). Count them in your own reports and send the names back (see [INTEGRATION.md](INTEGRATION.md#what-to-send-back)).

Brand spelling correction ("fuzzy") is off for brands. A misspelt brand comes back unresolved, with a suggestion. The EMR can offer the suggestion, but the prescriber must confirm it and the order is sent again.

### no_interaction_data

```json
{"line_id": "L4", "text": "Amylase", "mol_id": 57, "name": "amylase", "reason": "no table rows"}
```

The drug was recognised, but the table has no rows for it at all. This is not "no interactions". It is "no data". Show it as **"No interaction data"**, and treat it exactly like an unresolved line: **that drug was not checked against anything.** An empty `alerts` list is not a clearance while `unresolved` or `no_interaction_data` holds a line.

## Local products: eye drops, creams, gels

A product used on the skin, eye, ear, nose, mouth, vagina or a wound mostly does not reach the blood. The service therefore does not raise an alert for a local line, **but only when both of these are true**:

1. The service **knows** the product is local. It knows when the form comes from a formulary code or an exact formulary match, from a structured `form`/`route` you sent, or from a fixed list of clear words such as "eye drops", "cream" or "ointment". "gel" is not on the list, with or without "topical": `Diclofenac gel` and `Diclofenac topical gel` are treated as possibly systemic and the alert stays. A `form` or `route` you send is trusted, even a wrong one: a default such as `topical` can move a real alert into `suppressed_pairs`.
2. **Every ingredient** of the product acts locally.

If either is not true, the alert is kept. Some pairs are kept on purpose even for a local line (for example timolol eye drops with verapamil), and then `form_note` says so.

When the service does skip a pair, it tells you in `suppressed_pairs`:

```json
{"mol_a": 69, "mol_b": 246, "line_a": "L1", "line_b": "L0", "grade": "major", "reason": "local_route", "local_kind": "skin"}
```

Each entry has exactly these keys: `mol_a`, `mol_b`, `line_a`, `line_b`, `grade`, `reason` and `local_kind`. It has no pair `id` and no drug names: take the names from your own lines (`line_a`, `line_b`) or from `resolved[]` (by `mol_id`). `reason` is `local_route`, `form_condition_not_met` or `insufficient`. Pairs of ingredients inside one combination product (`same_line`) are only counted in `suppressed.same_line`; they are never listed in `suppressed_pairs`. `grade` is the grade the table holds. Show these to a pharmacist. **Never treat them as "no interaction".**

**What this means for you:** Send `form` and `route` only when they are structured values the prescriber confirmed for this line. Do not send free text or a default (for example a catalogue default such as `topical`): a wrong local `form` or `route` can move a real alert into `suppressed_pairs`, where the prescriber never sees it. If you are not sure, do not send it: the text and the code decide. With free text only, a line the service cannot place is treated as possibly systemic. The alert stays, `form_known` is `false` and `form_note` carries "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products." That is the safe side. Extra noise is better than a silenced alert.

## Reserved fields: context and advisories

- `context` (request): send it if you have it. v1 ignores the content. The request log records only whether it was present. Sending it now means no change when v2 arrives. See [ROADMAP-V2.md](ROADMAP-V2.md).
- `advisories` (answer): always `[]` in v1. A later version may add entries shaped `{source, reviewed, ...}`. Ignore unknown entries.

## The same request without a server

The request and the answer on this page are the same in the other ways to run the checker (the container, the Python library and the command `ddi-check`). The library is `from ddi_checker import open_checker`, then `open_checker(table, expect_content_sha256=...)` (or `expect_file_sha256=...`), `Checker.check(request_dict)` for the answer and `Checker.check_status(request_dict)` for `(http_status, answer)`. The command is `ddi-check --table <table> --expect-content-sha256 <sha> [request.json | -]`; it exits 0 on 200, 2 on a request error (400), 3 when the table is refused and 1 on any other failure. They need no server, no network and no key. They load the same table file, refuse the same wrong checksum, refuse to start without a pin, and put the same `table_version` in every answer. `engine_version` is `1.0.0` for the library, `ddi-check` and the service, from an installed package or from a clone; the container shows the value it was built with. See [INSTALL.md](INSTALL.md).

## Other endpoints

### GET /v1/health (no key)

```bash
curl -s http://127.0.0.1:18100/v1/health
```

```json
{"api_version": "v1", "engine_version": "1.0.0", "loaded_at": "2026-12-03T01:49:21Z", "pairs": 187660, "refuted": false, "service_version": "ddi-api-1.0.0", "signed": 411, "status": "ok", "table_id": "ddi-table-v1.0.5-be889b9e", "table_version": "ddi-table-v1.0.5-be889b9e"}
```

Use it for monitoring. `status` is `ok` when the service is serving.

### GET /v1/version (no key)

```bash
curl -s http://127.0.0.1:18100/v1/version
```

```json
{"api_version": "v1", "content_sha256": "4388c6087cf14b846afa8950bd08e5a68d86121b3995a8a92f49136ae5d03ac2", "engine_version": "1.0.0", "pack_format": "ddipack-1", "pinned": true, "resolver_version": "1.0.0", "service_version": "ddi-api-1.0.0", "table_id": "ddi-table-v1.0.5-be889b9e", "table_sha256": "d97542bf3e70013e2ed8c8917c24aa86bdf56e88c5443604ab591e912d8b8091", "table_version": "ddi-table-v1.0.5-be889b9e"}
```

`content_sha256` is the table's identity. It must equal the value published with the table release: compare it yourself. `pinned: true` only says that the table matched *some* checksum. Without `--expect-content-sha256` that checksum is the sidecar's own value, which does not protect against a table and sidecar that were both replaced. `pinned: false` means the service was started without a checksum pin. That is for testing only.

### GET /v1/resolve (key)

Shows how one name is read, without checking interactions.

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" "http://127.0.0.1:18100/v1/resolve?q=Tab%20Aspirin%2075mg"
```

Query parameters: `q` (text), `code`, `form`, `route`. At least `q` or `code` is required, or the answer is 400. The answer has a `resolved` object like the entries in `/v1/check`.

## Errors

The body is always JSON: `{"error": "<message>", ...the four common fields}`. The message names the field at fault. It never repeats your input.

| Status | When |
|---|---|
| 400 | Body is not valid JSON or UTF-8; JSON nested more than 32 levels; body is not an object; `items` missing, not a list, or more than 200; an item is not an object, or has neither `text` nor `code`; bad or duplicate `line_id`; wrong type for `code`, `form`, `route`, `dose`; bad `client_ref`; `context` not an object; bad `options`, `min_grade` or `include_minor`; any unknown field; missing `q` on `/v1/resolve`. |
| 401 | Missing or wrong key. No detail is given. `WWW-Authenticate: Bearer` is set. |
| 404 | Unknown path. |
| 405 | Wrong method for a known path (`Allow` header says which one). |
| 408 | The request body was not received in time. |
| 411 | `POST` without `Content-Length`. |
| 413 | Body over 256 KB. |
| 414, 431, 501, 505 | URI too long, headers too large, unknown method, bad HTTP version. |
| 429 | Rate limit (see below). Has a `Retry-After` header. |
| 500 | Internal failure. No result is returned. |

A failure never returns a shortened answer. If you get a 4xx or 5xx, **the order has not been checked**. The first deploying hospital's clinical lead decided to fail closed: the prescription is not submitted until a check has run (on a timeout, a connection error, 429 or 5xx, retry once on a second instance or the local library first; a 400 or 401 is not retried). Show "Interaction check unavailable", never "no interactions". See [INTEGRATION.md](INTEGRATION.md#if-the-checker-is-down-or-too-slow).

Examples (real):

```
401  {"api_version": "v1", "engine_version": "...", "error": "unauthorized", "table_id": "...", "table_version": "..."}
400  {"api_version": "v1", ..., "error": "items[0]: 1 unknown field(s)", ...}
400  {"api_version": "v1", ..., "error": "items is required and must be a list", ...}
400  {"api_version": "v1", ..., "error": "too many items (max 200)", ...}
429  {"api_version": "v1", ..., "error": "rate limit exceeded", "retry_after": 1, ...}
```

## Limits

| Limit | Value |
|---|---|
| Body size | 256 KB |
| Items per request | 200 |
| JSON nesting | 32 levels |
| Rate limit per key | 50 requests per second, burst 100 (the operator can change it). Over the limit: `429` with `Retry-After`. |
| Failed-key limit per address | 10 per second, burst 20. When it is empty you get `429` instead of `401`. A valid key is never counted against it. |
| `/v1/health`, `/v1/version` | Not limited. |

Typical speed: a check takes about 1.5 ms (median) and 10 ms (99th percentile) on one core. See [HOSTING.md](HOSTING.md).

## Versioning

- `/v1` stays compatible. `api_version` changes only for a breaking change, and that would be `/v2`.
- New response fields are added without notice. **Ignore fields you do not know.**
- The table changes more often than the API. `table_version` in each answer says which table answered. A new table can change a grade. See [TABLE.md](TABLE.md).
- `engine_version` is the checker release (`1.0.0` today). It changes with a new release.

## Full examples

All of these ran against the current table.

**Contraindicated pair (domperidone with clarithromycin)**

```bash
curl -s -H "Authorization: Bearer $DDI_KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Domperidone 10mg"},{"text":"Tab Clarithromycin 500mg"}]}' \
  http://127.0.0.1:18100/v1/check
```

Returns one alert: `grade: "contraindicated"`, `grade_basis: "source_stated_regulator"`, `signed: true`, `action: "avoid"`, `action_text: "Avoid the combination; choose an alternative"`.

**Contraindicated (amiodarone with sotalol)**

`{"items":[{"text":"Tab Amiodarone 200mg"},{"text":"Tab Sotalol 40mg"}]}` returns one alert with `grade: "contraindicated"` and `action: "avoid"`. If a table ever holds a contraindicated pair with no action, the alert has `action: null` and `action_missing: true`: show the grade and "action needs pharmacist review".

**Local product, skipped (diclofenac ointment with aspirin)**

`{"items":[{"line_id":"L0","text":"Tab Aspirin 75"},{"line_id":"L1","text":"Diclofenac ointment"}]}` gives `alerts: []`, and `suppressed_pairs` holds `{"grade":"major","line_a":"L0","line_b":"L1","local_kind":"skin","mol_a":69,"mol_b":246,"reason":"local_route"}`. With `Diclofenac gel` or `Diclofenac topical gel` the alert is kept (one `major` alert, `form_known: false`), because "gel" does not prove the product is local.

**Local product, kept on purpose (timolol eye drops with verapamil)**

One `major` alert with `form_note: "local eye form, alert kept by exception 1"`.

**Unresolved and suggestion**

`{"items":[{"text":"Ecosprn 75"}]}` gives `unresolved: [{"line_id":"L0","reason":"no_match","text":"Ecosprn 75"}]` and `resolved[0].suggestions: ["ecosprin 75 tablet"]`.
