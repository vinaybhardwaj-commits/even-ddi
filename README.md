# ddi-checker

A standalone drug-drug interaction checker. It takes raw drug lines (or formulary codes) and returns graded interaction alerts, duplicate-ingredient warnings, and an explicit "unresolved" for any name it cannot resolve. Python standard library only (>= 3.10). No network, no model, no database server, no other service.

It is made of: `resolver/` (names to ingredients), `engine/` (pairs to alerts), `api/` (HTTP, keys, rate limit, request log), `ddipack/` (the single-file table format), `shadow/` (offline replay of real lines against a table), `deploy/` (Dockerfile, systemd unit template), `tests/`, `docs/product/`.

## Run it (one command)

You need this repo, one table file with its sidecar, and a keys file.

```
python3 -m api.keys add --client myclient --keys /path/keys.json      # prints the key once; keep the file outside the repo
scripts/run.sh --table /path/ddi-table-vX.Y-xxxxxxxx.ddipack --keys /path/keys.json --port 18100
curl -s http://127.0.0.1:18100/v1/health
curl -s -H "Authorization: Bearer $KEY" -d '{"items":[{"text":"Tab Warfarin 5mg"},{"text":"Ecosprin 75"}]}' http://127.0.0.1:18100/v1/check
```

`scripts/run.sh` checks the table file against its `.sha256` sidecar and **refuses to start** on any mismatch. It binds 127.0.0.1. Put a TLS reverse proxy in front for remote clients.

**Table swap / rollback:** stop, start with another `.ddipack` + sidecar. No code change. Every answer carries `table_version` and `engine_version`.

**Container:** `deploy/Dockerfile` (see its header). The container binds 0.0.0.0 inside only, because the image sets `DDI_IN_CONTAINER=1`; outside a container the API refuses any host except 127.0.0.1/localhost.

**systemd:** `deploy/ddi-checker.service` is a template for a future host. Nothing installs it.

**Proof it stands alone:** `scripts/clean-box-test.sh` (see `docs/product/CLEAN-BOX-PROOF.md` where present).

## Test

```
python3 -m unittest discover -s tests -t .
```
Offline. Tests that need a real table skip with a printed reason unless `DDI_TABLE_DIR` points at a table folder.

## Docs
`docs/product/`: API contract, run book, table format, table rebuild, sign-off, resolver and engine notes.
