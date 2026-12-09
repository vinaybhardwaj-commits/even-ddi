V7.0.0: adds the optional Data Requisite parts (monograph, search, DR products in /v1/check, constituent map, DR overlay). See docs/API.md, section "V7.0", and CHANGELOG.md.

STATUS: v1.0.1 with table ddi-table-v1.1.4b-2933a696, for integration and testing only. The last released version is v1.0.0, with table ddi-table-v1.0.5-be889b9e.

# DDI checker

**Who this is for:** anyone who wants to try, install or connect the drug-interaction checker.
**What you will have at the end:** you will know what it does, and which page to open next.

A drug-drug interaction (DDI) is a pair of medicines that can cause harm when taken together.

## Start here

| I want to... | Open |
|---|---|
| **Next version: see it working on my own computer (about 5 minutes).** The released v1.0.0 does not have the demo command yet. | **[DEMO.md](DEMO.md)** |
| **Know what is wrong in this release** | **[KNOWN-ISSUES.md](KNOWN-ISSUES.md)** |
| Try the service on a Linux computer | [Quick start](#quick-start-the-service), below |
| Install it for another system to call | [docs/INSTALL.md](docs/INSTALL.md) |
| Run it for real users | [docs/HOSTING.md](docs/HOSTING.md) |

**v1.0.0 and v1.0.1 are for integration and testing. Do not switch either on for live prescribing until KNOWN-ISSUES.md is empty.**

**No alert does not mean safe.** Lines the checker could not check are listed. Your system must show them.

## What it does

- You send it the medicine lines of a prescription.
- It sends back alerts, each with a grade (how serious it is).
- It also lists the lines it did **not** check (`unresolved` and `no_interaction_data`).
- It looks everything up in one table file. The table is the file that holds all the interaction knowledge.
- It needs no internet while it runs. It uses no AI model, no special graphics hardware and no database server.
- Its patient fields are optional and are never logged. It does keep the text of lines it could not read in its log. Never put a patient's name or number in a medicine line.
- It never changes a grade.

## What it is not

- It does **not** check dose or heart rhythm. Kidney, liver and age statements from labels are shown as `dose_advice` for some medicines only; potassium, sodium, diagnoses and vitals are accepted and not used.
- Allergies, pregnancy, lactation and older-age criteria are checked only by the unreviewed V4 candidate layers ([docs/V4.md](docs/V4.md)).
- Interaction alerts do **not** look at the patient. The same two medicines give the same alert for everyone.
- It does **not** replace a pharmacist.
- It may set a pair aside without an alert, for example a skin cream with a tablet. Those pairs are listed in `suppressed_pairs` for a pharmacist.

## Known not to work yet

Many shortened brand names answer *could not check*.
Some brand names wait for a pharmacist to confirm them. They also answer *could not check*.
The checker never guesses.
In the next version (v1.0.1), a medicine that every product of such a brand or formulary item name shares is checked, and the others are listed as not checked.
The full list is in [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
The kinds of line it cannot check are counted in [Known limits](#known-limits-of-v100), below.

## Four ways to run it

| If you are... | Use | Start at |
|---|---|---|
| Connecting several systems, or a system not written in Python | **The service**: a program that answers requests over the network (HTTP) | [docs/INSTALL.md](docs/INSTALL.md), Part A |
| A team that deploys with Docker | **The container**: the same service in a sealed box run by Docker | [docs/INSTALL.md](docs/INSTALL.md), Part B |
| A Python program | **The library**: the checker inside your own program | [docs/INSTALL.md](docs/INSTALL.md), Part C |
| Writing a script in any language | **The command** `ddi-check`: a request file goes in, an answer comes out | [docs/INSTALL.md](docs/INSTALL.md), Part C |

All four use the same engine and the same table file.
All four give the same answer for the same request.
All four refuse a wrong table.
Every answer names the table and the engine version that produced it.

## Alert levels

These are decisions of the first deploying hospital's clinical lead (3 Dec 2026).

| Situation | What the prescribing system does |
|---|---|
| `contraindicated` (never give together) | Stop. The prescriber types a reason. |
| `major` | A pop-up the prescriber must acknowledge. |
| `moderate` | A notice that does not interrupt. |
| `minor` | Hidden unless asked for. |
| A line the checker could not check | A notice naming the line, with suggested names where given. The prescription can be submitted. Store that the line was unchecked. |
| The checker does not answer at all | Hold the prescription. This is called "fail closed". |
| A tablet and a skin product of the pain-killer class NSAID together | A quiet notice (`same_class_topical`, level `info`). |
| Two NSAID pain-killers that act on the whole body | `major`. Ketorolac with another NSAID: `contraindicated`. |
| A sulfonylurea (a diabetes tablet) with insulin | `moderate`. |

## Quick start: the service

This starts the service and asks it one question.
The outputs below are real. They are from Linux (Ubuntu 22.04) with table v1.1.4b.
Your key, key id, user name and times will differ.

macOS: not yet tested on macOS. macOS ships an old shell (bash 3.2); the scripts have not been tried with it.
Windows: not yet tested on Windows. From the code, we expect these steps not to work there. Use [DEMO.md](DEMO.md) (next version) or the library ([docs/INSTALL.md](docs/INSTALL.md), Part C). Neither has been tested on Windows.

The service needs `git`, `curl` (a program that fetches web addresses) and Python 3.10 or newer.
The pip way ([DEMO.md](DEMO.md) Way B) also needs Python's `venv` module, which some Linux systems ship as a separate package (`python3-venv`).

### 1. Get the code

macOS (not yet tested on macOS) and Linux:

```bash
git clone https://github.com/vinaybhardwaj-commits/even-ddi.git
cd even-ddi
```

You should see a line that starts `Cloning into 'even-ddi'...`.
This line downloads the released v1.0.0.
It was not run while writing this page: a local copy was used.

### 2. Get the table

The table is not in the code. It is attached to a GitHub Release (a download page).
This example uses table v1.1.4b.
The address holds the release tag `table-ddi-table-v1.1.4b-2933a696`. A tag is the name of a release.
There is no table tag named `v1.0.0`.

macOS (not yet tested on macOS) and Linux:

```bash
mkdir -p tables
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696
for f in ddi-table-v1.1.4b-2933a696.ddipack ddi-table-v1.1.4b-2933a696.ddipack.sha256 RELEASE.json; do
  curl -sSfL -o "tables/$f" "$B/$f"
done
ls -l tables
```

The download of this table from this address was not run while writing this page: a local copy of the three files was used.

You should see these three files:

```text
total 57772
-rw-r--r-- 1 you you    42094 ... RELEASE.json
-rw-r--r-- 1 you you 59109376 ... ddi-table-v1.1.4b-2933a696.ddipack
-rw-r--r-- 1 you you      157 ... ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

### 3. Make a key

A key is a secret text that a caller sends with each request.
It is shown once. Copy it.

```bash
mkdir -p keys
python3 -m api.keys add --client my-first-client --keys keys/keys.json
```

You should see:

```text
key_id: k_9d0b9944
client: my-first-client
key (shown once, store it safely): <your-key>
```

### 4. Start the service

```bash
scripts/run.sh --table tables/ddi-table-v1.1.4b-2933a696.ddipack --keys keys/keys.json --port 18100
```

After a few seconds you should see one line:

```text
ddi-api listening on 127.0.0.1:18100 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

Leave this terminal open.
`refuted=False` means the review result is not yet written into this table file.
It is one reason this release is not for live prescribing ([KNOWN-ISSUES.md](KNOWN-ISSUES.md), section E).

### 5. Ask it a question

Open a second terminal in the same folder.

Check that it is up:

```bash
curl -s http://127.0.0.1:18100/v1/health
```

You should see:

```text
{"api_version": "v1", "engine_version": "1.0.1", "loaded_at": "2026-12-03T09:42:28Z", "pairs": 191776, "refuted": false, "service_version": "ddi-api-1.0.1", "signed": 411, "status": "ok", "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

Ask about two medicines. Replace `<your-key>` with the key from step 3:

```bash
curl -s -H "Authorization: Bearer <your-key>" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tab Warfarin 5mg"},{"text":"Tab Aspirin 75mg"}]}' \
  http://127.0.0.1:18100/v1/check \
  | python3 -c "import json,sys; a=json.load(sys.stdin); print([(x['grade'],x['name_a'],x['name_b']) for x in a['alerts']]); print('not checked:', a['unresolved'], a['no_interaction_data'])"
```

You should see:

```text
[('major', 'aspirin', 'warfarin')]
not checked: [] []
```

That is one `major` alert, and no line left unchecked.

Send one medicine on each line. A line that names several (`Warfarin, Aspirin`, joined by `,` `+` `;` `&` ` and ` or ` with `) is read as separate lines (`L0.1`, `L0.2`, listed in `split_lines`) when each part is a different medicine and the line is not a known combination product such as `amoxicillin + clavulanic acid`. A part that cannot be read is listed in `unresolved` with the reason `more than one medicine on one line; send one medicine per line`. A line that is only a class word (`insulin`, `statin`, `antibiotic`) is not checked: `which insulin? name the product`. `HEAD /v1/health` answers `200` with no body. See `docs/API.md`.
An empty list of alerts is only reassuring when both "not checked" lists are empty too.

To stop the service, press Ctrl+C in the first terminal.

## If something goes wrong

| What you see | Why | What to do |
|---|---|---|
| `curl: (22) The requested URL returned error: 404` | The download address is wrong. | Copy the lines in step 2 exactly. The tag starts with `table-`. |
| `refusing to start: no such table file: tables/...` | The table is not there, or you are in the wrong folder. | Run step 2. Run the commands from the `even-ddi` folder. |
| `refusing to start: table file sha256 ... does not match its sidecar ...` | The download is damaged. | Download both files again (step 2). |
| `port 18100 is in use` | Another program uses the port, often a copy of the service. | Stop it, or use another `--port` in every command. |
| `curl: (7) Failed to connect to 127.0.0.1 port 18100 ...: Connection refused` (newer `curl`: `Could not connect to server`) | The service is not running, or is still starting. | Wait for the `ddi-api listening` line in step 4. |
| The answer holds `"error": "unauthorized"` | The key is wrong or was not pasted. | Make a new key (step 3). |
More messages are explained in [docs/INSTALL.md](docs/INSTALL.md#troubleshooting-the-service-refuses-to-start).

## Swap to a newer table

A table update needs no code change.

1. Download the new `.ddipack` and its `.sha256` file.
2. Check them ([docs/INSTALL.md](docs/INSTALL.md), step A4).
3. Restart with `--table` set to the new file.
4. Pin the new `content_sha256`. A sha256 is a fingerprint of a file. To pin it means the checker refuses any other table.

To go back, do the same with the table file you used before and its pin.
A newer table will be published as a new release; the checker reports which table it loaded.

## All the pages

| Page | What is in it |
|---|---|
| [DEMO.md](DEMO.md) | Run the demo page on your own computer (next version). |
| [KNOWN-ISSUES.md](KNOWN-ISSUES.md) | Faults in this release. |
| [docs/INSTALL.md](docs/INSTALL.md) | Install, from an empty machine to a first answer. |
| [docs/HOSTING.md](docs/HOSTING.md) | The run book: run, watch, update and repair the service. |
| [docs/API.md](docs/API.md) | Every request, field and error. |
| [docs/INTEGRATION.md](docs/INTEGRATION.md) | Where to call it in a prescribing system. |
| [docs/examples/INPATIENT.md](docs/examples/INPATIENT.md) | A worked example for a hospital ward. |
| [docs/TABLE.md](docs/TABLE.md) | What the table is and what the grades mean. |
| [docs/ROADMAP-V2.md](docs/ROADMAP-V2.md) | Plans. Not built. |
| [docs/RELEASE-NOTES-v1.0.0.md](docs/RELEASE-NOTES-v1.0.0.md) | This release. |
| [CHANGELOG.md](CHANGELOG.md) | What changed. |

## What is in the code folder

| Folder or file | What is in it |
|---|---|
| `api/` | The service: addresses, keys, request limits, request log. |
| `resolver/` | Turns a medicine line into ingredients. |
| `engine/` | Turns ingredients into alerts. |
| `ddipack/` | Reads and checks the table file. |
| `ddi_checker/` | The library and the `ddi-check` command. |
| `shadow/` | Replays old prescriptions against a table, offline. |
| `scripts/run.sh` | The command that starts the service. |
| `deploy/` | Files for Docker and for Linux's service manager. |
| `docs/` | The pages above. |
| `v2/` | A placeholder for version 2. |
| `tests/` | Automatic checks of the code. |

## Known limits of v1.0.0

A formulary is a hospital's list of medicines. A systemic medicine acts on the whole body.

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
2. Combining several sources, and `sources_disagree`, can add an alert; they never remove one. (In the next version, v1.0.1, a code and a name that disagree are listed as not checked.)
3. A line is treated as local (skin, eye, ear and so on) only when its form is known.
4. A newer table is expected to resolve items left unchecked here, as the table is extended.

## Running the tests

The counts below are for the next version of the code (the one with the demo).
The released v1.0.0 has fewer tests.

macOS (not yet tested on macOS) and Linux:

```bash
python3 -m unittest discover -s tests -t .
```

Windows PowerShell (not yet tested on Windows):

```powershell
py -m unittest discover -s tests -t .
```

The last lines you should see (about 1 to 2 minutes on Linux, Python 3.14; the time will differ):

```text
Ran 699 tests in 88.690s

OK (skipped=226)
```

Some tests need the table.
Without it they are **skipped, not passed**: a skipped test has checked nothing.
Give them the table file you downloaded.

macOS (not yet tested on macOS) and Linux:

```bash
DDI_TABLE_DIR=tables/ddi-table-v1.1.4b-2933a696.ddipack python3 -m unittest discover -s tests -t .
```

Windows PowerShell (not yet tested on Windows):

```powershell
$env:DDI_TABLE_DIR = "tables\ddi-table-v1.1.4b-2933a696.ddipack"
py -m unittest discover -s tests -t .
```

The with-table figures below are from a separate full run on table v1.1.4b with the final checker fixes. They were not measured while writing this page.
The last lines you should see (about 13 minutes on Linux; the time will differ):

```text
Ran 707 tests

OK (skipped=78)
```

**Memory for this run.**
Measured on Linux: all its processes together peaked at about 14 GB.
Have at least 16 GB free before you start it.
The run without the table needs far less.

The tests still skipped with the table are skipped on purpose; adding `-v` prints the reason for each.
They need other table versions, a table unpacked under `data/tables/`, or a list of formulary items, which a copy of the code does not hold.
A run that ends in `FAILED` is wrong.
