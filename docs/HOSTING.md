# Hosting the DDI checker (the run book)

**Who this is for:** the team that runs the service on a Linux server.
**What you will have at the end:** a service you can start, watch, update, roll back and repair.

All commands on this page are for Linux. macOS: not yet tested (it ships an old shell, bash 3.2, and has `shasum -a 256` where Linux has `sha256sum`). Windows: not yet tested.
A run book is a page of steps for the people who keep a system running.

The checker is a small web service. It looks up drug pairs in a table file. It uses no model, no GPU and no internet at run time.

Read this page top to bottom once. After that, use it as a reference.

Related pages:

- [INSTALL.md](INSTALL.md): step-by-step install on an empty Ubuntu machine or with Docker.
- [API.md](API.md): how your EMR calls the service.
- [INTEGRATION.md](INTEGRATION.md): where to call it in a prescribing flow.
- [TABLE.md](TABLE.md): what the table is and how a new one is released.

Notes on the examples:

- Commands run from the root of a fresh clone of this repo, unless the text says otherwise.
- `<placeholders>` in angle brackets are for you to fill in.
- Output marked **(measured)** was captured by running the command. Output marked **(expected)** was not run here. It is what you should see.
- Table ids, checksums, sizes and counts are those of table `ddi-table-v1.1.4b-2933a696`. Speed, memory, load and Docker figures were measured earlier on Linux (Ubuntu 22.04, 8 cores) with table v1.0.5 and were not re-measured. Other tables give other sizes, checksums and counts. Use your table's own `.sha256` file and `RELEASE.json`.
- The download tag of that table is `table-ddi-table-v1.1.4b-2933a696`. There is no table tag named `v1.0.0`.
- Table v1.1.4b shows `refuted` as `false`: its review passed, but the result is not yet written into the file ([KNOWN-ISSUES.md](../KNOWN-ISSUES.md), section E). That is one reason this release is for integration and testing, not live prescribing.

Words used on this page:

- **Table**: the file that holds all the interaction knowledge.
- **Sidecar**: the small `.sha256` file beside the table.
- **Pin**: a table fingerprint you give the service, so it refuses any other table.
- **TLS reverse proxy**: a program in front of the service that encrypts the traffic and passes it on.
- **systemd**: Linux's manager for programs that must keep running.
- **p50, p99**: the time within which 50 or 99 of every 100 requests finished.
- **EMR**: the electronic medical record system where prescriptions are written.

## 1. What you need

### The machine

One process needs this. All numbers are measured.

| Resource | Needed | Measured |
|---|---|---|
| CPU | 1 core per process. 2 cores are comfortable. | One process uses one core. |
| RAM | 1 GB free per process. Plan 2 GB for the machine. | 740 MiB (about 775 MB) held by the process after start (table v1.0.5). |
| Disk | 150 MB free, plus the log. | Table file 56 MiB (59,109,376 bytes). The service also unpacks the table into a private temp folder: 50 MB. |
| Network | A port on localhost. Outbound: nothing. | The service never calls out. |
| GPU | None. | |

Each extra process loads its own copy of the table. Four processes need about 3 GB of RAM.

### Software

- Linux with `bash`.
- Python 3.10 or newer. The standard library is enough. There is nothing to `pip install`.
- A Docker host only if you choose the Docker path.
- A reverse proxy with TLS, such as nginx. You supply this. See section 5.

### Start time

The service does a full check of the table before it listens. It rebuilds the content fingerprint from every row, then warms its indexes.

Measured start with table v1.0.5, from running `scripts/run.sh` until `/v1/health` answers:

| Machine | Load average during the run | Start time |
|---|---|---|
| 8 cores | about 2 | 8.3 s, 8.2 s, 8.2 s (three runs) |

A busy machine is slower. Wait up to 60 s before you call the service "down". A load balancer must wait that long before it sends traffic. Elsewhere on this page "about 10 s" means a quiet machine.

## 2. The three files the service needs

| File | What it is | Where it comes from |
|---|---|---|
| `<table-id>.ddipack` | The table. One file. Read-only. | A release asset on the tag `table-<table-id>` of the GitHub repo. |
| `<table-id>.ddipack.sha256` | Two lines: `file_sha256 <hex>` and `content_sha256 <hex>`. | Same release. Same tag. |
| `keys.json` | The API keys, stored as hashes. | You create it on the host (section 4). |

The release also holds `RELEASE.json`. It is the table's own description. You do not need it to run the service. Keep a copy.

The table is never in git. Do not look for it in the clone.

## 3. Start the service

### 3.1 Plain path (no Docker)

Get the two table files from the release with `curl`, as below (your browser or `gh` also work). Put them in a folder, for example `tables/`.

Replace `<table-id>` everywhere it appears, here and in the blocks that follow:

```bash
mkdir -p tables
curl -fL -o tables/<table-id>.ddipack https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-<table-id>/<table-id>.ddipack
curl -fL -o tables/<table-id>.ddipack.sha256 https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-<table-id>/<table-id>.ddipack.sha256
ls -l tables
```

You should see the two files. For v1.1.4b the `.ddipack` is 59,109,376 bytes and the `.sha256` file 157 bytes.

Check the file against its sidecar yourself:

```bash
sha256sum tables/<table-id>.ddipack
cat tables/<table-id>.ddipack.sha256
```

The first command prints a long number and the file name. The number must equal `file_sha256`. For v1.1.4b:

```text
5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435  tables/ddi-table-v1.1.4b-2933a696.ddipack
file_sha256 5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435
content_sha256 d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

Create a first key. (For this test only, the keys file is in the code folder. For real use keep it outside, see section 4.)

```bash
python3 -m api.keys add --client first-test --keys keys.json
```

**(measured)**

```
key_id: k_e8307c05
client: first-test
key (shown once, store it safely): <the key>
```

Copy the key now. It is not stored anywhere. Only its hash is.

Start the service:

```bash
scripts/run.sh --table tables/<table-id>.ddipack --keys keys.json --port 18100
```

**(measured)** about 8 s later:

```
ddi-api listening on 127.0.0.1:18100 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

The command stays in the foreground. In production you run it under systemd (section 12).

What `run.sh` does before it starts the service:

1. It checks the table file against its sidecar.
2. It pins the table to the `content_sha256` in the sidecar.
3. It rebuilds the content fingerprint from the rows and compares.
4. It refuses to start if anything differs. Section 13 lists every refusal.

To pin a table to a fingerprint that you took from the release notes instead of the sidecar, add `--expect-content-sha256 <64-hex>` or set `DDI_TABLE_CONTENT_SHA256`. This is stronger. It also catches a table and a sidecar that were both replaced.

The service binds `127.0.0.1` only. It refuses any other host (section 13). Reach it from other machines through a reverse proxy (section 5).

The request log goes to `$DDI_STATE_DIR/requests.log`. If you do not set `DDI_STATE_DIR`, it is `$HOME/.ddi-checker/requests.log`. Pass `--log <file>` to choose another file.

### 3.2 Docker path

Build the image from the repo root. This pulls the Python base image, so it needs internet once:

```bash
docker build -f deploy/Dockerfile --build-arg DDI_VERSION=$(git rev-parse --short HEAD) -t ddi-checker:local .
```

The last lines name the image `ddi-checker:local`. Depending on your Docker, you see `naming to docker.io/library/ddi-checker:local` or `Successfully tagged ddi-checker:local`.

Run it. The table and the keys are mounted. They are never inside the image:

```bash
docker run --rm -p 127.0.0.1:18100:18100 --user "$(id -u):$(id -g)" \
  -v "$PWD/tables/<table-id>.ddipack:/srv/ddi/table.ddipack:ro" \
  -v "$PWD/tables/<table-id>.ddipack.sha256:/srv/ddi/table.ddipack.sha256:ro" \
  -v "$PWD/keys.json:/srv/ddi/keys.json:ro" \
  ddi-checker:local
```

You should see this line (the Docker run was measured with table v1.0.5; the table id and checksum shown here are v1.1.4b's). It was measured with a local Ubuntu base image (`--build-arg BASE=<image>`), because `python:3.12-slim` was not on the test machine:

```
ddi-api listening on 0.0.0.0:18100 table=ddi-table-v1.1.4b-2933a696 refuted=False content_sha256=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

Notes:

- The service listens on `0.0.0.0` only inside the container. `-p 127.0.0.1:18100:18100` keeps it on localhost of the host. Never publish it as `-p 18100:18100`.
- `keys.json` must be mode `0600` and readable by the user the container runs as. `--user "$(id -u):$(id -g)"` makes that your own user. Without `--user` the container runs as uid 10001, so run `sudo chown 10001 keys.json` first.
- The container needs a writable `/tmp` (about 50 MB for the unpacked table).
- To stop it: `docker stop -t 15 <container-name>`. It took under 1 second on the test machine.
- To change the table, start the container with other mounts.
- The full step-by-step is in [INSTALL.md](INSTALL.md).

### 3.3 First check

```bash
curl -s http://127.0.0.1:18100/v1/health
```

**(measured)**

```json
{"api_version": "v1", "engine_version": "1.0.1", "loaded_at": "2026-12-03T09:34:44Z", "pairs": 191776, "refuted": false, "service_version": "ddi-api-1.0.1", "signed": 411, "status": "ok", "table_id": "ddi-table-v1.1.4b-2933a696", "table_version": "ddi-table-v1.1.4b-2933a696"}
```

Then a real call (`<key>` is the key from section 3.1):

```bash
curl -s -X POST http://127.0.0.1:18100/v1/check \
  -H "Authorization: Bearer <key>" -H "Content-Type: application/json" \
  -d '{"items":[{"line_id":"1","text":"Warfarin 5 mg tablet"},{"line_id":"2","text":"Aspirin 75 mg"}],"client_ref":"smoke-test"}'
```

**(measured)** The answer holds one alert, grade `major`, between aspirin and warfarin. Everything else about the answer is in [API.md](API.md).

## 4. API keys

Rules:

- One key per client system. The EMR gets one. The lab system gets another. A test tool gets another.
- The key is random and 43 characters long. It is shown once, when you create it.
- The file stores only a SHA-256 hash of each key. Nobody can read a key back from the file.
- The keys file lives outside the repo. It must be mode `0600`. At start the service refuses a keys file with looser permissions. If the mode is loosened while the service runs, it keeps the keys it has until the file next changes. Then everybody gets `401` until you fix the mode. A restart refuses to start.
- Keys never go into git, tickets, chat or logs. The request log has the `key_id`, never the key.

### Create

```bash
python3 -m api.keys add --client <system-name> --keys <path>/keys.json
```

Use the system's name, for example `emr-prod`. The command creates the file if it is not there, with mode `0600`. Send the printed key to the client team through your secret store.

You do **not** restart the service. It re-reads the file when the file changes. **(measured)** A key created while the service ran worked on the next request.

### List

```bash
python3 -m api.keys list --keys <path>/keys.json
```

**(measured)**

```
k_e8307c05	first-test	2026-12-03T05:13:38Z
k_6be7ecb1	lab-test	2026-12-03T05:13:38Z
```

The columns are `key_id`, client name and creation time (UTC). The `key_id` is what you see in the request log.

### Revoke

There is no revoke command. You remove the entry from the file. Save the new file with mode `0600`:

```bash
python3 -I - <path>/keys.json <system-name> <<'PY'
import json, os, sys
path, client = sys.argv[1], sys.argv[2]
entries = [e for e in json.load(open(path)) if e.get("client") != client]
tmp = path + ".new"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, json.dumps(entries, indent=1).encode())
os.close(fd)
os.replace(tmp, path)
PY
```

You do not restart the service. **(measured)** The removed key got `401 unauthorized` on its next request.

If the file would become empty, the service keeps running but nobody can call it.

### Rotate

1. Create a new key for the same system (`add --client <system-name>`).
2. Give it to the client team. They deploy it.
3. Check the request log: the old `key_id` should stop appearing.
4. Revoke the old key. Both keys have the same client name, so remove by `key_id`: change the filter in the snippet above to `e.get("key_id") != "<old-key-id>"`.

If you suspect a leak, revoke first and issue a new key after.

## 5. TLS reverse proxy (nginx example)

The service speaks plain HTTP on localhost. Put a proxy in front of it. The proxy ends TLS and passes requests to `127.0.0.1:18100`.

Example `/etc/nginx/sites-available/ddi-checker`. This is an example. It was not run here. Adjust names and certificate paths.

```nginx
server {
    listen 443 ssl http2;
    server_name <checker.your-domain>;

    ssl_certificate     /etc/ssl/<your-cert>.pem;
    ssl_certificate_key /etc/ssl/<your-key>.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;

    # The service accepts at most 256 KB per request.
    client_max_body_size 256k;

    # Keep the health and version pages open to your monitoring only.
    location = /v1/health  { allow <monitor-ip>; deny all; proxy_pass http://127.0.0.1:18100; }
    location = /v1/version { allow <monitor-ip>; deny all; proxy_pass http://127.0.0.1:18100; }

    location /v1/ {
        proxy_pass         http://127.0.0.1:18100;
        proxy_http_version 1.1;
        proxy_set_header   Connection "";          # plain HTTP/1.1 to the service
        proxy_set_header   Host $host;
        proxy_set_header   Authorization $http_authorization;
        proxy_read_timeout 10s;
    }

    # Everything else (the old /check and /health aliases, scans) is closed.
    location / { return 404; }
}

server {
    listen 80;
    server_name <checker.your-domain>;
    return 301 https://$host$request_uri;
}
```

Then:

```bash
sudo ln -s /etc/nginx/sites-available/ddi-checker /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
curl -s https://<checker.your-domain>/v1/health
```

Expected: the same JSON as in section 3.3.

Points to know:

- The proxy must send `Content-Length`. The service refuses chunked request bodies (`400`). nginx does this by default when it buffers the body.
- Failed-key attempts are limited per remote address. Behind a proxy, every client shares the proxy's address, so the limit is shared too (section 8).
- Do not log the `Authorization` header in the proxy's access log.
- Limit who can reach port 443 with your firewall. Keep the EMR network in and everything else out.

## 6. Health and version, for monitoring

Both endpoints need no key.

| Endpoint | Use |
|---|---|
| `GET /v1/health` | Is it up, and which table is loaded? |
| `GET /v1/version` | Exactly which code and table? |

`/v1/health` fields (all from the real answer above):

| Field | Meaning |
|---|---|
| `status` | `ok` when the service is serving. |
| `table_id` / `table_version` | The loaded table. Alert if it is not the one you meant to run. |
| `pairs`, `signed` | Pair count and physician-signed pair count in the table. v1.1.4b: 191,776 and 411. |
| `refuted` | `true` when the table file records that it passed its independent review. Production must show `true`. Table v1.1.4b shows `false` (see the top of this page). |
| `loaded_at` | When the process finished loading (UTC). |
| `engine_version`, `service_version`, `api_version` | Code identity. |

`/v1/version` adds `content_sha256` (the table's fingerprint), `table_sha256` (the file's hash), `resolver_version`, `pack_format` and `pinned` (`true` when the table was checked against a fingerprint).

**(measured)**

```json
{"api_version": "v1", "content_sha256": "d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb", "engine_version": "1.0.1", "pack_format": "ddipack-1", "pinned": true, "resolver_version": "1.0.1", "service_version": "ddi-api-1.0.1", "table_id": "ddi-table-v1.1.4b-2933a696", "table_sha256": "5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435", "table_version": "ddi-table-v1.1.4b-2933a696"}
```


What to monitor:

1. **Up:** `GET /v1/health` returns `200` and `"status": "ok"`. Check every 30 s. Every answer, including errors, is JSON.
2. **Right table:** `table_version` equals the one you deployed, and `content_sha256` from `/v1/version` equals the fingerprint in the release notes.
3. **Refuted:** `refuted` is `true` for any table you use for live prescribing.
4. **Errors:** count `5xx` in the request log (section 7). Any `500` is worth a look.
5. **Latency:** watch `latency_ms` in the log. Alert if p99 goes over 25 ms for several minutes.
6. **Rate limited:** many `429` for one `key_id` means that client needs a higher limit or is looping.

The old paths `/health` and `/check` still work. They are aliases. Use `/v1/...` in new work.

## 7. The request log

Weekly digest of what the service did not say (unread lines, pairs with no data, withheld minors, needs-input counts): `python3 scripts/silence_digest.py requests.log`. Check a table against the golden set: `python3 -m canary --table FILE.ddipack --expect-content-sha256 HEX`.

One line of JSON per request. The file is `requests.log` in the state folder (or the file you gave with `--log`). It is created with mode `0600`.

A line looks like this **(measured)**:

```json
{"alerts_by_grade": {"major": 1}, "client_ref": "enc-123", "context_present": false, "key_id": "k_xxxxxxxx", "latency_ms": 0.31, "n_items": 3, "n_resolved": 2, "n_unresolved": 1, "no_data": [], "no_row_pairs": [], "path": "/v1/check", "status": 200, "ts": "2026-12-03T05:14:04.528295Z", "unresolved": ["zzqxv"]}
```

| Field | Meaning |
|---|---|
| `ts` | Time, UTC. |
| `path` | `/v1/check` or `/v1/resolve`. |
| `key_id` | Which client key. `null` when the key was wrong. |
| `status` | HTTP status returned. |
| `client_ref` | The opaque tag the client sent, or `null`. |
| `n_items`, `n_resolved`, `n_unresolved` | Counts of lines in the request. |
| `alerts_by_grade` | How many alerts of each grade were returned. |
| `context_present` | `true` if the client sent `context`. Its content is never logged. |
| `minor_withheld` | Minor alerts left out because `include_minor` was off. Written only when above 0. |
| `needs_input` | Count of `dose_advice` entries per `needs <input>` text. No patient value. Written only when not empty. |
| `unresolved` | The names the service could not match. Drug names only. Each is cut to 80 characters. |
| `no_data` | Drug names that were found but have no pair data in the table. |
| `no_row_pairs`, `no_row_pairs_total` | Pairs of drug names for which the table has no row (at most 200 are listed). |
| `latency_ms` | Time spent in the service. |

What is **not** in the log:

- No patient fields. A request may carry them in `context`; none of their values is logged.
- No request body. No dose text. No item text, except the names of items that did not resolve.
- No keys, no `Authorization` header.
- No IP addresses.

Your part of the promise:

- Tell the client teams that `client_ref` is written to the log. It must be an opaque order or visit tag. **Never put a patient name, MRN or contact number in it.** The service only accepts letters, digits and `. _ : -` up to 64 characters, but an MRN fits that pattern. Say it in your onboarding note.
- The unresolved names are the most useful data for the next table. See [INTEGRATION.md](INTEGRATION.md) for what to send back.

### Rotation (logrotate)

The service keeps the log file open. So use `copytruncate`. The service then keeps writing to the same file. **(measured)** After a forced rotation with `copytruncate`, run as an ordinary user on a test log, the next request wrote to the emptied file, and the mode stayed `0600`.

Example `/etc/logrotate.d/ddi-checker` for the systemd setup in section 12:

```
/var/lib/ddi-checker/requests.log {
    daily
    rotate 30
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    create 0600 ddi-checker ddi-checker
}
```

Test it without waiting:

```bash
sudo logrotate --debug /etc/logrotate.d/ddi-checker
sudo logrotate --force /etc/logrotate.d/ddi-checker
```

Size: one line is about 350 bytes. At 150 requests per second that is about 4.5 GB a day. Most sites run far less. Check `du` after a week and set `rotate` to match your disk.

The log is operational data. Keep it for as long as your policy needs. It holds no patient data.

## 8. Rate limits

Two limits. Both are token buckets. Both answer `429` with a `Retry-After` header (seconds).

| Limit | Default | Applies to | Change with |
|---|---|---|---|
| Requests | 50 per second, burst 100 | Each key | `--rate <per-second>[:<burst>]` |
| Failed keys | 10 per second, burst 20 | Each remote address | Fixed. It cannot be set through `scripts/run.sh`. |

**(measured)** 150 back-to-back requests on one key: 104 answered `200`, 46 answered `429`. The split depends on how fast the requests arrive. Forty requests with a wrong key: 20 answered `401`, then 20 answered `429`.

The `429` body is JSON, for example `{"error": "rate limit exceeded", "retry_after": 1, ...}`, and the answer has a `Retry-After: 1` header.

To raise the per-key limit under systemd, add `--rate 100:200` to the end of `ExecStart`. The limits are per process. A client spread over several processes gets the limit on each.

Other hard limits:

- Request body: 256 KB (262,144 bytes). Above that the answer is `413`. A client that is still sending may see a broken connection instead of the answer.
- Items per request: 200.
- Unknown fields in the request are rejected (`400`).

## 9. Updating the table, and rolling back

A table update needs **no code change**. You swap two files and restart.

### Layout that makes this easy

Keep every table you have ever run. Use a symlink for the one that is live:

```
/srv/ddi/
  ddi-table-v1.1.4b-2933a696.ddipack
  ddi-table-v1.1.4b-2933a696.ddipack.sha256
  <new-id>.ddipack
  <new-id>.ddipack.sha256
  table.ddipack          -> ddi-table-v1.1.4b-2933a696.ddipack
  table.ddipack.sha256   -> ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

**(measured)** The service starts and passes verification through such links, and switching the links and restarting works.
A symlink is a file name that points to another file.

### Update

1. Read the release notes of the new table. Note its `content_sha256`.
2. Download the new `.ddipack` and `.ddipack.sha256` from the release `table-<new-id>` into `/srv/ddi/`. Do not touch the old ones.
3. Check the file hash: `sha256sum /srv/ddi/<new-id>.ddipack` must equal `file_sha256` in the sidecar.
4. Switch the links:
   ```bash
   cd /srv/ddi
   ln -sfn <new-id>.ddipack table.ddipack
   ln -sfn <new-id>.ddipack.sha256 table.ddipack.sha256
   ```
5. Set the new fingerprint (only if you pin it, which you should):
   ```bash
   sudo systemctl edit ddi-checker
   ```
   Add:
   ```
   [Service]
   Environment=DDI_TABLE_CONTENT_SHA256=<new content_sha256>
   ```
6. Restart: `sudo systemctl restart ddi-checker`. Wait about 10 s.
7. Check: `curl -s http://127.0.0.1:18100/v1/version`. `table_version` and `content_sha256` must be the new ones.
8. Send one real check and look at the answer. Every answer also carries `table_version`, so your EMR can log which table produced an alert.

With Docker: start the container with the other two files mounted, and set `-e DDI_TABLE_CONTENT_SHA256=<new content_sha256>`.

A restart lets the requests in flight finish (see section 11). Calls that arrive while the service is down or starting are refused, so plan a short window, or run two processes and restart them one at a time behind the proxy (section 14).

### Roll back

You kept the old files. So:

1. Point the links back at the old pair.
2. Put the old `content_sha256` back in the pin (`systemctl edit ddi-checker`).
3. `sudo systemctl restart ddi-checker`.
4. `/v1/version` shows the old `table_version`.

The old table is still a verified, released table. Report the problem you saw with the new one (see [TABLE.md](TABLE.md) for how).

If you start with a mismatched pin, the service refuses to start (section 13). It never runs the wrong table by accident.

## 10. Backup

What to back up:

| Item | Why | How often |
|---|---|---|
| `keys.json` | If you lose it, every client needs a new key. | After every key change. Store it encrypted: it holds hashes, not keys, but still protect it. |
| The tables you run, with sidecars | Rollback needs them. | When you add one. They can also be re-downloaded from the release. |
| The systemd unit, drop-ins and proxy config | Rebuilding the host. | After a change. |
| `requests.log` and its rotations | Shadow-mode analysis and audit. | Per your policy. |

What does **not** need a backup:

- The code. It is in the repo. A clone at the same commit is the same service.
- The unpacked temp folder. The service rebuilds it at every start.

There is no database. The service holds no state between restarts.

To restore a host: install the repo and the unit, restore `keys.json`, put a table pair in `/srv/ddi/`, start the service.

## 11. Stopping

Stop with `systemctl stop ddi-checker` or by sending `SIGTERM` to the process.

**The service finishes its work before it exits.** This is called draining.

When the service gets the stop signal (`SIGTERM`):

1. It stops accepting new connections, within about a tenth of a second.
2. It answers every connection it had already accepted.
3. It waits at most 10 seconds for requests still running.
4. It cuts any request still running after that, and writes one line saying so.
5. It removes its temporary folder and exits with code 0.

What was measured:

- 8 requests sent a few milliseconds before the signal, 3 runs: all 24 answered `200`, and the service exited with code 0.
- A new connection after the service stopped: refused.

Good to know:

- Answers sent while draining carry `Connection: close`.
- An idle kept-open connection is closed at once. It does not delay the stop.
- A call sent on a kept-open connection at the same instant as the signal may get a connection error. The caller's retry covers it (section 16).
- Behind a load balancer (a program that shares calls between services), take the service out of the balancer first.
- Allow more than 10 seconds before a forced stop. The `systemd` default (90 s) is fine. For `docker stop`, add `-t 15`.

At start the service unpacks the table into a private folder `/tmp/ddi-pack-<random>` (50 MB).
It removes the folder on a normal exit and on `SIGTERM`.
After a crash or `kill -9`, the next start removes the old folders of the same user.
A folder from an older version may stay behind.
Remove such folders by hand, only when every copy of the service is stopped:

```bash
rm -rf /tmp/ddi-pack-*
```

Do not run that while any copy of the service is up. It would remove the live table folder of a running process.

## 12. Run it under systemd

The repo has a template unit: `deploy/ddi-checker.service`. It runs the service as its own user. It limits what the service may do.

One-time setup (layout: code in `/opt/ddi-checker`, tables in `/srv/ddi`, keys in `/etc/ddi-checker`):

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin ddi-checker
sudo git clone https://github.com/vinaybhardwaj-commits/even-ddi.git /opt/ddi-checker
sudo mkdir -p /srv/ddi /etc/ddi-checker
# copy the table pair into /srv/ddi/ and make the table.ddipack links (section 9)
sudo python3 -I -c 'import sys; sys.path.insert(0, "/opt/ddi-checker"); import api.keys as k; sys.exit(k.main(["add", "--client", "<system-name>", "--keys", "/etc/ddi-checker/keys.json"]))'
sudo chown ddi-checker:ddi-checker /etc/ddi-checker/keys.json
sudo chmod 600 /etc/ddi-checker/keys.json
sudo cp /opt/ddi-checker/deploy/ddi-checker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ddi-checker
```

Expected (not run here, it needs root on a real host):

```bash
systemctl status ddi-checker
```

```
● ddi-checker.service - DDI checker (standalone drug-interaction service)
     Active: active (running) since ...
```

If the `VERSION` file at the top of the code folder is missing, `engine_version` and `resolver_version` show `unknown`. Answers are not affected.

The unit file, as shipped:

```ini
[Unit]
Description=DDI checker (standalone drug-interaction service)
After=network.target

[Service]
Type=simple
User=ddi-checker
Group=ddi-checker
Environment=DDI_STATE_DIR=/var/lib/ddi-checker
# Optional: pin the table identity published by the knowledge side (else the sidecar's content_sha256 is used).
# Environment=DDI_TABLE_CONTENT_SHA256=<64 hex>
ExecStart=/opt/ddi-checker/scripts/run.sh --table /srv/ddi/table.ddipack --keys /etc/ddi-checker/keys.json --host 127.0.0.1 --port 18100
Restart=on-failure
RestartSec=5
StateDirectory=ddi-checker
PrivateTmp=true
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/ddi-checker
PrivateDevices=true
ProtectKernelTunables=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
CapabilityBoundingSet=
MemoryDenyWriteExecute=true

[Install]
WantedBy=multi-user.target
```

Things to know:

- The service writes only to `/var/lib/ddi-checker` (the request log) and its private `/tmp`.
- `Restart=on-failure` restarts it after a crash. It does **not** restart a refusal loop forever fast: a refused start exits with code `2` and systemd retries every 5 s. Read the journal (section 13).
- The unit was checked with `systemd-analyze verify deploy/ddi-checker.service`. About this unit it printed one line: `ddi-checker.service: Command /opt/ddi-checker/scripts/run.sh is not executable: No such file or directory`, because the code was not installed there. It also printed lines about other services on that machine. A full start under systemd was not run.
- Logs of the process itself (start-up lines and refusals) go to the journal: `journalctl -u ddi-checker -n 50`.

## 13. When it will not start

The service refuses to start rather than run something it cannot trust. A refusal exits with code `2` (a port that is already in use exits with `3`). The reason is one line on the error output, or in the journal.

The lines below were produced by running the command (measured), except the two about Python (`python >= 3.10 required` was not produced) and the general `VerifyError: ...` row. `<dir>` stands for the folder on the test machine.

| What you see | Cause | Fix |
|---|---|---|
| `refusing to start: no such table file: <dir>/nope.ddipack` | The `--table` path is wrong. | Fix the path. |
| `refusing to start: no sha256 sidecar: <dir>/t.ddipack.sha256` | The sidecar is not next to the table, or its name is wrong. It must be `<table file name>.sha256`. | Put the sidecar next to the table. Download it from the same release. |
| `refusing to start: sidecar t.ddipack.sha256 must hold exactly file_sha256 and content_sha256 (64 hex each)` | The sidecar is edited, cut short or is not the right file. | Download it again. |
| `refusing to start: table file sha256 <actual> does not match its sidecar <expected>` | **The checksum refusal.** The table file is damaged or was replaced. Common causes: a broken download, a partial copy, a table and a sidecar from different releases. | Download the table and the sidecar again from the same release. Compare the sizes with the release page. Do not edit the sidecar to make it pass. |
| `refusing to start: VerifyError: content_sha256 <actual> is not the expected <pin>` | The pin does not match the table. You changed the table but not `DDI_TABLE_CONTENT_SHA256` (or `--expect-content-sha256`). Or the table was altered. | Update the pin to the `content_sha256` of the table you mean to run (section 9). If it still fails, download the table again. |
| `refusing to start: VerifyError: ...` (other text) | The table failed its full check: a row or a file does not match the table's own description. | Download again. If it fails twice, do not run that table. Report it (see [TABLE.md](TABLE.md)). |
| `refusing to start: no keys file: <dir>/nokeys.json (create: python3 -m api.keys add --client NAME --keys FILE)` | The `--keys` file is not there. | Create it (section 4) or fix the path. |
| `refusing to start: ValueError: keys file <dir>/loose.json must be mode 0600 (no group/other access)` | Others can read the keys file. | `chmod 600 <keys file>`. In Docker, make it readable by the container's user (section 3.2). |
| `refusing to start: ValueError: keys file entry needs key_id and sha256` | The keys file is hand-edited and broken. | Restore it from backup. |
| `refusing to start: VerifyError: sidecar content_sha256 <a> != pack_meta <b>` | The sidecar belongs to another table. | Use the sidecar from the same release as the table. |
| `bad --port`, or a line starting `usage: scripts/run.sh` | An option is wrong or missing. | Give `--table` and `--keys`, and a number for `--port`. |
| `refusing to start: ValueError: could not convert string to float: ...` | `--rate` is not a number. | Use `--rate 50` or `--rate 50:100`. |
| `refusing host '0.0.0.0': loopback only (127.0.0.1/localhost); 0.0.0.0 only with DDI_IN_CONTAINER=1` | You asked for a public bind. The service will not do that on a normal host. | Use `--host 127.0.0.1` and a reverse proxy (section 5). |
| `refusing to start: python3 not found` | Python is not installed, or `DDI_PYTHON` points to a missing program. | Install Python 3.10 or newer. |
| `refusing to start: python >= 3.10 required` | The Python is too old. | Install a newer Python and set `DDI_PYTHON=python3.12` (or similar). |
| `refusing to start: NoPin: no pin: give --expect-content-sha256 ...` | You ran `api.serve` directly without a pin. `run.sh` always supplies one. | Start with `scripts/run.sh`. |
| `port <port> is in use` (one line, exit 3) | Another process has the port. Often an old copy of the service. | `ss -ltnp \| grep <port>` to find it. Stop it or use another `--port`. |
| `refusing to start: cannot create <dir>` | The state folder (`$DDI_STATE_DIR`, else `$HOME/.ddi-checker`) is not writable. | Set `DDI_STATE_DIR` to a folder the service user can write. |

The service starts, but something is wrong:

| Symptom | Likely cause | Fix |
|---|---|---|
| Every call gets `401` | Wrong key; revoked key; or the keys file was edited after its mode was loosened from `0600`. | Check the mode. `python3 -m api.keys list --keys <file>` shows whether the file loads. With a loose mode it ends in a long error whose last line says `must be mode 0600`. |
| Calls get `429` | The key's rate limit, or repeated wrong keys from one address. | Section 8. |
| `/v1/health` fails for 10 s after a start | The start is still verifying the table. | Wait. This is normal (section 1). |
| `table_version` is not the one you wanted | The links or the pin point to another table. | Section 9. |
| `refuted` is `false` | This is a staging table. | Do not use it for production. |
| Calls through the proxy get `502` | The service is down, or the proxy points to the wrong port. | `curl http://127.0.0.1:18100/v1/health` on the host. |
| Calls through the proxy get `400 chunked bodies not supported` | The client sends chunked bodies and the proxy passes them on. | Make the client send `Content-Length`, or let the proxy buffer requests. |

## 14. Capacity

From a load test of the service with table v1.0.5, API keys on and request log on:

- 200 made-up prescriptions, 4.7 lines each on average (1 to 14).
- Open loop: each request has a scheduled send time, and the clock starts then, so a slow answer that delays the next one is counted.
- One process, on a shared 8-core Linux machine. Treat the numbers as indicative.
- The load-test script in this copy of the code (`scripts/ddi_api_perf.py`) lacks one helper file, so you cannot repeat the run from a download yet.

| Requests per second | p50 | p95 | p99 | max | p99 under 25 ms? |
|---|---|---|---|---|---|
| 50 | 1.9 ms | 4.7 ms | 6.6 ms | 7.8 ms | yes |
| 100 | 1.7 ms | 5.0 ms | 7.3 ms | 9.0 ms | yes |
| 150 | 1.2 ms | 4.8 ms | 8.3 ms | 32.3 ms | yes |
| 200 | 1.6 ms | 5.4 ms | 10.4 ms | 31.3 ms | yes |
| 250 | 1.5 ms | 6.6 ms | 10.3 ms | 21.7 ms | yes |
| 300 | 2.0 ms | 6.7 ms | 13.5 ms | 37.5 ms | yes |

A single request, one client at a time: p50 0.9 ms, p99 4.4 ms.

So: **in this run one process kept p99 under 25 ms up to 300 requests per second, the highest rate tried.** A busier or slower machine does less. Plan on 150 per process to keep a margin.

Why one process is one core: Python runs one request at a time per process for this kind of work. A second process uses a second core.

To scale:

1. Start more processes on other ports (`--port 18101`, `18102`, ...). Under systemd, copy the unit as `ddi-checker@.service` or write one unit per port. Each process loads its own copy of the table (about 740 MiB each).
2. List them in the proxy as one `upstream` group:
   ```nginx
   upstream ddi_checker {
       server 127.0.0.1:18100;
       server 127.0.0.1:18101;
   }
   ```
   Then use `proxy_pass http://ddi_checker;` in the `location /v1/` block.
3. Remember the limits are per process (section 8). Two processes give a client twice the allowed rate.
4. Plan about 1 core and 1 GB of RAM per process, and 150 requests per second each.

Two processes also let you restart one at a time with no gap in service. Most hospitals call it once per prescription, which is a few requests per second. One process is enough for that.

## 15. Quick reference

| Task | Command |
|---|---|
| Start (plain) | `scripts/run.sh --table <file>.ddipack --keys <keys.json> --port 18100` |
| Create a key | `python3 -m api.keys add --client <name> --keys <keys.json>` |
| List keys | `python3 -m api.keys list --keys <keys.json>` |
| Is it up? | `curl -s http://127.0.0.1:18100/v1/health` |
| Which table? | `curl -s http://127.0.0.1:18100/v1/version` |
| Restart | `sudo systemctl restart ddi-checker` |
| Journal | `journalctl -u ddi-checker -n 50` |
| Request log | `/var/lib/ddi-checker/requests.log` (systemd setup) |
| Roll back a table | Section 9. |

## 16. Availability: a failed service now stops a clinic

The first deploying hospital's clinical lead decided that the EMR **fails closed**: a prescription with medicines is not submitted without an interaction check (see [INTEGRATION.md](INTEGRATION.md#if-the-checker-is-down-or-too-slow)). So when the service cannot be reached, doctors cannot submit. Plan for that:

1. **Run at least two copies** of the service, on two machines.
   - Give both the same table file and the same pin.
   - Put them behind a load balancer (a program that shares calls between them).
   - Let it check `GET /v1/health` and take out a copy that fails.
2. **Set a 2 second timeout in the EMR, and retry once.**
   - Retry on a connection error, a timeout, `429` or `5xx`.
   - Do not retry a `400` or `401`. Block the prescription and alert the person on call.
3. **Keep a local fallback inside the EMR server.** Use the library or `ddi-check` ([INSTALL.md](INSTALL.md), Part C).
   - Use the same table file and the same pin. It then gives the same answers.
   - Open the library once at start-up and keep it open. It used about 680 MiB of memory on the test machine.
   - Each `ddi-check` run loads the table again. That took about 8 seconds on the test machine, and longer on a busy one.
   - So an EMR not written in Python should rely on the second copy for each order.
   - Update the table in all places together. `table_version` in each answer shows a difference.
4. **Block the prescription only if the service and the fallback both fail.**

**What the doctor sees when blocked.** A plain message at the place where the prescription would be submitted, for example:

> Interaction check unavailable. This prescription cannot be submitted until the check has run. Wait a minute and try again. If it still fails, call <on-call number>.

It never says "no interactions", and it does not offer a way round it. At the same time the EMR logs the failure and raises an alarm to whoever is on call.

**Rehearse it before go-live.** The EMR team stops the service instances and the local fallback in a test environment, and checks: the prescription is blocked, the message reads as above, the alarm reaches the person on call, and submitting works again when the service is back. Repeat the rehearsal after any change to how the EMR calls the checker.

## 17. What was not run

These lines were not run while writing this page:

- The table download lines. A local copy of the v1.1.4b files was used.
- Everything with `sudo`: user creation, `chown`, `systemctl`, `journalctl`, the `/etc/logrotate.d` commands and the nginx commands.
- The nginx example itself. nginx was not on the test machine.
- The container build with its default base image `python:3.12-slim`.
- `rm -rf /tmp/ddi-pack-*`.
- `git clone` from GitHub.
- Every line on macOS or Windows. Neither is tested.
- The "fails closed" rehearsal (section 16). It needs your EMR.
