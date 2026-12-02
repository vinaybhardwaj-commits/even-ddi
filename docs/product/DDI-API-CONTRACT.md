# DDI API contract, v1 (api_version `v1`, service_version `ddi-api-1.0.0`)

A standalone drug-drug interaction service. Any client (an EMR, a pharmacy system, a script) sends **raw drug lines or formulary codes** and gets graded interaction alerts back. It holds no patient data, knows nothing about its clients, and has no field specific to any one of them.

## What the API never does
- **No model.** No LLM or learned component is in any code path.
- **No network.** A request makes no outbound call; everything is in memory from one table.
- **Never changes a grade.** Grades, bases, signed flags, actions and texts are copied from the table as-is; the API does not raise, lower, merge or recompute them.
- **Never guesses silently.** A line it cannot resolve is returned as unresolved with a reason; a drug with no table rows is listed in `no_interaction_data`. Each ingredient carries the `match` tier it was found by.
- **Never a partial silent answer.** A failure returns an error body, not a shortened result.
- **Never stores or logs request content** beyond what the "Request log" section lists.

## Transport, auth, limits
- JSON over HTTP/1.1, UTF-8. Binds `127.0.0.1` only (any other host is refused at start; the one exception is `0.0.0.0` when the environment variable `DDI_IN_CONTAINER=1` is set, which the container image sets, so the service is reachable inside a container's own network). Put a reverse proxy in front if remote access is ever wanted.
- **Base path `/v1`.** `POST /check` and `GET /health` are **deprecated aliases** of `/v1/check` and `/v1/health` and answer identically (same auth rules). New clients use `/v1`.
- **API key** on every `/v1` endpoint except `/v1/health` and `/v1/version`: header `Authorization: Bearer <key>` (or `X-API-Key: <key>`). One key per client. A missing or wrong key gives `401 {"error":"unauthorized", ...}` with no further detail and `WWW-Authenticate: Bearer`.
- **Failed-auth limit** per remote address: token bucket (default 10/s, burst 20, `--auth-fail-rate R[:BURST]`) counted only for 401s; when empty the answer is `429` + `Retry-After` instead of 401. Valid keys are never counted against it.
- **Rate limit** per key: token bucket, default 50 requests/s, burst 100 (operator setting `--rate R[:BURST]`). Over the limit: `429` with header `Retry-After: <seconds>` and `{"error":"rate limit exceeded","retry_after":n}`. `/v1/health` and `/v1/version` are not limited.
- `POST` needs `Content-Length`; body max **256 KB**; max **200 items** per request.

## Fields on EVERY answer (success, 4xx, 5xx, 401, 429; also HEAD/OPTIONS 405, 414, 431, 501, 505 and malformed request lines: all answers are JSON, never an HTML error page)
| field | meaning |
|---|---|
| `api_version` | `"v1"` |
| `table_version` | the table the answer came from (same value as `table_id`) |
| `table_id` | `ddi-table-v<MAJOR>.<MINOR>-<build_hash8>` |
| `engine_version` | identifies the engine code that runs: the git tree id of the `engine/` directory as committed (`git rev-parse HEAD:engine`, first 12 characters), with `-dirty` appended when that directory has uncommitted changes; `unknown` if git is unavailable. Read once at start. The engine and resolver carry no version number of their own, so none is invented; `resolver_version` in `/v1/version` is the same for `resolver/`. |
Store `table_version` and `engine_version` with any decision you log: together they identify exactly what produced an answer.

## Endpoints
### `GET /v1/health` (no key)
`{"status":"ok","refuted":true,"pairs":38825,"signed":355,"loaded_at":"2026-12-02T15:04:05Z","service_version":"ddi-api-1.0.0"` + the common fields`}`. `refuted:false` means a staging table that has not passed refutation: treat its alerts as provisional.

### `GET /v1/version` (no key)
`{"service_version","api_version","engine_version","resolver_version","table_version","table_id","table_sha256","content_sha256","pack_format"}`. `content_sha256` is the canonical content digest of the table (what an operator pins at start); `pinned` says whether the service was started with a pin (`false` only on a staging start with `--no-pin-i-know`); `table_sha256` is the sha256 of the pack file (or of RELEASE.json for a folder); `pack_format` is `"ddipack-1"` when started from a `.ddipack`, else `null`.

### `GET /v1/resolve?q=TEXT[&code=C][&form=F][&route=R]`  (key)
Resolver output only, no interaction check: `{"resolved": {"input","status","ingredients":[{"mol_id","name","match",...}],"form","route","form_source","unresolved_reason"}}` + common fields. 400 if neither `q` nor `code` is given.

### `POST /v1/check`  (key)
Request:
```json
{"items":[
  {"line_id":"rx1","text":"Tab Warfarin 5mg OD","form":"tablet","route":"oral","dose":"5 mg"},
  {"code":"F001"},
  {"text":"Ecosprin 75"}],
 "options":{"min_grade":"major"},
 "client_ref":"visit:8841-a",
 "context":{"age":71}}
```
| field | rules |
|---|---|
| `items` | required list (may be empty), max 200. Each item an object. |
| `items[].text` | string: the raw drug line. Optional **only if** `code` is given. Empty string `""` is allowed and returns unresolved `empty`. |
| `items[].code` | optional formulary item code. May be given **instead of** text, or with it (the code wins when it is known). |
| `items[].line_id` | optional non-empty string, unique in the request; default `"L<index>"` (0-based). |
| `items[].form, route` | optional string/null; passed to the resolver (precedence: request > formulary item > brand > text). |
| `items[].dose` | optional string/null; passed to the engine. |
| `options.min_grade` | optional `contraindicated`, `major`, `moderate` (or `minor`, which means no restriction on alerts): keep alerts at that grade or worse. Applies to `alerts` only. Must be a string. |
| `options.include_minor` | optional boolean, default `false`. **Minor is not an alert.** `alerts` holds `contraindicated`, `major` and `moderate` only. Minor pairs go to the separate `information` array, returned only when this is `true`; otherwise `information` is `[]` and `minor_withheld` gives the count. Must be a boolean. |
| `client_ref` | optional opaque string, 1-64 chars of `A-Z a-z 0-9 . _ : -`; echoed back and written to the request log. Do **not** put patient identifiers in it. |
| `context` | optional JSON object (e.g. age, sex, renal function, QTc, pregnancy, doses, routes). **Accepted and ignored in v1**: validated only as an object; it does not change any answer. Reserved so clients can send it now. |
Unknown top-level keys (other than `items`, `options`, `client_ref`, `context`), unknown option keys and unknown per-item keys are rejected with 400 (the message gives a count, never the client's key names), so a typo cannot silently do nothing.

Response 200 (abridged):
```json
{"api_version":"v1","table_version":"ddi-table-v1.0-2a67417c","table_id":"ddi-table-v1.0-2a67417c",
 "engine_version":"7b6e202","refuted":true,"client_ref":"visit:8841-a",
 "resolved":[{"line_id":"rx1","input":"Tab Warfarin 5mg OD","status":"resolved",
   "ingredients":[{"mol_id":1,"name":"warfarin","match":"exact_alias","has_pairs":true}],
   "form":"tablet","route":"oral","form_source":"request","unresolved_reason":null}],
 "alerts":[{"id":"1-2","line_a":"rx1","line_b":"L2","mol_a":1,"mol_b":2,"name_a":"warfarin","name_b":"aspirin",
   "grade":"major","grade_basis":"signed_v","signed":true,"rule_ids":[],"policy_id":null,
   "action":"avoid","action_text":"...","mechanism":"...","evidence":["..."],
   "form_condition":"","form_note":null,"review_v":false}],
 "information":[],"minor_withheld":1,
 "duplications":[{"mol_id":4,"name":"paracetamol","line_ids":["L0","L3"],"level":"warning"}],
 "unresolved":[{"line_id":"L4","text":"xyzzy","reason":"no_match"}],
 "no_interaction_data":[{"line_id":"L5","text":"dabigatran","mol_id":9,"name":"dabigatran","reason":"no table rows"}],
 "advisories":[],
 "suppressed":{"insufficient":0,"form_condition_not_met":0,"same_line":0,"local_route":0},
 "suppressed_pairs":[{"mol_a":246,"mol_b":760,"line_a":"L2","line_b":"L0","grade":"moderate","reason":"local_route"}],
 "pairs_checked":6,"timing_ms":0.4}
```
- `resolved`: one entry per request line, in request order (resolver output + `line_id`), unresolved lines included.
- `unresolved`: every line the resolver could not resolve, request order, `reason` = `non_drug` | `no_match` | `empty` | `ambiguous`. For a code-only line `text` shows the code. **Unresolved lines are not checked**: an empty `alerts` is not a clearance for them. Always read `unresolved`.
- `no_interaction_data`: every resolved ingredient whose molecule has **no rows at all** in the table. **Such a drug is not "no interactions": the service has no data on it.** Show it to the user as "no interaction data".
- `ingredients[].match` tier: `formulary_code`, `exact_alias`, `brand`, `confirmed_fix`, `interaction_link`, `combination`, `token_longest`, `fuzzy`. Treat `fuzzy` as lower confidence.
- `advisories`: **reserved, always `[]` in v1.** A future version may add items shaped `{source, reviewed, ...}` (for example label-derived notes that a reviewer has accepted). Clients should ignore unknown entries.
- `information`: minor-grade pairs, same shape as `alerts`, sorted the same way; empty unless `options.include_minor` is true. `minor_withheld`: how many minor pairs were left out (0 when `include_minor` is true). Minor pairs are never in `alerts`.
- `duplications`: same ingredient on two lines, with `level`: `warning` (two systemic lines) or `info` (one line is a local product such as an eye drop or gel and the other systemic; same ingredient in a local and a systemic product) and a `message`.
- `suppressed_pairs`: every pair the engine skipped, with `reason` (`local_route`, `form_condition_not_met`, `insufficient`) and the grade the table holds: the pair was seen but not alerted. A client should show these to a pharmacist rather than treat them as "no interaction". For example a signed major pair can be suppressed as `local_route` when a drug name is a local product.
- `suppressed`, `pairs_checked`: engine counts for audit. `timing_ms`: server time for this request.

## Alert fields
| field | meaning |
|---|---|
| `id` | `"<mol_a>-<mol_b>"`, `mol_a < mol_b` |
| `line_a`, `line_b` | request lines holding `mol_a` / `mol_b` |
| `grade` | `contraindicated` > `major` > `moderate` in `alerts`; `minor` appears only in `information`. (`insufficient` pairs never alert; counted in `suppressed`.) |
| `grade_basis` | where the grade came from (`source_stated`, `regulator`, `rule_signed`, `signed_v`, `fable_v3`, ...; see the table's RELEASE.json `basis_vocab`) |
| `signed` | `true` = in the physician-signed set |
| `rule_ids`, `policy_id` | rules / policy tier behind the row (audit) |
| `action`, `action_text` | `avoid`, `change_dose`, `cap_dose`, `separate_timing`, `monitor`; `null` when the table has no action (see `action_missing`); `action_text` is the text for the prescriber |
| `action_missing` | present and `true` when the table has no action for a contraindicated/major pair (then `action` is `null`). **A client must never render "no action needed" for a contraindicated or major alert**; show the grade and mechanism and tell the user the action needs pharmacist review. |
| `mechanism`, `evidence` | short mechanism text; evidence pointers |
| `form_condition` | empty = any form; else `solid_oral_only`, `oral_only`, `systemic_only`, `iv_only` |
| `form_note` | e.g. `"form unknown: alerted fail-safe"` when a condition could not be checked |
| `review_v` | `true` when a clinical doubt was settled by taking the higher grade |

## Sort order (deterministic)
`alerts`: grade (contraindicated, major, moderate, minor), then `mol_a`, `mol_b`, `line_a`, `line_b`. Applied by the API itself. `resolved`, `unresolved`, `no_interaction_data` follow request order. Same input + same table + same engine gives the same JSON (apart from `timing_ms`); keys are emitted sorted.

## Errors
Body: `{"error": "<message>", ...common fields}`. Messages name the offending field, never echo input values.
| status | when |
|---|---|
| 400 | body not JSON/UTF-8 (or NaN/Infinity); JSON nested deeper than 32 levels; any text that is not valid Unicode (`invalid text`, e.g. a lone surrogate); not an object; `items` missing or not a list; > 200 items; item not an object; `text` not a string, or an item with neither `text` nor `code`; bad/duplicate `line_id`; `code/form/route/dose` not string/null; bad `client_ref`; `context` not an object; bad `options`, `min_grade` (not one of the four strings) or `include_minor` (not a boolean); unknown field; chunked body; missing `q` on `/v1/resolve` |
| 401 | no/invalid key (no detail) |
| 404 | unknown path |
| 405 | wrong method for a known path, including HEAD and OPTIONS (`Allow` header set) |
| 414, 431, 501, 505 | URI too long, too many/large headers, unknown method, bad HTTP version: JSON body with the common fields |
| 411 | POST without `Content-Length` |
| 413 | body over 256 KB |
| 429 | rate limit; `Retry-After` header |
| 500 | internal failure; no result is produced (a last-resort handler guarantees a JSON 500 with the common fields; no request text is logged) |

## Versioning and the table
- One immutable table per process, loaded at start (a folder, or a single `.ddipack` file; see `DDIPACK-FORMAT.md`). Updating the table = starting a new process. `/v1/version` and the common fields show what is serving.
- **Pinning.** The service refuses to start without a pin unless `--no-pin-i-know` is given (staging only; it prints a loud warning and `/v1/version` shows `pinned:false`). Pins: `--expect-content-sha256 HEX` (env `DDI_TABLE_CONTENT_SHA256`) pins the table content; `--expect-file-sha256 HEX` (env `DDI_TABLE_FILE_SHA256`) pins the bytes of the `.ddipack` file. With any pin the pack is verified in full at start: the content digest is **recomputed from the rows** (about 8 s) and must equal the pin, the sidecar and the pack metadata, so a pack whose rows were changed and whose sidecar was rewritten is refused. A folder is checked file by file against RELEASE.json and its recomputed content digest.
- `refuted` mirrors RELEASE.json. Resolver and engine must load the same `table_id` or the service refuses to start.
- `api_version` changes only on a breaking change; new response fields are additive: ignore unknown fields.

## Request log (operator side)
One JSON line per authenticated/failed request to `--log` (default `~/ddi-staging/requests.log`, mode 0600): `ts`, `path`, `key_id`, `client_ref`, `status`, `n_items`, `n_resolved`, `n_unresolved`, `alerts_by_grade`, `context_present` (true/false only), `latency_ms`, plus for improving the table: `unresolved` (the unresolved item strings, drug text only, each cut to 80 characters, code for code-only lines), `no_data` (names of molecules with no table rows) and `no_row_pairs` (`[[mol_a, mol_b], ...]`, cross-line systemic pairs of resolved drugs for which the table has no row; capped at 200, `no_row_pairs_total` when cut). **Nothing else from the request is logged**: no other item text, doses, forms, or `context` content. The key itself is never logged, only `key_id`. Because drug lines can identify a person in combination, clients should not put identifiers in `text` or `client_ref`.

## Operating
- Keys: `python3 -m api.keys add --client NAME --keys FILE` prints a new key **once** (only its sha256 is stored); `python3 -m api.keys list --keys FILE`. Keys file: JSON list of `{key_id, sha256, client, created}`, mode 0600, outside the repository, default `~/ddi-staging/keys.json`; new keys are picked up without a restart; the service refuses to start if the file is missing or readable by others.
- Start: `python3 -m api.serve --table DIR|FILE.ddipack --keys FILE [--log FILE] [--rate R[:BURST]] [--expect-content-sha256 HEX] [--expect-file-sha256 HEX] [--no-pin-i-know] --host 127.0.0.1 --port N`; helper `scripts/ddi-staging.sh start|stop|status [--port N] [--table X] [--keys FILE] [--log FILE] [--rate R] [--expect-content-sha256 HEX] [--expect-file-sha256 HEX] [--no-pin-i-know]` (user process under `~/ddi-staging/`, first free port >= 18100).
- Startup verifies the table (see Pinning) and warms the indexes before it listens.
- Performance and per-process capacity (measured open-loop on a representative workload): `docs/product/api-perf.md`.
- Input handling: any request gets an answer. Bodies are capped at 256 KB, 200 items and JSON depth 32; malformed input is a 400, never a dropped connection.
