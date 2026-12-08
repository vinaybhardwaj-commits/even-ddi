# Install the DDI checker from an empty machine

**Who this is for:** the person who installs the checker.
**What you will have at the end:** a running checker that answers a first question.

To only look at the demo page (next version, not in the released v1.0.0), use [DEMO.md](../DEMO.md) instead.

> **V6.0 preview (`6.0.0-preview.1`, `options.v6`, opt-in): for testing, not for patient care.** Show this label on every screen that shows V6 output. The
> preview limits are in [V6.md](V6.md#preview-limits) and in `v6.limits` of every V6 answer. Read `v6.notes` as well: a route read as local, a dose row that is
> off and a contradiction in the patient facts are reported there.

## Which computers

| System | State |
|---|---|
| Linux (Ubuntu) | The commands on this page are written for it. Commands not run are listed in [What was not run](#what-was-not-run). |
| macOS | Not yet tested on macOS. It ships an old shell (bash 3.2). Differences are shown where we know them. |
| Windows | Not yet tested on Windows. Parts A and B are written for Linux. From the code, we expect the service (Part A) to refuse to start on Windows, because it checks Linux file permissions. Part C has Windows blocks. |

## About this page

This page takes you from a fresh Ubuntu machine to a first answer from the service.
Follow the steps in order. Each step shows the output you should see.

There are four ways to run the checker. They use the same engine and the same table file, refuse the same wrong checksum, and give the same answer and the same `table_version` for the same request. (`engine_version` is `1.0.0` for the service run from a clone (A7), for the library and for `ddi-check` (C4); the container (B4) shows the build's `DDI_VERSION` value.)

| Way | What it is | Choose it when | Section |
|---|---|---|---|
| **Service** | The HTTP API, run from a clone of the repository. | Many client systems, or an EMR that is not written in Python. | Part A (steps A1 to A9) |
| **Container** | The same service in a Docker image. | Your team deploys containers. | Part B (steps B1 to B5) |
| **Library** | `open_checker(...)` and `Checker.check(dict)` in Python. No server, no network, no key. | A Python system or a batch job. | Part C |
| **Command** | `ddi-check`: JSON request in, JSON answer out. No server, no network, no key. | Anything else: a program in any language runs the command. | Part C |

Do Part A first if you plan to use the service or the container: it is short, and it proves the table and key work. Part C needs only the clone and the table (steps A1 to A4). It needs no key.

A line marked **(expected)** is output we did not capture on a real run.
Other outputs were copied from runs on Linux (Ubuntu 22.04) with table v1.1.4b (`ddi-table-v1.1.4b-2933a696`).

Words used on this page:

- **Table**: the single file with all the interaction knowledge. It ends in `.ddipack`. It is not in git. You download it from a GitHub Release.
- **Sidecar**: the small `.sha256` file next to the table. It holds the table's checksums.
- **sha256 checksum**: a 64-character fingerprint of a file. If one byte changes, the fingerprint changes.
- **Pin**: give the service the table's fingerprint from the release page, so that it refuses any other table.
- **`refuted`**: `true` means an independent reviewer tried to find errors in the table and it passed. Table v1.1.4b shows `false`, because the review result is not yet written into the file ([KNOWN-ISSUES.md](../KNOWN-ISSUES.md), section E). It is one reason this release is not for live prescribing. [TABLE.md](TABLE.md#what-refuted-means) explains what it means.
- **Key**: a secret string that a client system sends with each request.
- **`<table-id>`**: the name of the table release, for example `ddi-table-v1.1.4b-2933a696` (the one used on this page). Its download address uses the tag `table-ddi-table-v1.1.4b-2933a696`. There is no table tag named `v1.0.0`.

The service needs no internet at run time. You only need internet for the install steps (apt, git clone, table download).

## What you need

- Ubuntu 22.04 or 24.04, 64-bit.
- A user who can run `sudo` (only for the apt step).
- About 2 GB RAM on the machine (the service itself needs 1 GB free) and 1 GB free disk. The v1.1.4b table file is 59,109,376 bytes (56 MiB). Measured on a 22.04 machine with the earlier table v1.0.5 (not re-measured): the running service used about 740 MiB of RAM, and a start took about 8 seconds. The start includes a full check of the table.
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

Every command below is run from this `even-ddi` folder.

### A3. Get the table

The table is a GitHub Release asset. The release tag is `table-<table-id>`. The files you need are three. (The release can hold other files, such as a training export. You do not need them.)

- `<table-id>.ddipack`
- `<table-id>.ddipack.sha256`
- `RELEASE.json`

Make a folder for them and download them. The repository is public, so **no login is needed**. The plain way, with curl only:

```bash
mkdir -p tables
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-<table-id>
for f in <table-id>.ddipack <table-id>.ddipack.sha256 RELEASE.json; do
  curl -fL -o "tables/$f" "$B/$f"
done
```

Or use the browser. Open the repository on GitHub, click **Releases**, open the release whose tag starts with `table-`, and download the three files into a folder called `tables` inside `even-ddi`.

Or use the GitHub command line tool (this one needs a GitHub account and `gh auth login`):

```bash
sudo apt-get install -y gh
gh auth login
mkdir -p tables
gh release download table-<table-id> --repo vinaybhardwaj-commits/even-ddi --pattern '<table-id>.ddipack*' --pattern RELEASE.json --dir tables
ls -l tables
```

You should see the three files. For v1.1.4b:

```
total 57772
-rw-r--r-- 1 you you    42094 ... RELEASE.json
-rw-r--r-- 1 you you 59109376 ... ddi-table-v1.1.4b-2933a696.ddipack
-rw-r--r-- 1 you you      157 ... ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

These are the sizes for v1.1.4b. They differ for other table releases.

The rest of this page uses the shell variable `T` for the table file. Set it once (replace the id):

```bash
T=tables/<table-id>.ddipack
```

### A4. Check the table checksum

The sidecar has two lines, `file_sha256` and `content_sha256`. Print the real checksum of your file and the one in the sidecar:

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

You should see two matching values. For the v1.1.4b file used on this page:

```
5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435
file_sha256 5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435
```

If the two values differ, the download is damaged. Download it again. Do not go on.

The service repeats this check every time it starts, and refuses to start on a mismatch. So this step is a safety check for you, not a requirement.

The `content_sha256` of v1.1.4b is `d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb`.

For extra safety, compare `content_sha256` in the sidecar with the value in the release notes on GitHub. Pin it in the service (see "Pin the table" in A6). Without a pin the service only compares the table with its own sidecar.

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
scripts/run.sh --table "$T" --keys keys.json --log requests.log --port 18100
```

The service starts in the foreground. After about 8 seconds you see one line:

```
ddi-api listening on 127.0.0.1:18100 table=<table-id> refuted=<True or False> content_sha256=<64 hex>
```

For v1.1.4b that is:

```
ddi-api listening on 127.0.0.1:18100 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

Leave this terminal open. Open a second terminal in the same folder for the next steps. (To stop the service, press Ctrl+C.)

What `run.sh` does before it starts: it checks Python, the table file, its sidecar and the keys file, and then verifies the table checksum. If anything is wrong it prints one line starting with `refusing to start` and exits with code 2. The troubleshooting section at the end lists each message and its fix.

Notes:

- The service listens on `127.0.0.1` only. Other machines cannot reach it. Put a TLS reverse proxy in front for real use (see HOSTING.md).
- `--log` is the request log. It holds no patient fields, but it does keep the text of lines the service could not read (see HOSTING.md). If you leave `--log` out, the log goes to `~/.ddi-checker/requests.log`.
- **Pin the table.** To make the service check the table against a checksum you got from a second place, add `--expect-content-sha256 <content-sha256-from-the-release-notes>`. Without it the service trusts the `content_sha256` line in the sidecar. That catches damage, but not a table and sidecar that were both replaced. Then `"pinned": true` in `/v1/version` only means the table matched the sidecar's own value.

### A7. Check health and version

In the second terminal:

```bash
curl -s http://127.0.0.1:18100/v1/health
```

Expected (one line; spaced out here to read):

```
{"api_version": "v1", "engine_version": "1.0.1", "loaded_at": "2026-12-03T09:34:44Z",
 "pairs": 191776, "refuted": false, "service_version": "ddi-api-1.0.1", "signed": 411,
 "status": "ok", "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

`"status": "ok"` means the service is up and the table is loaded. `engine_version` is the checker release, `1.0.1`; it changes with a new release.

```bash
curl -s http://127.0.0.1:18100/v1/version
```

Expected:

```
{"api_version": "v1", "content_sha256": "d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb",
 "engine_version": "1.0.1", "pack_format": "ddipack-1", "pinned": true,
 "resolver_version": "1.0.1", "service_version": "ddi-api-1.0.1",
 "table_id": "ddi-table-v1.1.4b-2933a696",
 "table_sha256": "5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435",
 "table_version": "ddi-table-v1.1.4b-2933a696"}
```

`"pinned": true` only says that the table matched *some* checksum. Without `--expect-content-sha256` that checksum is the sidecar's own value. Check that `content_sha256` in this answer equals the value on the release page. `table_sha256` is the file checksum from step A4. `/v1/health` and `/v1/version` need no key, so a monitoring tool can call them.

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
  "table_version": "ddi-table-v1.1.4b-2933a696",
  "engine_version": "1.0.1"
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

The container needs three read-only mounts: the table, its sidecar and the keys file. Run it as your own user so it can read your `keys.json` (which is mode 0600).

```bash
docker run --rm --name ddi-checker -p 127.0.0.1:18100:18100 \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/$T":/srv/ddi/table.ddipack:ro \
  -v "$(pwd)/$T.sha256":/srv/ddi/table.ddipack.sha256:ro \
  -v "$(pwd)/keys.json":/srv/ddi/keys.json:ro \
  ddi-checker:local
```

You should see, after about 8 seconds:

```
ddi-api listening on 0.0.0.0:18100 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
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

Expected: the same answers as in Part A, except `engine_version` and `resolver_version`: the image writes the build's `DDI_VERSION` value into its own `VERSION` file, so they show that value (a short repository hash, not the `1.0.1` shown in A7). Keep that in mind if you compare audit logs from Docker and from the plain service. If the plain service from Part A is still running on port 18100, stop it first (Ctrl+C), or use another host port, for example `-p 127.0.0.1:18200:18100` and then call port 18200.

### B5. Confirm it is not root

```bash
docker exec ddi-checker id
```

You should see your own user and group numbers, for example `uid=1000(...) gid=1000(...)`. Never `uid=0(root)`. (If you run the container without `--user`, it runs as uid 10001. Then `keys.json` must be readable by uid 10001: `sudo chown 10001 keys.json`.)

---

## Part C: library and command (no server)

Use this path when you do not want a service. There is no server, no network call and no key. The checker runs inside your program (library) or as a command that your program starts (command). Both use the table file and refuse a damaged or wrong table, just like the service.

You need steps A1 to A4 first (system packages, the clone, the table, the checksum), and the variable `T`. You do not need A5 or A6: there is no key.

### C1. Install

From the `even-ddi` folder. A virtual environment keeps it away from the system Python.

Linux (Ubuntu):

```bash
sudo apt-get install -y python3-venv python3-pip
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

The last line you should see starts `Successfully installed ddi-checker-1.0.1`.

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

# The table must be pinned. Use the content_sha256 from the release notes
# (or, for a quick test, the content_sha256 line of the sidecar file).
try:
    checker = open_checker("tables/<table-id>.ddipack",
                           expect_content_sha256="<content-sha256>")   # loads and checks the table once
except TableRefused as e:
    raise SystemExit("table refused: %s" % e)
answer = checker.check({"items": [{"text": "warfarin 5 mg tablet"},
                                  {"text": "aspirin 75 mg tablet"}]})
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

Save the program as `first.py`, fill in the two `<...>` places, and run `python first.py`. You should see:

```
major aspirin + warfarin
ddi-table-v1.1.4b-2933a696 1.0.1
```

- `open_checker(table, expect_content_sha256=None, expect_file_sha256=None, no_pin=False)` takes the table file and a pin: the `content_sha256` from the release page, or the `file_sha256` of the file (the environment variables `DDI_TABLE_CONTENT_SHA256` and `DDI_TABLE_FILE_SHA256` also pin). **With no pin it refuses**, unless you pass `no_pin=True`, which is for staging only. It loads and checks the table once; on the test machine the whole program took about 8 seconds and used about 680 MiB of memory. Open it once, when your program starts, and keep the `Checker` (it also works in a `with` block, which frees its temporary files on exit; call `checker.close()` otherwise).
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

The table must be pinned: give the `content_sha256` from the release notes with `--expect-content-sha256`, or the `file_sha256` of the file with `--expect-file-sha256` (the environment variables `DDI_TABLE_CONTENT_SHA256` and `DDI_TABLE_FILE_SHA256` work too). Without a pin the command refuses with exit code 3. `--no-pin-i-know` skips the pin; it is for staging only.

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

Each run loads and checks the table first. That takes several seconds (about 8 on the test machine). The command is right for a batch job, a script or a program that checks now and then. A program that checks many orders should use the library (kept open), the service or the container.

### C4. Same answers in all four ways

Run the same request through the service (A8), the library (C2) and the command (C3), and compare. The answers are the same, apart from `timing_ms` and `engine_version`. The library, `ddi-check` and the service run from a clone show `1.0.0` (the installed package version, or the `VERSION` file of the clone); Docker shows its build value. Leave those fields out when you compare. All four call one function.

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

1. Download the new table release (A3) into `tables/`. Keep the old files.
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

## Roll back

Stop the service and start it with the old table file (and its sidecar), exactly as in "Update the table". Check `/v1/version` shows the old `table_id`. Keep the last two tables on disk so a rollback takes one minute.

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
- `git clone` from GitHub. A local copy was used.
- The table download lines in A3. A local copy of the v1.1.4b files was used. The download of table v1.1.4b from the release has not been run; it was run on Linux for the earlier table v1.0.5.
- The container build with its default base image `python:3.12-slim`, and `docker run --restart`.
- `pip install .` with a working package index. The install was run with `--no-build-isolation` and an already present `setuptools`, on Python 3.14.
- `systemctl` lines.
- Every macOS line and every Windows line. Neither is tested.
