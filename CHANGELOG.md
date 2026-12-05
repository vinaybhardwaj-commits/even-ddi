# Changelog

## Unreleased

- Guides: [KNOWN-ISSUES.md](KNOWN-ISSUES.md) lists four more cases (nimesulide with an anticoagulant, domperidone with ondansetron, `Doxepin Tablet`, `Ondem`), and [docs/API.md](docs/API.md) says that a pair with no table row shows nothing and is not thereby safe.
- A brand listed without ingredients also answers "could not check" when written with a strength or short form words (`Inj Match 150mg`, `Match 150`).
- Checker fixes for table v1.1.4b: `Tab Iron 100mg` is read again; `Myo MR` typed without the hyphen answers "could not check"; `Doxepin Tablet` and the formulary items for NovoRapid and for 30/70 insulin check the second reading as well, flagged; a brand without ingredients is not read as a medicine that one of its words is only another name for.
- Table: the guides and the demo now use `ddi-table-v1.1.4b-2933a696`. Some lines answer differently than with table v1.0.5: see [docs/TABLE.md](docs/TABLE.md) and [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
- A one-command demo page on your own computer: see [DEMO.md](DEMO.md). Interaction answers do not change.
- Guides: the worked example in [docs/INTEGRATION.md](docs/INTEGRATION.md) sends the generic name first, and a `code` only when it is in the loaded formulary.
- Version: every reported version is `1.0.1` (service `ddi-api-1.0.1`).
- Items may carry `generic_name` and `brand_name`. When either is given, `text` is not read. `resolved[]` may carry `resolved_by` and `code_unknown`.
- A known `code` sent with a name that points to another drug is no longer decided by the code: the line is not checked, reason `sources_disagree`.
- If `generic_name` and `brand_name` name different ingredients, both sets are checked and the line carries `sources_disagree`.
- Every `unresolved` entry carries `did_you_mean` (at most 5 names, spelling suggestions included). They are never checked.
- Every unresolved `resolved[]` entry carries the new field `candidate_sets`: at most 5 `{"mol_ids", "names"}` readings. `candidates` keeps its v1.0.0 shape and place.
- A brand or formulary item name whose products share only some ingredients has the shared ones checked; the line carries `partly_checked` and each other ingredient is listed as not checked (`not_in_every_product`).
- A line with candidate sets that was reported as `no_match` is now `ambiguous`.
- More product names are read: a brand name is matched with one trailing form word removed, when every product of that name has the same ingredients.
- More lines answer "could not check" instead of a guess: a name that loses a word when tidied (such as `S amlodipine`), a brand whose ingredients are not listed, an item name that its own generic text contradicts, and stray salt words.
- A text sent with a code is read part by part; a part that cannot be read is listed as not checked.
- More `route` spellings are understood. A timing note such as "after food" is not read as a route.
- One alert per pair of lines and pair of drugs when the table holds a drug under two ids; the alert carries `merged_ids`. Tables v1.0.5 and v1.1.4b mark no such ids.
- `form_note` on an oral-only, solid-oral-only or intravenous-only pair names the drug whose form is unknown.
- Service: an optional count of unrecognised names, off unless `DDI_UNRECOGNISED_LOG` is set. See [docs/API.md](docs/API.md#the-unrecognised-name-log-operator-how-to).
- KNOWN-ISSUES.md is rewritten for v1.0.1 with table v1.1.4b.
- Demo page: a line not checked because code and name disagree says so.
- Container: the service image stops on `SIGTERM`.
- Repository: `keys/`, `tables/` and other files made by following the guides are ignored by git and by the repository scan.
- Not in this version: `new_items` and `active_items`, and an item `group` label (planned for a later version).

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
- Planned for a later version: `new_items` and `active_items`, and an item `group` label. See [docs/ROADMAP-V2.md](docs/ROADMAP-V2.md).
