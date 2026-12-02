# DDI checker run book

The checker is a **standalone product** (ORDER 071a): its own repo, resolver, table, engine, API, tests, docs and deployment. It needs no other Even service at run time. Clients (CDMSS, an EMR, pharmacy, a script) are all equal callers (CLIENT-INTEGRATION-NOTE.md).

How to read this page: statements without a mark were checked against code on branches api-v1 `f1cb94b` (which merges pack-v1, engine-v1, resolver-v1), tests-v1 `028cfc3` and pack-v1 `6a846d8`. **PENDING** = ORDER 071 / PRODUCT-INTERFACES v1.2 requires it but no branch has it yet; the text below is then the requirement, not behaviour. Do not run a PENDING command expecting it to exist.

## 0. Facts about the table
- CURRENT = `ddi-table-v1.0-2a67417c`: 187,548 pairs, 376 signed, refuted PASS (refuter 20:46 IST 2 Dec; `REFUTATION.md` in the folder). Created 20:32 IST.
- `action_missing`: in v1.0 most `contraindicated` and `major` rows have an empty `action` (455 of 508 contraindicated, 39,057 of about 39,700 major; one contraindicated and 123 major rows have action `none`). The refuter flagged that the engine must not show "no action" on these. How the engine marks them (`action_missing`): PENDING, no branch has that field. Until it lands, treat an alert whose `action` is empty or `none` as "grade stands, no action text from the table".
- Local forms (v1.2, ORDER 076b): local kinds are skin, eye, ear, nose, mouth_throat, vaginal, wound; inhaled, rectal, transdermal are systemic. A local line raises no interaction alert except the 5 exceptions (eye beta-blockers with verapamil/diltiazem/systemic beta-blocker/digoxin; miconazole oral gel or vaginal with warfarin/acenocoumarol; brimonidine eye with an MAOI incl. linezolid/methylene blue; phenylephrine eye with an MAOI; vaginal/transdermal estrogens as systemic). Exception alerts carry a `form_note` naming the exception. The branch code (engine-v1 `01a3a30`) implements the v1.1 local-route rule with its own default exception list and reads `local_route_exceptions.csv` if the table has one; the v1.2 kinds (nose, mouth_throat, wound) and duplication levels `info`/`warning`: PENDING, verify on the engine before relying on them. Every pair skipped for a local line is listed in `suppressed_pairs` and counted in `suppressed`, so nothing disappears silently.
- Table file: a single `.ddipack` per release (DDIPACK-FORMAT.md, `git show pack-v1:docs/product/DDIPACK-FORMAT.md`). Identity is `content_sha256`, not the file sha. A pack of the v1.0 table has not been recorded in any document I could read; build it (section 3) and record its sha.
- Service loads: the service on api-v1 still takes a table FOLDER (`--table DIR`). Loading a `.ddipack` in the service, and `table_version` / `engine_version` in answers: PENDING (api round 2). `ddipack.source()` reads a folder, pointer file or pack with the same interface, so the switch should be mechanical.

## 1. Deploy
Requirement (071c3): one command brings the service up from the repo plus the table file on a clean Linux box, with no dependence on t4 paths; a table swap needs no code change.
- **The one command** (any Linux box with bash and python3 >= 3.10; nothing else of ours): `scripts/run.sh --table FILE.ddipack --keys FILE [--port N] [--host H] [--log FILE] [--rate R[:BURST]] [--expect-content-sha256 HEX]`. It checks the table file against its `FILE.ddipack.sha256` sidecar and **refuses to start (exit 2)** on a missing sidecar, a file-sha mismatch, a sidecar `content_sha256` that differs from the one stored in the pack, or a differing `--expect-content-sha256` / `DDI_TABLE_CONTENT_SHA256` pin. Then it runs the API in the foreground under `python3 -I`. Pin the `content_sha256` published by the knowledge side for the table you mean to run; without a pin the sidecar's value is used, which only catches corruption.
- **Table swap / rollback:** stop the service, start it with another pack + sidecar (container: another mount). No code change; `GET /v1/version` shows `table_version`. Rollback = start with the previous pack.
- **Container:** `deploy/Dockerfile` (python:3.12-slim, non-root uid 10001, table and keys are mounted, never in the image). `DDI_IN_CONTAINER=1` is set by the image so the service binds `0.0.0.0` inside the container; publish the port on 127.0.0.1 or behind your TLS proxy. Outside a container the API still refuses any host except 127.0.0.1/localhost. The keys file must be mode 0600 and readable by the uid the container runs as (`--user "$(id -u):$(id -g)"` or chown to 10001). At start the service writes the table to a private temp dir (about 150 MB, `/tmp` must be writable).
- **systemd:** `deploy/ddi-checker.service` is a template for a future host (not installed anywhere): fill in the three paths, install, `systemctl enable --now`.
- **Proof:** `scripts/clean-box-test.sh` (clone, fresh temp dir, `env -i`, swap and rollback, refusals, no build-host path in any log) and `docs/product/CLEAN-BOX-PROOF.md`.
- What exists now (staging on t4 only, localhost only):
  ```
  scripts/ddi-staging.sh start  [--port N] [--table DIR]
  scripts/ddi-staging.sh stop
  scripts/ddi-staging.sh status
  ```
  A nohup user process of `python3 -m api.serve --table DIR --host 127.0.0.1 --port N`. State in `${DDI_STAGING_HOME:-$HOME/ddi-staging}/` (`ddi-api.pid`, `ddi-api.log`, `ddi-api.port`). Port: `--port`, else first free from 18100. Table: `--table`, else `DDI_TABLE_DIR`, else the table named in `data/tables/CURRENT`; it refuses a folder without `RELEASE.json` (exit 2). `start` waits for `/health` (failure: exit 1, see log). `status` prints pid, port and the health body (exit 3 when down). The server refuses any host except 127.0.0.1/localhost.
- Start-up runs a warm-up (3 throw-away requests) so lazy indexes are built before the first real call. Cold load measured 1.2 s on the v0.9 staging table; the resolver's own target of < 1 s was not met (1.10 s best) and the engine took about 1.3 s. Expect a start of a few seconds.
- Production hosting is V's morning decision. Tonight it runs as staging on t4 only.

## 2. Checks after start (health, version)
```
curl -s http://127.0.0.1:<port>/health
```
Exists: `{"status":"ok","table_id","refuted","pairs","signed","loaded_at","service_version"}`. Healthy = 200, `status` ok, `table_id` is the one you meant, `pairs` and `signed` equal RELEASE.json counts (187,548 and 376 for v1.0), `refuted` true for anything production-bound (staging may say false).
`GET /v1/version` showing table_id, content sha, `table_version`, `engine_version`: **PENDING** (no `/v1` routes on api-v1; today the routes are `/check` and `/health`). After a swap, the proof the right table is live is `/health` plus the golden pack; once `/v1/version` exists the content sha it shows must equal the pinned one.
Probe: `POST /check` for one row of that table's `signed_set.csv` must alert at `signed_grade`.

## 3. TABLE UPDATE AFTER A V SIGN-OFF
Order (071c4). Each step has a gate; stop on the first failure.
1. **Knowledge track publishes** `data/tables/<id>/` with `RELEASE.json` last (immutable after). The sign-off itself is in SIGNOFF.md; product never edits a grade.
2. **Refuter PASS**: the table folder holds `REFUTATION.md` with `VERDICT: PASS` (as v1.0 does). No PASS, no further step.
3. **CURRENT** names the new id (`data/tables/CURRENT`, one line). Written by the knowledge track, never by the product.
4. **Build the pack**: `python3 -m ddipack.build --table data/tables/<id> --out dist/<id>.ddipack` (writes `<id>.ddipack.sha256` with `file_sha256` and `content_sha256`). It refuses a missing or mismatching file listed in RELEASE.json, a folder name that differs from `table_id`, and ragged rows.
5. **Verify, full, against the expected content sha**: X comes from the PUBLISHED FOLDER, not from the pack or its sidecar:
   ```
   python3 -c "import ddipack; X=ddipack.canon.content_digests(ddipack.source('data/tables/<id>'))[0]; print(X)"
   python3 -c "import ddipack; ddipack.open('dist/<id>.ddipack').verify(full=True, expected_content_sha256='<X>')"
   ```
   About 7 s on the 185,790-pair table. Also check `refuted` true and `release['counts']` match the files.
6. **Golden pack green** on that table (section 6 gives the commands). Every row of the table's `signed_set.csv` must alert at its signed grade (see exception for regulator-raised rows in SIGNOFF.md). Red = no swap.
7. **Swap with the pinned content sha**: record X in the service config (outside the repo), start the service on the new pack (stop, start; no hot reload). The service must refuse to start when the pack's content differs from the pin (`ddipack.source(path, expected_content_sha256=pinned)`). Service-side pin and pack loading: **PENDING** (api round 2); until then start with `--table data/tables/<id>` after step 6.
8. **`/v1/version` shows it** (PENDING); today `/health` `table_id`. Then re-run the probe and note in STATUS: old id, new id, content sha, golden result, time.
The pack directory must not be writable by the service user (packs open `immutable=1`).

## 4. ROLLBACK to the previous table
No code change. Keep, for the table currently serving, its `.ddipack`, its sidecar and its pinned content sha (store them next to the new ones; never delete, move to `_to_delete/` if space is needed).
1. Stop the service.
2. Start it with the previous pack (or previous folder today) and its pinned content sha.
3. `/health` `table_id` must be the old id (`/v1/version` once it exists); run the probe.
4. Tell the knowledge track which id failed and why. Do not edit or re-publish the failed table; do not move `data/tables/CURRENT` from the product side.

## 5. Unresolved names: the service says so, never silent
Every `/check` answer lists each line it could not resolve and never checks it for interactions:
- `resolved[]` holds one entry per request line including unresolved ones (`status` unresolved, `unresolved_reason` one of `non_drug`, `no_match`, `empty`, `ambiguous`).
- `unresolved[]` = `{line_id, text, reason}`. A clean `alerts` list is not a clearance for those lines.
- Every ingredient carries its `match` tier; `fuzzy` is lower confidence. A combination with one unknown part is unresolved as a whole, never a partial ingredient list.
- `no_interaction_data[]` (resolved molecules that have no pair row against another line, so "no data" is told apart from "checked, none"): **PENDING**; it is not in the api-v1 contract. When it lands, a resolved pair absent from `pairs.csv` is reported there, not as a silent empty list.
- Logging unresolved names for v2 (the knowledge track's next alias round): the request log is **PENDING** (see section 8). Today `api/server.py` writes no request log at all.
Ops rule: unresolved names are data for the next table, not an incident. Pass the ranked list to the knowledge track; do not add product-side aliases.

## 6. Tests and the golden pack
- Unit and contract tests: `python3 -m unittest discover -s tests -t .` (offline; real-table tests discover `DDI_TABLE_DIR`, else `data/tables/CURRENT`, else STAGING, else newest v0.9 and skip with a reason if none).
- P4 packs (tests-v1, `tests/product/`): T1 golden (every signed row, both name orders, resolver-fed), T2 property, T3 load, T4 real-line pairs. Runner `tests/product/run.py`; results page `docs/product/P4-RESULTS.md` (its committed run was on the v0.9 table with a FAKE api and resolver: "validates the packs, not the product"). Exact invocation: read `tests/product/run.py --help` on tests-v1; a run on v1.0 with the real api: PENDING.
- A signed-pair failure is a safety failure: do not swap; do not patch grades.

## 7. API keys
Requirement (071c2): API-key auth, per-client keys kept outside the repo. **PENDING** on api-v1 (no auth in `api/server.py`; it is loopback only). Rules that hold now, and must hold when it lands:
- Create: one key per client, random, generated on the host, written to a keys file under the service's own config directory (not in the repo, not under `data/`). Give the client its key once.
- List: show client name, created date, last used, and a key id or prefix; never the full key.
- Revoke: delete or disable the client's entry and restart or reload as the release lane specifies. Revoke on any suspicion of leak; issue a new one.
- Keys never in the repo, in `.bc/`, in STATUS, in chat, or in logs. Request logs carry the client name or key id only.
The commands for create/list/revoke: PENDING (release lane / api round 2). Do not invent them.

## 8. Rate limit and request log
- Rate limit: required (071c2); **PENDING**, not in api-v1. Existing limits: body 256 KB, 200 items per request, unknown request fields rejected.
- Request log: required content = time, client id, route, status, item count, `table_id`, timing, plus the NAMES of unresolved items (those are drug lines, not patient data). No other item text, no dose text, no request bodies. The request has no patient fields (drug lines plus an optional opaque client reference). **PENDING**; today `log_message` is a no-op and nothing is logged by the HTTP layer, so the staging log holds only start-up output and tracebacks.

## 9. Failed health check
First match wins.
- Connection refused / no process: `status`, read `ddi-api.log`, restart once; if it dies again, roll back (section 4).
- Wrong `table_id`: wrong table passed; restart on the intended one.
- Start-up error about a missing file or `RELEASE.json`, or resolver and engine table ids differ (the service refuses to start): the folder is incomplete. Serve the previous table.
- `pairs` or `signed` differ from RELEASE.json, or the pack fails `verify()` / the pinned sha: corrupt or edited. Roll back; report the mismatch.
- `refuted` false where true was required: switch to the table named in `data/tables/CURRENT`.
- Probe does not alert at the signed grade: safety failure. Take the service out of use, roll back, escalate. Never fix by editing a grade.
- Slow: section 10. Do not roll back for latency alone unless it breaches widely.

## 10. Speed: targets and measurements
Targets: engine p99 < 10 ms; resolver p50 < 2 ms and p99 < 10 ms per line; p99 < 25 ms over HTTP; cold load < 1 s; byte-identical output for the same input and table.
Tools: `python3 scripts/ddi_api_perf.py --table DIR --n 2000 --items 10 --out F.md` (HTTP; `--items 15` for 15 lines), `python3 -m engine.perf --table DIR --out F.md`, `python3 -m resolver.report --table DIR`.
Measured so far (staging tables v0.9 and v0.95, NOT v1.0; none yet on v1.0): HTTP, 2000 x 10 lines, v0.9: p50 1.02, p95 1.88, p99 3.46 ms, cold load 1203 ms. Engine, v0.95, 10000 prescriptions: p99 0.786 ms, cold load min 1293 ms. Resolver, v0.9: worst-case set (typos and garbage) p99 8.05 ms; cold load 1.10 s (target not met), 3.04 s more for `warm()`. Host load average was about 11 on 12 cores when the resolver was measured. Re-run all three on `ddi-table-v1.0-2a67417c` and add the table_id next to each number.
