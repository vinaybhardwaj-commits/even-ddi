STATUS: RELEASED v1.0.0 with table ddi-table-v1.0.5-be889b9e.

# DDI checker

**Read [KNOWN-ISSUES.md](KNOWN-ISSUES.md) first.** v1.0.0 is for integration and testing. Do not switch it on for live prescribing until KNOWN-ISSUES.md is empty (v1.0.1).

A drug-drug interaction lookup for EMRs and pharmacy systems. It runs as a service, as a container, as a Python library or as a command.

**Known not to work yet.** Shortened brand names (for example a brand's first word with a strength) often answer *could not check*. Some brand names await a pharmacist's confirmation and also answer *could not check*. The checker never guesses: a line it cannot read is listed, not matched.

## Which way suits whom

| If you are... | Use | Start at |
|---|---|---|
| Serving many client systems, or an EMR that is not written in Python | **The service** (HTTP API), or **the container** (the same service in Docker) | [INSTALL.md](docs/INSTALL.md), Part A or Part B |
| A Python system, or a batch job | **The library**: `from ddi_checker import open_checker`, then `Checker.check(dict)` | [INSTALL.md](docs/INSTALL.md), Part C |
| Anything else (a script, or a program in any language) | **The command**: `ddi-check --table <table> --expect-content-sha256 <sha> [file or -]` reads a JSON request and prints the JSON answer | [INSTALL.md](docs/INSTALL.md), Part C |

**No alert does not mean safe: lines the checker could not check are listed, and must be shown.**

All four give the same answer for the same request. They use the same engine and the same table file, and they refuse the same wrong table. Every answer says which table and engine produced it. (`engine_version` is `1.0.0` for the library, `ddi-check` and the service, from an installed package or from a clone; the container shows the value it was built with.)

- You send it the drug lines of a prescription. You get back graded interaction alerts, and two lists of lines it did **not** check (`unresolved` and `no_interaction_data`). The request and the answer are the same in all four ways.
- It is a lookup in one table file. It has no model, no GPU and no database server.
- It needs no internet at run time. A request never makes an outbound call.
- It does not know who your patients are and has no patient field. Its request log keeps the text of drug lines it could not read, so do not put patient identifiers in a drug line.
- The grades come from the table. The service never changes a grade.

## What it is not

- It is **not a dosing checker**. v1 does not look at dose, age, kidney function or QTc (a heart-rhythm measurement on the ECG).
- It is **not an allergy checker**.
- It is **not patient-specific**. The same two drugs give the same answer for every patient.
- It is **not a replacement for a pharmacist's judgement**. It is one safety net at the point of prescribing. It only checks the drug lines it is sent.
- **No alert does not mean safe.** If the checker cannot read a drug name, or knows the drug but has no interaction data for it, it lists that line as *not checked*. Your EMR must show those lines. A line marked *not checked* was not compared with anything.
- It can set a pair aside without an alert (for example a skin cream with a tablet). Those pairs are listed in `suppressed_pairs` for a pharmacist. That is never "no interaction".

## Clinical decisions this release implements

These are decisions of the first deploying hospital's clinical lead (3 Dec 2026).

- **Fail closed.** If the checker does not answer, the prescription is held until it does.
- **Alert levels.** `contraindicated`: stop and type a reason. `major`: a pop-up to acknowledge. `moderate`: a notice that does not interrupt. `minor`: hidden unless asked for.
- **Oral and skin NSAID together:** a quiet notice (`same_class_topical`, level `info`), not a warning.
- **Sulfonylurea with insulin:** `moderate`.
- **A line the checker could not check:** a non-interrupting notice naming the line and its candidate names where given. The prescription can be submitted; the client stores that the line was unchecked. If the checker does not answer at all, the prescription is held (fail closed), unlike a line it could not check.
- **Two systemic NSAIDs:** `major`. Ketorolac with another NSAID: `contraindicated`.

## Known limits of v1.0.0

Among one hospital formulary of 2,174 items, 389 leave some part of the line unchecked: 126 systemic medicines, 118 supplements or nutrition products (vitamins, minerals, protein and feeds, probiotics, herbal), 114 topical products or devices (skin, eye, ear, nose, mouth, vaginal and rectal local forms, dressings, devices, IV fluids without a drug), 29 vaccines or immunoglobulins, and 2 other items (non-drug or unknown).

The main reasons, in plain words: the name could be read as more than one ingredient combination (ambiguous); the name was recognised but no interaction data exists for that ingredient (name only, no pairs); the item has no readable ingredient or its name is not recognised; one component is not something that can be checked (for example a plant extract or a non-drug filler).

The 20 most important systemic medicines among them:

1. Insulin products whose name does not say which insulin (e.g. Apidra Solostar, Human Actrapid): recognised by name, no interaction data.
2. Ramipril + hydrochlorothiazide (Cardace H): the name matches more than one combination.
3. Aspirin (Disprin): the name matches more than one product.
4. Itopride + rabeprazole (Veloz IT): the name matches more than one combination.
5. Tramadol + paracetamol (Ultracet, Ultranise): the name matches more than one combination.
6. Hydralazine + isosorbide dinitrate (Isolazine): the name matches more than one combination.
7. Thiocolchicoside + aceclofenac + paracetamol (Neorelax MR): the name matches more than one combination.
8. Phenylephrine + chlorphenamine + dextromethorphan cough syrup (Asthakind DX): one part recognised by name only, no interaction data.
9. Dextromethorphan + chlorphenamine cough syrup (Ascoril D Plus): one part has no interaction data and one component cannot be checked.
10. Glimepiride + metformin (Glimestar M1): the name matches more than one combination.
11. Biphasic human insulin, isophane + soluble (Mixtard, Human Mixtard): the name matches more than one product.
12. Tadalafil + dapoxetine (Duraplus): one part recognised by name only, no interaction data.
13. Aspirin + calcium carbonate + citric acid (Disprin effervescent): the name matches more than one combination.
14. Mefenamic acid + tranexamic acid (Trapic MF): the name matches more than one combination.
15. Pregabalin + duloxetine (Pregaba D): the name matches more than one combination.
16. Amlodipine + hydrochlorothiazide (Amlong H): the name matches more than one combination.
17. Alfuzosin + dutasteride (Alfusin D): the name matches more than one combination.
18. Losartan + amlodipine (Amlozaar): the name matches more than one combination.
19. Aspirin + clopidogrel (Deplatt A): the name matches more than one combination.
20. Norfloxacin + tinidazole (Norflox TZ RF): the name matches more than one combination.

Four rules hold regardless:

1. Whatever cannot be checked is returned in `unresolved[]` with a reason. It is never reported as "no interaction".
2. Combining several sources, and `sources_disagree`, can add an alert; they never remove one.
3. A line is treated as local (skin, eye, ear and so on) only when its form is known.
4. A newer table follows: items left unchecked here are expected to be resolved as the table is extended.

**Newer table.** A newer table (v1.1) follows within hours as a second table asset. To swap it in, download the `.ddipack` and its `.sha256` and verify them (INSTALL A4), then restart the service with `--table` set to the new file and the new `content_sha256` as the pin. For the library or `ddi-check`, pass the new path and the new pin. It runs on `ddi-api-1.0.0`: no code change. To roll back, do the same with the v1.0.4 file (`ddi-table-v1.0.4-00ec364c`) and its pin.

## Quick start: the service (about 5 minutes)

For the library and the command, see [docs/INSTALL.md](docs/INSTALL.md), Part C.

You need Linux (Ubuntu 22.04 or newer is what the guides were run on) with `git`, `curl` and Python 3.10 or newer. No other packages.
You also need one table file (see [docs/TABLE.md](docs/TABLE.md)). The step-by-step version of
this page, with the output you should see, is [docs/INSTALL.md](docs/INSTALL.md).

```bash
# The repository is public, so no login is needed. Questions go to the repository's Issues page (public: no patient data).
git clone https://github.com/vinaybhardwaj-commits/even-ddi.git
cd even-ddi

# 1. Get the table: three files from the GitHub Release tagged table-<table-id>.
#    Put them in ./tables/. Example for table v1.0.5, the current one when this page was written (check the Releases page for a newer one). Uses curl only:
mkdir -p tables
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.0.5-be889b9e
for f in ddi-table-v1.0.5-be889b9e.ddipack ddi-table-v1.0.5-be889b9e.ddipack.sha256 RELEASE.json; do
  curl -fL -o "tables/$f" "$B/$f"
done

# 2. Make an API key. It is printed once. Keep it.
mkdir -p keys
python3 -m api.keys add --client my-first-client --keys keys/keys.json

# 3. Start the service (leave it running; it prints one line when it is ready).
scripts/run.sh --table tables/ddi-table-v1.0.5-be889b9e.ddipack --keys keys/keys.json --port 18100
```

In a second terminal:

```bash
curl -s http://127.0.0.1:18100/v1/health
curl -s -H "Authorization: Bearer <your-key>" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Warfarin 5mg"},{"text":"Tab Aspirin 75mg"}]}' \
  http://127.0.0.1:18100/v1/check
```

The second call returns one `major` alert (aspirin with warfarin; Tab Aspirin 75mg is aspirin 75 mg). Also read `unresolved` and `no_interaction_data` in the answer: an empty `alerts` list is only reassuring when both are empty.

Words: a **sha256 checksum** is a 64-character fingerprint of a file; if one byte changes, the fingerprint changes. To **pin** a table is to give the service the fingerprint from the release page, so that it refuses any other table.

## Map of the repo

| Path | What is in it |
|---|---|
| `api/` | The HTTP service: routes, API keys, rate limit, request log. |
| `resolver/` | Turns a drug line ("Tab Dolo 650") into ingredients. |
| `engine/` | Turns ingredients into graded alerts, duplicates and notes. |
| `ddipack/` | Reads and checks the single-file table format. |
| `shadow/` | Offline replay of past prescriptions against a table. |
| `scripts/run.sh` | The one command that starts the service safely. |
| `deploy/` | `Dockerfile` and a `systemd` unit template. |
| `docs/` | The guides below. |
| `v2/` | Empty for now. The model-based version is a plan only. |
| `tests/` | Offline tests. Run with `python3 -m unittest discover -s tests -t .` See "Running the tests" below. |

The table is **not** in git. It is a file attached to a GitHub Release.

## The guides

1. [docs/INSTALL.md](docs/INSTALL.md): from an empty Ubuntu machine to a first answer, with expected output, for each way: service, container, library and command.
2. [docs/HOSTING.md](docs/HOSTING.md): machine size, keys, TLS, monitoring, logs, table update and rollback, "it will not start".
3. [docs/API.md](docs/API.md): every endpoint, field and error, with curl, Python and JavaScript.
4. [docs/INTEGRATION.md](docs/INTEGRATION.md): where to call it in a prescribing flow, shadow mode, rollout, alert fatigue.
5. [docs/TABLE.md](docs/TABLE.md): what the table is, what the grades mean, how a new table is released.
6. [docs/ROADMAP-V2.md](docs/ROADMAP-V2.md): the model-based version. Not built.
7. [CHANGELOG.md](CHANGELOG.md).

## Running the tests

```bash
python3 -m unittest discover -s tests -t .
```

Some tests need the table. Give them the `.ddipack` file you downloaded:

```bash
DDI_TABLE_DIR=/path/to/table.ddipack python3 -m unittest discover -s tests -t .
```

`DDI_TABLE_DIR` may be the `.ddipack` file (a team has no other copy of the table); the tests unpack it into a private temporary folder for the run. Without it, the tests that need the table are **skipped, not passed**: unittest prints `skipped=N`, and a skipped test has checked nothing. Measured on this tree (Python 3.10, table v1.0.4, about 4 minutes with the table):

| Run | Result |
|---|---|
| no table | `Ran 517 tests ... OK (skipped=149)` |
| `DDI_TABLE_DIR` = the v1.0.4 `.ddipack` | `Ran 521 tests ... OK (skipped=56)` |

The 56 that remain are skipped on purpose; `-v` prints the reason for each. They need other table releases (v1.0.1, v1.0.3 and so on), a table unpacked under `data/tables/`, or a list of formulary items, which a clone does not hold. A run with the table that shows an error or a failure is wrong.
