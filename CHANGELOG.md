# Changelog

## 1.0.0

First version.

- Service: `POST /v1/check`, `GET /v1/resolve`, `GET /v1/health`, `GET /v1/version`. API version `v1`.
- Every answer carries `table_version` and `engine_version`.
- Grades: `contraindicated`, `major`, `moderate` in `alerts`. `minor` only in `information`, and only when you ask (`include_minor`).
- Unresolved drug names and drugs with no table rows are returned as such. They are never silently dropped.
- Table: one `.ddipack` file per release, shipped as a GitHub Release asset. Current table: `ddi-table-v1.0.5-be889b9e`.
- Start-up refuses a table that does not match its published checksum.
- Local products (eye drops, creams, gels) do not raise alerts, but only when the service knows the form is local and every ingredient acts locally. Otherwise the alert stays. See [docs/API.md](docs/API.md).

- Three more ways to run it, with the same engine, table and answers: the container, the Python library (`from ddi_checker import open_checker`; `Checker.check(dict)`, `Checker.check_status(dict)`) and the command `ddi-check` (exit 0, 2 for a refused request, 3 for a refused table, 1 otherwise). The table must be pinned in all four. See [docs/INSTALL.md](docs/INSTALL.md).
- Each alert has an `alert_id`: `a2-` and the first 16 hex digits of the SHA-256 of `[2, mol_a, mol_b, grade, action, action_text, form_condition, form_known_a, local_kind_a, form_known_b, local_kind_b]` (compact JSON; the last four are the `form_known` and `local_kind` of the two lines). `id` is unchanged.
- An item may carry `status` (`active`, `prn`, `stopped`, `planned` or `held`), `start` and `stop` (ISO 8601). They are echoed in `resolved[]` as `item_status`, `start` and `stop` (`status` there is the service's own resolved/unresolved flag) and have no effect on the check. `line_id` is 1 to 128 characters.
- Each `resolved[]` entry has `form_known` and `local_kind`.
- Planned for v1.0.1: `new_items` and `active_items`, and an item `group` label. See [docs/ROADMAP-V2.md](docs/ROADMAP-V2.md).
