# Client integration note: calling the DDI checker (TEXT ONLY)

The checker is a standalone service (ORDER 071a). It has no knowledge of any caller, imports nothing from any caller and needs no caller at run time. Any client calls it the same way: Even-CDMSS, an EMR, a pharmacy system, or a script. **Even-CDMSS is one example client, nothing more.** This note was written without opening any CDMSS repo or any live prescribing path. Nothing here is deployed; go-live and hosting are V's decision.

Status mark: **PENDING** = required by ORDER 071 / PRODUCT-INTERFACES v1.2 but not on api-v1 `f1cb94b` yet. The contract that exists today is `DDI-API-CONTRACT.md` (api-v1).

## 1. The call
`POST /v1/check` (PENDING: api-v1 serves `POST /check` and `GET /health`; the `/v1` prefix, `/v1/version` and API-key auth arrive with api round 2). Send an API key issued to your client (header name: PENDING, set by the api lane). Body:
```
{"items":[{"line_id"?, "text", "code"?, "form"?, "route"?, "dose"?}],
 "options"?:{"min_grade"?}, "client_ref"?: "<opaque string>"}
```
- `text` is the drug line exactly as the client holds it (brand or generic, strength, form, typos). The resolver does not assume the caller cleaned anything. `code` is a formulary item code if the client has one. `form`, `route`, `dose` are optional strings.
- `client_ref`: optional opaque reference (PENDING; today unknown fields are rejected with 400). It must hold no patient data. The request has no patient fields at all: drug lines only.
- Limits today: body 256 KB, 200 items, `line_id` unique per request (default `L<index>`).
Answer (JSON, keys sorted): `table_id`, `refuted`, `resolved[]`, `alerts[]` (sorted contraindicated, major, moderate, minor), `duplications[]`, `unresolved[]`, `suppressed`, `suppressed_pairs` (engine, when present), `pairs_checked`, `timing_ms`. `table_version` and `engine_version` in every answer: PENDING. `no_interaction_data[]`: PENDING. Errors: JSON `{"error","table_id"}` with 400, 404, 405, 411, 413 or 500; never a partial answer.
Same input + same table gives the same answer except `timing_ms`.

## 2. What a client must do with the answer
1. Show every alert with `grade`, `name_a`, `name_b`, `action_text`, `mechanism`; keep `grade_basis`, `signed`, `review_v`, `id` (`<mol_a>-<mol_b>`) for audit. The client never changes a grade.
2. An alert with empty `action_text` or action `none` on a contraindicated or major pair must still be shown with its grade. In table v1.0 most such rows have no action text. An explicit `action_missing` flag: PENDING.
3. `form_note` (e.g. "form unknown: alerted fail-safe") is shown with its alert.
4. **`unresolved[]` must be surfaced as "could not check", never as "no interaction".** The same for `no_interaction_data[]` when it exists. A clean `alerts` list does not clear an unresolved line.
5. `duplications[]` = same molecule on two lines; a local product plus a systemic product of the same ingredient is an info-level note and not a duplicate warning (level field: PENDING).
6. `suppressed_pairs` lists pairs not alerted because a line is local (skin, eye, ear, nose, mouth, vaginal, wound) other than the five exceptions in the run book; keep it for review, do not hide it.
7. Log `table_id` (and versions) with every finding, so it traces to a table and its sign-off.

## 3. Mapping from a client's own model
Each client maps its own shape to the API; the service does not adapt to any client. Generic mapping:
| Client holds | API field |
|---|---|
| prescription line text as written | `items[].text` |
| formulary or product code | `items[].code` |
| dosage form / route if known | `items[].form`, `items[].route` |
| dose text such as "650 mg TDS" | `items[].dose` (string) |
| client's own line id | `items[].line_id` |
| severity / finding text | `alerts[].grade`, `action_text`, `mechanism`, `evidence[]` |
| the two lines of a finding | `alerts[].line_a`, `line_b` |
Not supported by the service: patient context (eGFR, QTc, potassium), a separate alert-level tier (interruptive/passive/silent), "explain" via a model, a daily-dose number field. A client that needs tiering derives it from `grade` on its side.
Example client, CDMSS: its audit engine finds drug lines in a note; the CDMSS owners would map those lines to `items[].text`, and its own finding hash to `alerts[].id` plus the grade. How its old rules (class, tag and curated pairs) are retired, and how its finding hashes stay stable, are CDMSS decisions and not part of this product.

## 4. Rolling out any client
1. **Shadow first.** The client sends lines, logs the answers and shows nothing; compare with what the client does today. The product's own replay harness (`python3 -m shadow.replay`, shadow-v1; input per DDI-SHADOW-INPUT-FORMAT, no patient data) does the same offline.
2. Review every disagreement; unresolved names ranked by count go to the knowledge track.
3. Criteria before go-live (V decides): all signed pairs alert, ONC high-priority pairs fire, resolve rates acceptable on the client's real lines, p99 targets met over HTTP, deterministic. The measured values so far are in RUNBOOK section 10 (none on the real client data).
4. The table served must be `refuted: true`.

## 5. Caller-side failure handling (recommendation)
- Service down or non-200: record "DDI service unavailable"; never treat silence as "no interaction". Fail-open or fail-closed is V's clinical-policy choice.
- Rate limit: PENDING; honour any 429 once it exists.
