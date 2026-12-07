# Install the DDI checker from an empty machine

**Who this is for:** the person who installs the checker.
**What you will have at the end:** a running checker that answers a first question.

To only look at the demo page, use [DEMO.md](../DEMO.md) instead.

## Which computers

| System | State |
|---|---|
| Linux (Ubuntu) | The commands on this page are written for it. Commands not run are listed in [What was not run](#what-was-not-run). |
| macOS | Not yet tested on macOS. It ships an old shell (bash 3.2). Differences are shown where we know them. |
| Windows | Not yet tested on Windows. Parts A and B are written for Linux. From the code, we expect the service (Part A) to refuse to start on Windows, because it checks Linux file permissions. Part C has Windows blocks. |

## About this page

This page takes you from a fresh Ubuntu machine to a first answer from the service.
Follow the steps in order. Each step shows the output you should see.

There are four ways to run the checker. They use the same engine, the same table file and the same two data packs (V4 and V5), refuse the same wrong checksum, and give the same answer and the same `table_version` for the same request. (`engine_version` is `5.0.1` for the service run from a clone (A7), for the library and for `ddi-check` (C4); the container (B4) shows the build's `DDI_VERSION` value.)

| Way | What it is | Choose it when | Section |
|---|---|---|---|
| **Service** | The HTTP API, run from a clone of the repository. | Many client systems, or an EMR that is not written in Python. | Part A (steps A1 to A9) |
| **Container** | The same service in a Docker image. | Your team deploys containers. | Part B (steps B1 to B5) |
| **Library** | `open_checker(...)` and `Checker.check(dict)` in Python. No server, no network, no key. | A Python system or a batch job. | Part C |
| **Command** | `ddi-check`: JSON request in, JSON answer out. No server, no network, no key. | Anything else: a program in any language runs the command. | Part C |

Do Part A first if you plan to use the service or the container: it is short, and it proves the table and key work. Part C needs only the clone and the table (steps A1 to A4). It needs no key.

A line marked **(expected)** is output we did not capture on a real run.
Other sample outputs were copied from earlier runs on Linux (Ubuntu 22.04) with an earlier table (v1.1.4b). In them the table id, the pair counts, the `signed` count, the checksums and the version numbers are not those of v5.0.1. The v5.0.1 values are in A3, A4, A6, A7 and A8.

Words used on this page:

- **Table**: the single file with all the interaction knowledge. It ends in `.ddipack`. It is not in git. You download it from a GitHub Release.
- **V4 data pack**: a second data file, `ddi-v4data-1-<id>.ddipack`, with the rules, class lists and label text of the geriatric, allergy and population layers ([V4.md](V4.md)). It is not in git either, and it has its own sidecar and its own pin.
- **V5 data pack**: a third data file, `ddi-v5data-1-<id>.ddipack`, with the facts and word lists of the supplement, herbal, homoeopathic and cosmetic layer ([V5.md](V5.md)). It has its own sidecar and its own pin. A request uses it only when it sends `options.v5: true`.
- **Sidecar**: the small `.sha256` file next to the table. It holds the table's checksums.
- **sha256 checksum**: a 64-character fingerprint of a file. If one byte changes, the fingerprint changes.
- **Pin**: give the service the table's fingerprint from the release page, so that it refuses any other table.
- **`refuted`**: `true` means an independent reviewer tried to find errors in the table and it passed. A table shows `false` when the review result is not yet written into the file ([KNOWN-ISSUES.md](../KNOWN-ISSUES.md), section E). It is one reason this release is not for live prescribing. [TABLE.md](TABLE.md#what-refuted-means) explains what it means.
- **Key**: a secret string that a client system sends with each request.
- **`<table-id>`**: the name of the table, `ddi-table-v1.1.9z1-0626e12c` for v5.0.1. The table and both data packs are attached to the one GitHub Release `v5.0.1`, with `RELEASE.json` (the three names and their pins) and `SHA256SUMS` (a checksum of every file).

The service needs no internet at run time. You only need internet for the install steps (apt, git clone, table download).

## What you need

- Ubuntu 22.04 or 24.04, 64-bit.
- A user who can run `sudo` (only for the apt step).
- At least 4 GB RAM on the machine (the service itself uses about 2 GB) and 1 GB free disk. With v5.0.1 and all three data files, the service uses about 2 GB of RAM and starts in about 20 seconds (a clean install on 6 Dec 2026). The start includes a full check of the files. Older figures in this page (8 seconds, 680 to 740 MiB) are from earlier tables and no longer hold.
- Python 3.10 or newer. Ubuntu 22.04 ships 3.10. Ubuntu 24.04 ships 3.12. Both work. The service (Parts A and B) needs no pip, no virtual environment and no Python package: it uses only the Python standard library. Part C installs the checker with pip.

---

## Part A: plain install

### A1. Install the system packages

Only packages from the Ubuntu archive are needed.

```bash
sudo apt-get update
sudo apt-get install -y git curl python3 ca-certificates
```

Check the Python version:

```bash
python3 --version
```

Expected on 22.04:

```
Python 3.10.12
```

(24.04 shows `Python 3.12.x`. Any 3.10 or newer is fine.)

### A2. Clone the repository

The repository is public.

```bash
git clone https://github.com/vinaybhardwaj-commits/even-ddi.git even-ddi
cd even-ddi
ls
```

Expected (the list can be longer in later releases):

```
CHANGELOG.md  KNOWN-ISSUES.md  README.md  VERSION  api  ddi_checker  ddipack  deploy  docs  engine  resolver  scripts  shadow  tests  ...
```

Use the code of release v5.0.1. The table and the two data packs must be from the same release:

```bash
git checkout v5.0.1
```

(If your clone has no tag `v5.0.1`, use `git checkout release-v5.0.1`, the branch it was cut from.)

Every command below is run from this `even-ddi` folder.

### A3. Get the table and the two data packs

Three data files are needed. All are assets of the GitHub Release `v5.0.1`. For each there is the file and its sidecar, six files in all:

- `ddi-table-v1.1.9z1-0626e12c.ddipack` and `ddi-table-v1.1.9z1-0626e12c.ddipack.sha256` (the interaction table: 195,296 pairs, 413 signed)
- `ddi-v4data-1-d2822669.ddipack` and `ddi-v4data-1-d2822669.ddipack.sha256` (the V4 data pack)
- `ddi-v5data-1-126abe89.ddipack` and `ddi-v5data-1-126abe89.ddipack.sha256` (the V5 data pack)

Make a folder for them and download them. The repository is public, so **no login is needed**. The plain way, with curl only:

```bash
mkdir -p tables
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/v5.0.1
for f in ddi-table-v1.1.9z1-0626e12c.ddipack ddi-table-v1.1.9z1-0626e12c.ddipack.sha256 \
         ddi-v4data-1-d2822669.ddipack ddi-v4data-1-d2822669.ddipack.sha256 \
         ddi-v5data-1-126abe89.ddipack ddi-v5data-1-126abe89.ddipack.sha256; do
  curl -fL -o "tables/$f" "$B/$f"
done
```

Or use the browser. Open the repository on GitHub, click **Releases**, open the release `v5.0.1`, and download the six files into a folder called `tables` inside `even-ddi`.

Or use the GitHub command line tool (this one needs a GitHub account and `gh auth login`):

```bash
sudo apt-get install -y gh
gh auth login
mkdir -p tables
gh release download v5.0.1 --repo vinaybhardwaj-commits/even-ddi --pattern 'ddi-table-v1.1.9z1-0626e12c.ddipack*' --pattern 'ddi-v4data-1-d2822669.ddipack*' --pattern 'ddi-v5data-1-126abe89.ddipack*' --dir tables
ls -l tables
```

You should see the six files. Their sizes are not listed here.

The rest of this page uses three shell variables: `T` for the table, `V4` for the V4 data pack and `V5` for the V5 data pack. Set them once:

```bash
T=tables/ddi-table-v1.1.9z1-0626e12c.ddipack
V4=tables/ddi-v4data-1-d2822669.ddipack
V5=tables/ddi-v5data-1-126abe89.ddipack
```

Without the V4 data pack the service still checks interactions, but no geriatric, allergy, pregnancy, lactation or age layer is checked ([V4.md](V4.md)). Without the V5 data pack a request with `options.v5` is answered `"v5": {"status": "layer_not_present", ...}` and nothing of that layer is checked ([V5.md](V5.md)). Install all three.

### A4. Check the checksums

Each sidecar has two lines, `file_sha256` and `content_sha256`. Print the real checksum of each file and the one in its sidecar. Shown for the table; do the same for the V4 data pack (`"$V4"`) and the V5 data pack (`"$V5"`):

Linux:

```bash
sha256sum "$T" | cut -d' ' -f1
grep file_sha256 "$T.sha256"
```

macOS (not yet tested on macOS):

```bash
shasum -a 256 "$T" | cut -d' ' -f1
grep file_sha256 "$T.sha256"
```

Windows PowerShell (not yet tested on Windows). Replace `<table-id>`:

```powershell
(Get-FileHash tables\<table-id>.ddipack -Algorithm SHA256).Hash.ToLower()
Get-Content tables\<table-id>.ddipack.sha256
```

You should see two matching values for each file. If the two values differ, the download is damaged. Download it again. Do not go on.

The service repeats this check every time it starts, and refuses to start on a mismatch. So this step is a safety check for you, not a requirement.

The `content_sha256` values of release v5.0.1 are:

| File | `content_sha256` |
|---|---|
| table `ddi-table-v1.1.9z1-0626e12c` | `0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371` |
| V4 data pack `ddi-v4data-1-d2822669` | `9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3` |
| V5 data pack `ddi-v5data-1-126abe89` | `d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00` |

These are the pins. Compare them with the values in the release notes on GitHub, and pin all three in the service (see A6). Without a pin the service only compares each file with its own sidecar.

### A5. Create a key

Keep the keys file outside the repository folder if you can. Here we keep it in the current folder for the example. Create one key per client system.

```bash
python3 -m api.keys add --client demo-emr --keys keys.json
```

Expected (your `key_id` and key are different):

```
key_id: k_9d0b9944
client: demo-emr
key (shown once, store it safely): <your-key>
```

**The key is shown only once.** The file keeps only a hash, so nobody can read the key back. Copy it into your password store now.

The tool made `keys.json` with mode 0600 (only you can read it). Check it:

```bash
ls -l keys.json
python3 -m api.keys list --keys keys.json
```

Expected:

```
-rw------- 1 you you 175 ... keys.json
k_9d0b9944	demo-emr	2026-12-03T05:09:08Z
```

To add a second client, run the `add` command again with another `--client` name. The running service picks up new keys within a moment. No restart is needed.

Put the key in a shell variable for the next steps:

```bash
KEY='<your-key>'
```

### A6. Start the service

```bash
export DDI_V5_PACK="$V5"
export DDI_V5_CONTENT_SHA256=d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00
scripts/run.sh --table "$T" \
  --expect-content-sha256 0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371 \
  --v4-data "$V4" \
  --v4-expect-content-sha256 9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3 \
  --keys keys.json --log requests.log --port 18100
```

The service starts in the foreground. It needs about 2 GB of RAM, and after about 20 seconds you see one line:

```
ddi-api listening on 127.0.0.1:18100 table=ddi-table-v1.1.9z1-0626e12c refuted=<True or False> content_sha256=0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371
```

Leave this terminal open. Open a second terminal in the same folder for the next steps. (To stop the service, press Ctrl+C.)

What `run.sh` does before it starts: it checks Python, the table file, its sidecar and the keys file, and then verifies the table checksum. If anything is wrong it prints one line starting with `refusing to start` and exits with code 2. The troubleshooting section at the end lists each message and its fix.

Notes:

- The service listens on `127.0.0.1` only. Other machines cannot reach it. Put a TLS reverse proxy in front for real use (see HOSTING.md).
- `--log` is the request log. It holds no patient fields, but it does keep the text of lines the service could not read (see HOSTING.md). If you leave `--log` out, the log goes to `~/.ddi-checker/requests.log`.
- **Pin all three files.** `--expect-content-sha256` pins the table and `--v4-expect-content-sha256` pins the V4 data pack, and `DDI_V5_CONTENT_SHA256` pins the V5 data pack, each to a checksum you got from a second place (the release notes, or A4). Without a pin `run.sh` trusts the `content_sha256` line in the file's own sidecar. That catches damage, but not a file and sidecar that were both replaced. Then `"pinned": true` in `/v1/version` only means the file matched the sidecar's own value. The environment variables `DDI_TABLE_CONTENT_SHA256` and `DDI_V4_CONTENT_SHA256` do the same.
- **V5 data pack.** `run.sh` has no option for it; name it with `DDI_V5_PACK` and pin it with `DDI_V5_CONTENT_SHA256`, as above (`python3 -m api.serve` also takes `--v5-data` and `--v5-expect-content-sha256`). It is optional, but without it a request with `options.v5` is answered `layer_not_present`. Unlike the table and the V4 pack, a V5 pack with no pin is refused: `run.sh` does not take the value from the sidecar for it. A pin without a pack, or a pack that does not match its pin, makes the service refuse to start. A request must send `options.v5: true` to get the layer; without it the answer has no `v5` object ([V5.md](V5.md)).
- **V4 data pack.** `--v4-data` is optional, but without it no V4 layer is checked. A pin without a pack, or a pack that does not match its pin, makes the service refuse to start. A request must also send `options.v4: true` to get the layers ([V4.md](V4.md)).

### A7. Check health and version

In the second terminal:

```bash
curl -s http://127.0.0.1:18100/v1/health
```

Expected (one line; spaced out here to read):

```
{"api_version": "v1", "engine_version": "5.0.1", "loaded_at": "2026-12-07T02:59:24Z",
 "pairs": 195296, "refuted": false, "service_version": "ddi-api-5.0.1", "signed": 413,
 "status": "ok", "table_id": "ddi-table-v1.1.9z1-0626e12c", "table_version": "ddi-table-v1.1.9z1-0626e12c"}
```

`"status": "ok"` means the service is up and the table is loaded. `engine_version` is the checker release, `5.0.1`; it changes with a new release.

```bash
curl -s http://127.0.0.1:18100/v1/version
```

Expected:

```
{"api_version": "v1", "content_sha256": "0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371",
 "engine_version": "5.0.1", "pack_format": "ddipack-1", "pinned": true,
 "resolver_version": "5.0.1", "service_version": "ddi-api-5.0.1",
 "table_id": "ddi-table-v1.1.9z1-0626e12c",
 "table_sha256": "60604eafe5883ca78aa0c00087247ae5a87d67af0e36ce98485161f4b1888dd3",
 "table_version": "ddi-table-v1.1.9z1-0626e12c",
 "v4_data": {"content_sha256": "9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3", "table_id": "ddi-v4data-1-d2822669"},
 "v5_data": {"content_sha256": "d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00", "table_id": "ddi-v5data-1-126abe89"}}
```

`"pinned": true` only says that the table matched *some* checksum. Without `--expect-content-sha256` that checksum is the sidecar's own value. Check that `content_sha256` in this answer, and in `v4_data` and `v5_data`, equals the value on the release page. (`v4_data` and `v5_data` appear only when the pack is loaded.) `table_sha256` is the file checksum from step A4. `/v1/health` and `/v1/version` need no key, so a monitoring tool can call them.

### A8. First check

Ask about two medicines taken together: warfarin and aspirin.

```bash
curl -s -X POST http://127.0.0.1:18100/v1/check \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"items":[{"text":"warfarin 5 mg tablet"},{"text":"aspirin 75 mg tablet"}]}'
```

The answer is one JSON line. Here it is, cut down to the important parts:

```json
{
  "alerts": [
    {
      "grade": "major",
      "name_a": "aspirin",
      "name_b": "warfarin",
      "action": "avoid",
      "action_text": "Avoid aspirin with warfarin unless specifically indicated; then low dose, gastroprotection and close INR monitoring.",
      "grade_basis": "source_stated",
      "line_a": "L1",
      "line_b": "L0",
      "signed": false
    }
  ],
  "pairs_checked": 1,
  "resolved": [ {"input": "warfarin 5 mg tablet", "status": "resolved", "line_id": "L0"},
                {"input": "aspirin 75 mg tablet", "status": "resolved", "line_id": "L1"} ],
  "unresolved": [],
  "table_version": "ddi-table-v1.1.9z1-0626e12c",
  "engine_version": "5.0.1"
}
```

The real answer has more fields (evidence, rule ids, suppressed counts). API.md explains every field. To read it more easily, add `| python3 -m json.tool` at the end of the command.

You have a working install if you see one alert with `"grade": "major"`. In your own code, also read `unresolved` and `no_interaction_data` (lines that were **not** checked) and `suppressed_pairs` (for a pharmacist): see C2.

Two more things worth trying:

A name the table does not know comes back in `unresolved`, not as an error:

```bash
curl -s -X POST http://127.0.0.1:18100/v1/check \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"zzqxv"}]}' | python3 -c "import json,sys; print(json.load(sys.stdin)['unresolved'])"
```

Expected:

```
[{'did_you_mean': [], 'line_id': 'L0', 'reason': 'no_match', 'text': 'zzqxv'}]
```

A call without a key is refused:

```bash
curl -si -X POST http://127.0.0.1:18100/v1/check -H "Content-Type: application/json" -d '{"items":[]}' | sed -n '1p'
```

Expected:

```
HTTP/1.1 401 Unauthorized
```

### A8b. Ask for the V5 layer

The V5 layer reads supplements, herbal products, Ayurvedic and homoeopathic lines and some cosmetic lines ([V5.md](V5.md)). It is off unless the request says `options.v5: true`. St John's wort is read by this layer; the table holds tacrolimus:

```bash
curl -s -X POST http://127.0.0.1:18100/v1/check \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"Tacrolimus 1 mg"},{"text":"St John'"'"'s wort 300 mg"}],"options":{"v5":true}}' \
  | python3 -c "import json,sys; v=json.load(sys.stdin)['v5']; print(v['status'], [(a['grade'], a['name_a'], a['name_b']) for a in v['alerts']])"
```

Expected:

```
checked [('major', "St John's wort 300 mg", 'tacrolimus')]
```

The answer holds a `v5` object only when you ask. `"status": "layer_not_present"` means the service was started without the V5 data pack (see A6). Show the `caveat` text of the `v5` object with its answer: "not a medicine" and "no pharmacological interaction expected" are never statements that a product is safe.

### A9. Look at the request log

```bash
head -n 1 requests.log
```

Expected (one JSON line per request):

```
{"alerts_by_grade": {"major": 1}, "client_ref": null, "context_present": false, "key_id": "k_xxxxxxxx", "latency_ms": 0.88, "n_items": 2, "n_resolved": 2, "n_unresolved": 0, "no_data": [], "no_row_pairs": [], "path": "/v1/check", "status": 200, "ts": "2026-12-03T05:09:17.334610Z", "unresolved": []}
```

The log holds counts, the key id and times. It does not hold the key or any patient field, but it does keep the text of lines it could not read. Do not put patient identifiers in drug lines.

Part A is done. (`engine_version` and `resolver_version` come from the one-word `VERSION` file at the top of the clone. If you delete that file they show `unknown`; put it back, or restore it with `git checkout VERSION`, and restart, so that your audit log holds a real `engine_version`.) To keep the service running after you close the terminal, use systemd. A template is in `deploy/ddi-checker.service` (the file lists the three paths to edit and the install commands). Swapping the table is covered in "Update the table" below.

---

## Part B: Docker

Use this path if your team deploys containers. The image holds the code only. The table and the keys are mounted from outside.

### B1. Install Docker

On Ubuntu, from the Ubuntu archive:

```bash
sudo apt-get update
sudo apt-get install -y docker.io
sudo usermod -aG docker "$USER"
```

Log out and in again so the group change applies. Then:

```bash
docker --version
```

You should see a line like this one, from the test machine:

```
Docker version 29.1.3, build 29.1.3-0ubuntu3~22.04.2
```

You still need steps A1 to A5 (git, the clone, the table, the key). Do those first. The image build needs internet access to Docker Hub once, to fetch the base image `python:3.12-slim`.
While writing this page the build was run with a local Ubuntu base image instead, given with `--build-arg BASE=<image>`.

### B2. Build the image

From the `even-ddi` folder:

```bash
docker build -f deploy/Dockerfile --build-arg DDI_VERSION="$(git rev-parse --short HEAD)" -t ddi-checker:local .
```

Expected **(expected)**: a few minutes the first time. The last lines say that the image `ddi-checker:local` was made, for example:

```
 => => naming to docker.io/library/ddi-checker:local
```

Some Docker installs (Ubuntu's `docker.io` without the `buildx` add-on) end like this instead:

```
Successfully tagged ddi-checker:local
```

The image runs as a normal user (uid 10001), not root. It has no table and no keys inside.

### B3. Run the container

The container needs seven read-only mounts: the table, its sidecar, the V4 data pack, its sidecar, the V5 data pack, its sidecar and the keys file. The image already holds the three v5.0.1 pins (`DDI_TABLE_CONTENT_SHA256`, `DDI_V4_CONTENT_SHA256`, `DDI_V5_CONTENT_SHA256`) and the pack paths (`DDI_V4_PACK`, `DDI_V5_PACK`), so it refuses any other table or data pack, and it does not start if a pack is not mounted. Run it as your own user so it can read your `keys.json` (which is mode 0600).

```bash
docker run --rm --name ddi-checker -p 127.0.0.1:18100:18100 \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/$T":/srv/ddi/table.ddipack:ro \
  -v "$(pwd)/$T.sha256":/srv/ddi/table.ddipack.sha256:ro \
  -v "$(pwd)/$V4":/srv/ddi/v4data.ddipack:ro \
  -v "$(pwd)/$V4.sha256":/srv/ddi/v4data.ddipack.sha256:ro \
  -v "$(pwd)/$V5":/srv/ddi/v5data.ddipack:ro \
  -v "$(pwd)/$V5.sha256":/srv/ddi/v5data.ddipack.sha256:ro \
  -v "$(pwd)/keys.json":/srv/ddi/keys.json:ro \
  ddi-checker:local
```

You should see, after about 40 seconds (not timed for the container):

```
ddi-api listening on 0.0.0.0:18100 table=ddi-table-v1.1.9z1-0626e12c refuted=<True or False> content_sha256=0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371
```

`0.0.0.0` is correct inside the container. The `-p 127.0.0.1:18100:18100` part publishes it on the machine's loopback only. Never publish it on a public address. Put your TLS reverse proxy in front.

The container's request log goes to `/tmp/ddi-state/requests.log` inside the container and is lost when it stops. To keep it, add `-v "$(pwd)/logs":/tmp/ddi-state` after creating the folder `logs` with `mkdir -p logs` (it must be writable by your user).

To run it in the background, replace `--rm` with `-d --restart unless-stopped`.

To stop it, press Ctrl+C, or from another terminal:

```bash
docker stop -t 15 ddi-checker
```

You should see `ddi-checker`. It took under 1 second on the test machine.

### B4. Check it

Same commands as A7 and A8:

```bash
curl -s http://127.0.0.1:18100/v1/health
curl -s -X POST http://127.0.0.1:18100/v1/check \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"items":[{"text":"warfarin 5 mg tablet"},{"text":"aspirin 75 mg tablet"}]}'
```

Expected: the same answers as in Part A, except `engine_version` and `resolver_version`: the image writes the build's `DDI_VERSION` value into its own `VERSION` file, so they show that value (a short repository hash, not the `5.0.1` shown in A7). Keep that in mind if you compare audit logs from Docker and from the plain service. If the plain service from Part A is still running on port 18100, stop it first (Ctrl+C), or use another host port, for example `-p 127.0.0.1:18200:18100` and then call port 18200.

### B5. Confirm it is not root

```bash
docker exec ddi-checker id
```

You should see your own user and group numbers, for example `uid=1000(...) gid=1000(...)`. Never `uid=0(root)`. (If you run the container without `--user`, it runs as uid 10001. Then `keys.json` must be readable by uid 10001: `sudo chown 10001 keys.json`.)

---

## Part C: library and command (no server)

Use this path when you do not want a service. There is no server, no network call and no key. The checker runs inside your program (library) or as a command that your program starts (command). Both use the table file and refuse a damaged or wrong table, just like the service.

You need steps A1 to A4 first (system packages, the clone, the table and V4 data pack, the checksums), and the variables `T` and `V4`. You do not need A5 or A6: there is no key.

### C1. Install

From the `even-ddi` folder. A virtual environment keeps it away from the system Python.

Linux (Ubuntu):

```bash
sudo apt-get install -y python3-venv python3-pip
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

The last line you should see starts `Successfully installed ddi-checker-5.0.1`.

macOS (not yet tested on macOS):

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

Windows PowerShell (not yet tested on Windows):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install .
```

The checker needs no other Python packages to run. But `pip install .` contacts the Python package index to fetch its build tool, `setuptools`.
On a machine with no internet, use `pip install --no-build-isolation .`. This needs `setuptools` 61 or newer already installed in the virtual environment. Without it, use the service (Part A), which needs no install.

Check that the command is installed:

```bash
ddi-check --help
```

You should see a usage line first:

```
usage: ddi-check [-h] --table TABLE
```

### C2. Library: five minutes

```python
from ddi_checker import open_checker, TableRefused

# All three files must be pinned. Use the content_sha256 values from the release notes
# (or, for a quick test, the content_sha256 line of each sidecar file).
try:
    checker = open_checker("tables/ddi-table-v1.1.9z1-0626e12c.ddipack",
                           expect_content_sha256="0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371",
                           v4_path="tables/ddi-v4data-1-d2822669.ddipack",
                           v4_expect_content_sha256="9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3",
                           v5_path="tables/ddi-v5data-1-126abe89.ddipack",
                           v5_expect_content_sha256="d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00")   # loads and checks the three files once
except TableRefused as e:
    raise SystemExit("table refused: %s" % e)
answer = checker.check({"items": [{"text": "warfarin 5 mg tablet"},
                                  {"text": "aspirin 75 mg tablet"}],
                        "options": {"v4": True, "v5": True}})   # options.v4 and options.v5 ask for the V4 and V5 layers (V4.md, V5.md)
for a in answer["alerts"]:
    print(a["grade"], a["name_a"], "+", a["name_b"])
for u in answer["unresolved"]:
    print("NOT CHECKED (name not recognised):", u["text"])
for n in answer["no_interaction_data"]:
    print("NOT CHECKED (no interaction data):", n["name"])
for s in answer["suppressed_pairs"]:   # for a pharmacist: set aside, never "no interaction"
    print("FOR THE PHARMACIST (set aside):", s["line_a"], s["line_b"], s["grade"], s["reason"])
# An empty `alerts` list is only reassuring when `unresolved` and `no_interaction_data` are both empty.
print(answer["table_version"], answer["engine_version"])
```

Save the program as `first.py` and run `python first.py` from the `even-ddi` folder. The first line printed is the alert, `major aspirin + warfarin`, and the last line is the table id and engine version, `ddi-table-v1.1.9z1-0626e12c 5.0.1`. (Not re-run for v5.0.1; the alert is from an earlier table.)

- `open_checker(table, expect_content_sha256=None, expect_file_sha256=None, no_pin=False, v4_path=None, v4_expect_content_sha256=None, v5_path=None, v5_expect_content_sha256=None)` takes the table file and a pin, and optionally the V4 and V5 data packs, each with its own pin (`v4_path` and `v4_expect_content_sha256`, `v5_path` and `v5_expect_content_sha256`; the environment variables `DDI_V4_PACK`, `DDI_V4_CONTENT_SHA256`, `DDI_V5_PACK` and `DDI_V5_CONTENT_SHA256` do the same). A pack with no pin is refused. The table pin is: the `content_sha256` from the release page, or the `file_sha256` of the file (the environment variables `DDI_TABLE_CONTENT_SHA256` and `DDI_TABLE_FILE_SHA256` also pin). **With no pin it refuses**, unless you pass `no_pin=True`, which is for staging only. It loads and checks the table once; with v5.0.1 and both files, opening takes about 20 seconds and about 2 GB of RAM. Open it once, when your program starts, and keep the `Checker` (it also works in a `with` block, which frees its temporary files on exit; call `checker.close()` otherwise).
- `Checker.check(request)` takes the same JSON object as `POST /v1/check` (a Python dict) and returns the same answer as a dict. Every field in [API.md](API.md) applies: `items`, `options`, `client_ref`, `alerts`, `unresolved`, `no_interaction_data`, and so on. A request that the service would refuse with 400 comes back as a dict with an `error` key and no `alerts`: **always test for `"error"` before you read the answer.** `Checker.check_status(request)` returns `(http_status, answer)` instead, with the same codes as the service (200, 400, 500).
- A table that is damaged, missing its sidecar, or different from the pinned checksum is refused when you open it: `open_checker` raises `TableRefused` (its message is one line, and it may name the command's flags, such as `--expect-content-sha256`; with the library, pass the matching argument `expect_content_sha256`, `expect_file_sha256` or `no_pin`). No checker is returned.
- There is no key, no rate limit and no request log.

### C3. Command: five minutes

`ddi-check` reads one JSON request from a file, or from standard input when the last argument is `-`. It prints the JSON answer on standard output.

```bash
printf '%s' '{"items":[{"text":"warfarin 5 mg tablet"},{"text":"aspirin 75 mg tablet"}]}' > request.json
ddi-check --table "$T" --expect-content-sha256 <content-sha256> request.json
echo "exit code $?"
```

The table must be pinned: give the `content_sha256` from the release notes with `--expect-content-sha256`, or the `file_sha256` of the file with `--expect-file-sha256` (the environment variables `DDI_TABLE_CONTENT_SHA256` and `DDI_TABLE_FILE_SHA256` work too). Without a pin the command refuses with exit code 3. The command has no option for the data packs; to use them, set `DDI_V4_PACK`, `DDI_V4_CONTENT_SHA256`, `DDI_V5_PACK` and `DDI_V5_CONTENT_SHA256` before you run it, and send `options.v4` or `options.v5` in the request. `--no-pin-i-know` skips the pin; it is for staging only.

Windows PowerShell (not yet tested on Windows). Replace `<table-id>` and `<content-sha256>`:

```powershell
'{"items":[{"text":"warfarin 5 mg tablet"},{"text":"aspirin 75 mg tablet"}]}' | Set-Content -Encoding ascii request.json
ddi-check --table tables\<table-id>.ddipack --expect-content-sha256 <content-sha256> request.json
echo "exit code $LASTEXITCODE"
```

The same through standard input (Linux and macOS; macOS not yet tested):

```bash
cat request.json | ddi-check --table "$T" --expect-content-sha256 <content-sha256> -
```

You should see one JSON answer with the same alert as in A8 (`alert_id` `a2-6ff6b35cb68ce487`), then `exit code 0` from the first form. Pipe it through `python3 -m json.tool` to read it more easily.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | The request was checked and the answer is on standard output. |
| 2 | The request was refused: it is the kind of request the service answers with 400 (not JSON, unknown field, too many items, and so on). Fix the request. |
| 3 | The table was refused: no pin was given, the file is damaged, its sidecar is missing or does not match, or its checksum is not the pinned one. Nothing was checked. A line starting `refused:` goes to standard error. |
| 1 | The request file could not be read, or the service failed (a 5xx). Nothing was checked. |

**Any exit code other than 0, or an answer that does not parse as JSON, means the order was not checked.** Codes 1, 2 and 3 tell you why. (A crash, or a process killed for memory, gives another code.) Treat it as "interaction check unavailable", as for an HTTP error (see INTEGRATION.md). Never show "no interactions".

Each run loads and checks the table first. That takes several seconds (about 20 with v5.0.1). The command is right for a batch job, a script or a program that checks now and then. A program that checks many orders should use the library (kept open), the service or the container.

### C4. Same answers in all four ways

Run the same request through the service (A8), the library (C2) and the command (C3), and compare. The answers are the same, apart from `timing_ms` and `engine_version`. The library, `ddi-check` and the service run from a clone show `5.0.1` (the installed package version, or the `VERSION` file of the clone); Docker shows its build value. Leave those fields out when you compare. All four call one function.

---

## Monitor

Use `GET /v1/health` (no key needed). Alert if it is not HTTP 200 with `"status": "ok"`, or if the connection fails. Check every 30 seconds.

```bash
curl -fsS http://127.0.0.1:18100/v1/health > /dev/null && echo up || echo DOWN
```

You should see `up`.

Also watch `requests.log`: a rise in `"status": 401` lines means a client has a wrong or revoked key. A rise in `"n_unresolved"` means new medicine names the table does not know.

## Update the table

A table update never needs a code change. You swap the file and restart.

1. Download the new table release (A3) into `tables/`. A table update does not change the data packs, and a new V4 data pack is swapped the same way with `--v4-data` and its pin, a new V5 data pack with `DDI_V5_PACK` and `DDI_V5_CONTENT_SHA256`. Keep the old files.
2. Check the checksum (A4).
3. Stop the service and start it with the new file:

   ```bash
   T=tables/<new-table-id>.ddipack
   scripts/run.sh --table "$T" --keys keys.json --log requests.log --port 18100
   ```

4. Confirm the new version:

   ```bash
   curl -s http://127.0.0.1:18100/v1/version | python3 -c "import json,sys; print(json.load(sys.stdin)['table_id'])"
   ```

   Expected: `<new-table-id>`.

With Docker, stop the container and run B3 again with the new file paths. With systemd, replace the two files, update the pin if you set `DDI_TABLE_CONTENT_SHA256` (see HOSTING.md, "Update"), and run `sudo systemctl restart ddi-checker`.

Every answer carries `table_version`, so your EMR logs show which table gave which alert.

## Upgrade to v5.0.1

v5.0.1 changes the code, the table (`ddi-table-v1.1.9z1-0626e12c`) and the V5 data pack (`ddi-v5data-1-126abe89`). The V4 data pack is the same file as in v4.0.0 and v5.0.0. The code, the table and the V5 data pack must all be from this release; do not mix them with files of an earlier release (the tables and the V5 packs of v4.0.0, v5.0.0 and v5.0.1 differ, and so do their pins). The steps are the same from v4.0.0 and from v5.0.0.

1. Keep the old clone, table and data packs where they are, so you can roll back.
2. Get the code of v5.0.1 (`git fetch --tags`, then `git checkout v5.0.1`) and download the six files of A3 into `tables/`. The V4 data pack is `ddi-v4data-1-d2822669`, content `9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3`; if you already have it, it is the same file.
3. Check the checksums (A4) against `SHA256SUMS` and `RELEASE.json` of the release.
4. Stop the service and start it as in A6, with the new table and its new pin (`0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371`), the V4 pack and its unchanged pin, and the V5 pack with `DDI_V5_PACK` and its new pin `DDI_V5_CONTENT_SHA256` (`d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00`). From v4.0.0 the V5 pack is new to you: add it. From v5.0.0 only the two pins change; an old V5 pin with the new pack, or the new pin with the old pack, is refused. With Docker, rebuild the image (B2) and add the two V5 mounts of B3. With systemd, replace the files, take the three pins from `deploy/ddi-checker.service`, and restart.
5. Check `/v1/version`: `engine_version` `5.0.1`, `table_id` `ddi-table-v1.1.9z1-0626e12c`, and `v4_data` and `v5_data` with the pins above.

What changes for a client: nothing, unless it sends `options.v5`. Without that option the answer has no `v5` object, and the part of the answer other than the `v5` object is the same whether the V5 pack is loaded or not. The base answer differs from v4.0.0 only in the table rows listed in [V5.md](V5.md#differences-from-v400-in-the-base-answer): vitamin D, potassium chloride with anticholinergics, folic acid with methotrexate, Gelusil and Electral Rtd Liquid. From v5.0.0 the base answer differs on the lines named in the release notes: folic acid with methotrexate (the low-dose read is narrower and recognises a tablet strength written without "mg"), Potklor and Kesol (read as liquid potassium chloride) and the iron brands (read with their iron in the `v5` object). A client written for v4.0.0 or v5.0.0 needs no change.

## Roll back

Stop the service and start it with the old table file (and its sidecar), exactly as in "Update the table". To go back from v5.0.1 to v5.0.0, put the v5.0.0 code (`git checkout v5.0.0`), the v5.0.0 table and the v5.0.0 V5 data pack back together with their pins. To go back to v4.0.0, put back the v4.0.0 code (`git checkout v4.0.0`), the v4.0.0 table with its pin, and the V4 data pack, and unset `DDI_V5_PACK` and `DDI_V5_CONTENT_SHA256`; the v4.0.0 code does not use them. Check `/v1/version` shows the old `table_id`. Keep the last two tables on disk so a rollback takes one minute.

## Rotate or revoke a key

- **Rotate**: add a new key for the client (A5). Give it to the client. When the client has switched, remove the old one (next bullet).
- **Revoke**: follow the revoke steps in HOSTING.md (section on keys). They keep the file mode at 0600. An editor that replaces the file can loosen the mode, and then every client gets 401.

---

## Troubleshooting: the service refuses to start

Every refusal prints one line to the terminal (the "cannot create" one is preceded by the system's own `mkdir` error) and exits with a non-zero code (2 for every line below except the port-in-use line, which exits 3). Find your message here.

| Message (shortened) | What it means | Fix |
|---|---|---|
| `refusing to start: python3 not found` (or the name you set in `DDI_PYTHON`) | Python is not installed, or not on the PATH. | `sudo apt-get install -y python3`. |
| `refusing to start: python >= 3.10 required` | Python is too old. | Use Ubuntu 22.04 or newer, or install a Python 3.10+ and set `DDI_PYTHON=python3.12`. |
| `refusing to start: no such table file: <path>` | The `--table` path is wrong. | Check the path with `ls`. Run from the `even-ddi` folder, or give the full path. |
| `refusing to start: no sha256 sidecar: <path>.sha256` | The `.sha256` file is not next to the table. | Download it from the same release. It must have the same name as the table plus `.sha256`. |
| `refusing to start: sidecar <name>.sha256 must hold exactly file_sha256 and content_sha256 (64 hex each)` | The sidecar is damaged, or is not the sidecar from the release. | Download the sidecar again. Do not edit it. |
| `refusing to start: table file sha256 <a> does not match its sidecar <b>` | The table file is damaged or incomplete (or is not the file the sidecar belongs to). | Download the table again (A3), check it (A4). Make sure the table and sidecar are from the same release. |
| `refusing to start: VerifyError: sidecar content_sha256 <a> != pack_meta <b>` | The sidecar does not belong to this table. | Use the sidecar from the same release as the table. |
| `refusing to start: VerifyError: content_sha256 <a> is not the expected <b>` | You pinned a checksum (`--expect-content-sha256` or `DDI_TABLE_CONTENT_SHA256`) and the table has a different one. | Check you pinned the value for this table id. If you updated the table, update the pin too. If it still differs, do not use this file. |
| `refusing to start: NoPin: no pin for the V5 data pack: give --v5-expect-content-sha256 ...` (or `...V4 data pack...`) | A data pack is named (`DDI_V5_PACK`) with no pin. | Set `DDI_V5_CONTENT_SHA256` to the pin of this pack (A4). |
| `refusing to start: ValueError: a V5 data pin is given but no V5 data pack` | `DDI_V5_CONTENT_SHA256` is set and `DDI_V5_PACK` is not. | Set `DDI_V5_PACK` to the file, or remove the pin. |
| `refusing to start: no keys file: <path> (create: ...)` | The `--keys` file does not exist. | Create it with `python3 -m api.keys add --client NAME --keys <path>` (A5). |
| `refusing to start: ValueError: keys file <path> must be mode 0600 (no group/other access)` | Other users can read the keys file. | `chmod 600 <path>`. For Docker, also make sure the container's user can read it. |
| `refusing host '0.0.0.0': loopback only (127.0.0.1/localhost); 0.0.0.0 only with DDI_IN_CONTAINER=1` | You asked the plain service to listen on all addresses. | Leave `--host` out (it defaults to 127.0.0.1) and use a reverse proxy. Inside the Docker image this is already set. |
| `bad --port` | The `--port` is not a number. | Give a number, for example `--port 18100`. |
| `usage: scripts/run.sh --table FILE.ddipack --keys FILE ...` | `--table` or `--keys` is missing, or an option is unknown. | Give both. |
| `refusing to start: cannot create <folder>` | No `--log` was given and the default log folder cannot be created. | Pass `--log <file>` in a folder you can write to, or set `DDI_STATE_DIR`. |
| `refusing to start: ValueError: could not convert string to float: ...` | `--rate` is not a number. | Use `--rate 50` or `--rate 50:100` (per second : burst). |
| `port <port> is in use` (one line, exit 3) | Another program uses the port, often a service you already started. | Stop it, or pick another `--port`. |

### Library, command and Docker

| What you see | What it means | Fix |
|---|---|---|
| `The virtual environment was not created successfully because ensurepip is not available` | The system package for `venv` is missing. | `sudo apt-get install -y python3-venv`, then make the environment again. |
| `error: externally-managed-environment` | You ran `pip` outside the virtual environment. | Run `. .venv/bin/activate` first. |
| `ERROR: No matching distribution found for setuptools>=61` | `pip` could not reach the package index. | Connect to the internet, or see C1. |
| `ddi-check: command not found` | The virtual environment is not active. | Run `. .venv/bin/activate` again. |
| `refused: no pin: give --expect-content-sha256 ...` (exit 3) | No fingerprint was given. | Add `--expect-content-sha256 <content-sha256>`. |
| `refused: VerifyError: content_sha256 <a> is not the expected <b>` (exit 3) | The pin belongs to another table. | Use the pin of this table. |
| `cannot read request: No such file or directory` (exit 1) | The request file name is wrong. | Check the file name. |
| `Bind for 127.0.0.1:18100 failed: port is already allocated` | Docker: the port is taken. | Stop the other service, or use `-p 127.0.0.1:18200:18100`. |
| `curl: (7) Failed to connect to 127.0.0.1 port 18100 ...: Connection refused` (newer `curl`: `Could not connect to server`) | Nothing is listening yet. | Start the service and wait for its `listening` line. |

If the service starts but a client gets `401 Unauthorized`: the key is wrong, was revoked, or the keys file was edited after its mode was loosened from 0600. Create a new key (A5). If a client gets `400` with `body is not valid JSON`, the request body is not JSON. See API.md.

If `docker run` prints `refusing to start: no such table file: /srv/ddi/table.ddipack`, the mount path before the colon is wrong. Use `$(pwd)/<file>` and check that the file exists on the host.

Still stuck? Send us the one-line message, the table id (`ls tables`), and the output of `python3 --version`. Never send the key.

## What was not run

These lines were not run while writing this page:

- The `apt-get`, `usermod`, `gh` and `chown` lines (they need administrator rights or a GitHub account).
- The sample outputs that may still show an earlier table (A9, C3, C4, B4) were not re-run for v5.0.1. The outputs of A7, A8 and A8b were captured from a v5.0.1 service.
- The container (Part B) and the systemd unit with the three data packs, and the upgrade steps, were not run as written; the service was started with `scripts/run.sh` and the same variables.
- The container build with its default base image `python:3.12-slim`, and `docker run --restart`.
- `pip install .` with a working package index. The install was run with `--no-build-isolation` and an already present `setuptools`, on Python 3.14.
- `systemctl` lines.
- Every macOS line and every Windows line. Neither is tested.
