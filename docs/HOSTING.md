# Hosting the DDI checker

This page is for the team that runs the service. You host it. You monitor it. You update its table.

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
- The measured numbers are for table `ddi-table-v1.0.3-f7886242`. The current table is `ddi-table-v1.0.4-00ec364c`; its sizes, checksums and counts differ, so use the values in its own `.sha256` file and `RELEASE.json`. The method does not change.

## 1. What you need

### The machine

One process needs this. All numbers are measured.

| Resource | Needed | Measured |
|---|---|---|
| CPU | 1 core per process. 2 cores are comfortable. | One process uses one core. |
| RAM | 1 GB free per process. Plan 2 GB for the machine. | 650 MiB resident (667 MB) after start and after 150 requests (8-core machine, load average about 0.5). A second machine measured 653 MiB, still 653 MiB after 3,000 requests. |
| Disk | 150 MB free, plus the log. | Table file 50 MiB (52,576,256 bytes). The service also unpacks the table into a private temp folder: 46 MB. |
| Network | A port on localhost. Outbound: nothing. | The service never calls out. |
| GPU | None. | |

Each extra process loads its own copy of the table. Four processes need about 2.7 GB of RAM.

### Software

- Linux with `bash`.
- Python 3.10 or newer. The standard library is enough. There is nothing to `pip install`.
- A Docker host only if you choose the Docker path.
- A reverse proxy with TLS, such as nginx. You supply this. See section 5.

### Start time

The service does a full check of the table before it listens. It rebuilds the content fingerprint from every row, then warms its indexes.

Measured start, from running `scripts/run.sh` until `/v1/health` answers:

| Machine | Load average during the run | Start time |
|---|---|---|
| 8 cores | about 0.5 (quiet) | 7.0 s, 7.1 s, 7.4 s (three runs) |
| 12 cores | about 19 (very busy) | 20 to 22 s |

A busy machine is about three times slower. Wait up to 60 s before you call the service "down". A load balancer must wait that long before it sends traffic. Elsewhere on this page "about 10 s" means a quiet machine.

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

Get the two table files from the release (use your browser or `gh`). Put them in a folder, for example `tables/`:

```bash
mkdir -p tables
# download <table-id>.ddipack and <table-id>.ddipack.sha256 from the release into tables/
ls -l tables
```

Expected: the two files, the `.ddipack` about 52 MB.

Check the file against its sidecar yourself:

```bash
sha256sum tables/<table-id>.ddipack
cat tables/<table-id>.ddipack.sha256
```

The hash on the first line of the `sha256sum` output must equal `file_sha256`.

Create a first key:

```bash
python3 -m api.keys add --client first-test --keys keys.json
```

**(measured)**

```
key_id: k_02bfc660
client: first-test
key (shown once, store it safely): <the key>
```

Copy the key now. It is not stored anywhere. Only its hash is.

Start the service:

```bash
scripts/run.sh --table tables/<table-id>.ddipack --keys keys.json --port 18100
```

**(measured)** about 7 s later:

```
ddi-api listening on 127.0.0.1:18100 table=ddi-table-v1.0.3-f7886242 refuted=True content_sha256=d9d124e22d5a0ddb09743ef5c5d9360d842c6fd886daf699418c662f0e03ab11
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

Run it. The table and the keys are mounted. They are never inside the image:

```bash
docker run --rm -p 127.0.0.1:18100:18100 --user "$(id -u):$(id -g)" \
  -v "$PWD/tables/<table-id>.ddipack:/srv/ddi/table.ddipack:ro" \
  -v "$PWD/tables/<table-id>.ddipack.sha256:/srv/ddi/table.ddipack.sha256:ro" \
  -v "$PWD/keys.json:/srv/ddi/keys.json:ro" \
  ddi-checker:local
```

Expected (not run here, because the base image is not available on the machine used to write this page):

```
ddi-api listening on 0.0.0.0:18100 table=ddi-table-v1.0.3-f7886242 refuted=True content_sha256=d9d124e2...
```

Notes:

- The service listens on `0.0.0.0` only inside the container. `-p 127.0.0.1:18100:18100` keeps it on localhost of the host. Never publish it as `-p 18100:18100`.
- `keys.json` must be mode `0600` and readable by the user the container runs as. `--user "$(id -u):$(id -g)"` makes that your own user. Without `--user` the container runs as uid 10001, so run `sudo chown 10001 keys.json` first.
- The container needs a writable `/tmp` (about 46 MB for the unpacked table).
- To change the table, start the container with other mounts.
- The full step-by-step is in [INSTALL.md](INSTALL.md).

### 3.3 First check

```bash
curl -s http://127.0.0.1:18100/v1/health
```

**(measured)**

```json
{"api_version": "v1", "engine_version": "1.0.0", "loaded_at": "2026-12-02T17:00:52Z", "pairs": 187548, "refuted": true, "service_version": "ddi-api-1.0.0", "signed": 376, "status": "ok", "table_id": "ddi-table-v1.0.3-f7886242", "table_version": "ddi-table-v1.0.3-f7886242"}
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
k_02bfc660	first-test	2026-12-02T17:00:47Z
k_b83b7f0b	lab-test	2026-12-02T17:00:47Z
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
| `pairs`, `signed` | Pair count and physician-signed pair count in the table. v1.0.3: 187,548 and 376. |
| `refuted` | `true` when the table passed its independent review. Production must show `true`. |
| `loaded_at` | When the process finished loading (UTC). |
| `engine_version`, `service_version`, `api_version` | Code identity. |

`/v1/version` adds `content_sha256` (the table's fingerprint), `table_sha256` (the file's hash), `resolver_version`, `pack_format` and `pinned` (`true` when the table was checked against a fingerprint).

**(measured)**

```json
{"api_version": "v1", "content_sha256": "d9d124e22d5a0ddb09743ef5c5d9360d842c6fd886daf699418c662f0e03ab11", "engine_version": "1.0.0", "pack_format": "ddipack-1", "pinned": true, "resolver_version": "1.0.0", "service_version": "ddi-api-1.0.0", "table_id": "ddi-table-v1.0.3-f7886242", "table_sha256": "88412e17fdae92c04503f500993f2870e1a123e07d72279bb22d8cf9c8b778ab", "table_version": "ddi-table-v1.0.3-f7886242"}
```


What to monitor:

1. **Up:** `GET /v1/health` returns `200` and `"status": "ok"`. Check every 30 s. Every answer, including errors, is JSON.
2. **Right table:** `table_version` equals the one you deployed, and `content_sha256` from `/v1/version` equals the fingerprint in the release notes.
3. **Refuted:** `refuted` is `true`.
4. **Errors:** count `5xx` in the request log (section 7). Any `500` is worth a look.
5. **Latency:** watch `latency_ms` in the log. Alert if p99 goes over 25 ms for several minutes.
6. **Rate limited:** many `429` for one `key_id` means that client needs a higher limit or is looping.

The old paths `/health` and `/check` still work. They are aliases. Use `/v1/...` in new work.

## 7. The request log

One line of JSON per request. The file is `requests.log` in the state folder (or the file you gave with `--log`). It is created with mode `0600`.

A line looks like this **(measured)**:

```json
{"alerts_by_grade": {"major": 1}, "client_ref": "enc-123", "context_present": false, "key_id": "k_xxxxxxxx", "latency_ms": 0.592, "n_items": 3, "n_resolved": 2, "n_unresolved": 1, "no_data": [], "no_row_pairs": [], "path": "/v1/check", "status": 200, "ts": "2026-12-02T17:01:05.804674Z", "unresolved": ["zzqxv"]}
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
| `context_present` | `true` if the client sent the reserved `context` field. Its content is never logged. |
| `unresolved` | The names the service could not match. Drug names only. Each is cut to 80 characters. |
| `no_data` | Drug names that were found but have no pair data in the table. |
| `no_row_pairs`, `no_row_pairs_total` | Pairs of drug names for which the table has no row (at most 200 are listed). |
| `latency_ms` | Time spent in the service. |

What is **not** in the log:

- No patient fields. The API has none. A request holds drug lines and an optional tag.
- No request body. No dose text. No item text, except the names of items that did not resolve.
- No keys, no `Authorization` header.
- No IP addresses.

Your part of the promise:

- Tell the client teams that `client_ref` is written to the log. It must be an opaque order or visit tag. **Never put a patient name, MRN or contact number in it.** The service only accepts letters, digits and `. _ : -` up to 64 characters, but an MRN fits that pattern. Say it in your onboarding note.
- The unresolved names are the most useful data for the next table. See [INTEGRATION.md](INTEGRATION.md) for what to send back.

### Rotation (logrotate)

The service keeps the log file open. So use `copytruncate`. The service then keeps writing to the same file. **(measured)** After a copy and truncate, the next request wrote to the emptied file, and the mode stayed `0600`.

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

**(measured)** 150 back-to-back requests on one key: 123 answered `200`, 27 answered `429`. Forty requests with a wrong key: 20 answered `401`, then 20 answered `429`.

The `429` body is JSON, for example `{"error": "rate limit exceeded", "retry_after": 1, ...}`.

To raise the per-key limit under systemd, add `--rate 100:200` to the end of `ExecStart`. The limits are per process. A client spread over several processes gets the limit on each.

Other hard limits:

- Request body: 256 KB (`413` above that).
- Items per request: 200.
- Unknown fields in the request are rejected (`400`).

## 9. Updating the table, and rolling back

A table update needs **no code change**. You swap two files and restart.

### Layout that makes this easy

Keep every table you have ever run. Use a symlink for the one that is live:

```
/srv/ddi/
  ddi-table-v1.0.3-f7886242.ddipack
  ddi-table-v1.0.3-f7886242.ddipack.sha256
  <new-id>.ddipack
  <new-id>.ddipack.sha256
  table.ddipack          -> ddi-table-v1.0.3-f7886242.ddipack
  table.ddipack.sha256   -> ddi-table-v1.0.3-f7886242.ddipack.sha256
```

**(measured)** The service starts and passes verification through such symlinks.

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

**The service drains before it exits.** On `SIGTERM` the service stops accepting new connections (a new call is refused; the refusal starts within about a tenth of a second), answers every connection it had already accepted, lets the requests in flight finish (at most 10 seconds), then removes its temp folder and exits with code 0. What was measured: 8 concurrent requests sent a few milliseconds before `SIGTERM`, 20 runs, all answered `200`; a slow request (body still arriving when the signal came) answered `200`; a new connection after the signal refused; exit code 0 and no line on standard error. Answers sent during the drain carry `Connection: close`, and a kept-alive connection that is only waiting for its next request is closed at once, so a client that pools connections does not hold the stop (measured: under 1 second). A new call sent on a kept-alive connection in the same instant as the signal may get a connection error instead of an answer; the EMR's retry (section 16) covers it. If a request is still running after 10 seconds it is cut, and one line says so on standard error (the line counts requests being served, never idle connections). Behind a load balancer, take the instance out of rotation first (health check failing or the balancer's drain), then stop it. Set the systemd or Docker stop timeout above 10 seconds (the defaults, 90 s and 10 s, are fine for systemd; for `docker stop` use `-t 15`).

At start the service unpacks the table into a private folder `/tmp/ddi-pack-<random>` (46 MB). It removes the folder when it exits normally and when it receives `SIGTERM` (what `systemctl stop` and `docker stop` send). Each folder holds a file that names its owner process. At the next start, the service removes the folders of its own user whose owner process is no longer running (for example after `kill -9` or a crash). A folder with no owner file (for example one left by an older version) is not an owner's folder: do not count on it being removed. Clean those up by hand, only when the service is stopped:

```bash
rm -rf /tmp/ddi-pack-*
```

Do not run that while any copy of the service is up. It would remove the live table folder of a running process.

## 12. Run it under systemd

The repo has a template unit: `deploy/ddi-checker.service`. It runs the service as its own user. It limits what the service may do.

One-time setup (layout: code in `/opt/ddi-checker`, tables in `/srv/ddi`, keys in `/etc/ddi-checker`):

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin ddi-checker
sudo git clone <repo-url> /opt/ddi-checker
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
- The unit was checked with `systemd-analyze verify` on the machine used for this page: it parses. The paths it names did not exist there, so the only complaint was the missing `/opt/ddi-checker/scripts/run.sh`. A full start under systemd was not run here.
- Logs of the process itself (start-up lines and refusals) go to the journal: `journalctl -u ddi-checker -n 50`.

## 13. When it will not start

The service refuses to start rather than run something it cannot trust. A refusal exits with code `2` (a port that is already in use exits with `3`). The reason is one line on the error output, or in the journal.

Every line below was produced by running the command (measured). `<dir>` stands for the folder on the test machine.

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
| `refusing host '0.0.0.0': loopback only (127.0.0.1/localhost); 0.0.0.0 only with DDI_IN_CONTAINER=1` | You asked for a public bind. The service will not do that on a normal host. | Use `--host 127.0.0.1` and a reverse proxy (section 5). |
| `refusing to start: python3 not found` | Python is not installed, or `DDI_PYTHON` points to a missing program. | Install Python 3.10 or newer. |
| `refusing to start: python >= 3.10 required` | The Python is too old. | Install a newer Python and set `DDI_PYTHON=python3.12` (or similar). |
| `refusing to start: NoPin: no pin: give --expect-content-sha256 ...` | You ran `api.serve` directly without a pin. `run.sh` always supplies one. | Start with `scripts/run.sh`. |
| `port <port> is in use` (one line, exit 3) | Another process has the port. Often an old copy of the service. | `ss -ltnp \| grep <port>` to find it. Stop it or use another `--port`. |
| `refusing to start: cannot create <dir>` | The state folder cannot be created (no `HOME`, or read-only). | Set `DDI_STATE_DIR` to a folder the service user can write. |

The service starts, but something is wrong:

| Symptom | Likely cause | Fix |
|---|---|---|
| Every call gets `401` | Wrong key; revoked key; or the keys file was edited after its mode was loosened from `0600`. | Check the mode. `python3 -m api.keys list --keys <file>` shows whether the file loads. |
| Calls get `429` | The key's rate limit, or repeated wrong keys from one address. | Section 8. |
| `/v1/health` fails for 10 s after a start | The start is still verifying the table. | Wait. This is normal (section 1). |
| `table_version` is not the one you wanted | The links or the pin point to another table. | Section 9. |
| `refuted` is `false` | This is a staging table. | Do not use it for production. |
| Calls through the proxy get `502` | The service is down, or the proxy points to the wrong port. | `curl http://127.0.0.1:18100/v1/health` on the host. |
| Calls through the proxy get `400 chunked bodies not supported` | The client sends chunked bodies and the proxy passes them on. | Make the client send `Content-Length`, or let the proxy buffer requests. |

## 14. Capacity

From the load test of the service, with the real table, API keys on and request log on:

- 200 different realistic prescriptions, 4.7 lines each on average (1 to 14).
- Measured open loop: each request has a scheduled send time, and the clock starts then, so a slow answer that delays the next one is counted. That is how a real EMR behaves.
- One process, on a shared 8-core Linux box. The box was in use by other jobs, so treat the numbers as indicative.

| Requests per second | p50 | p95 | p99 | max | p99 under 25 ms? |
|---|---|---|---|---|---|
| 50 | 2.7 ms | 8.7 ms | 14.9 ms | 19.4 ms | yes |
| 100 | 2.8 ms | 10.3 ms | 16.7 ms | 30.5 ms | yes |
| 150 | 3.9 ms | 16.6 ms | 21.8 ms | 31.4 ms | yes |
| 200 | 4.1 ms | 16.3 ms | 28.9 ms | 38.4 ms | no |
| 250 | 4.3 ms | 22.1 ms | 34.3 ms | 56.0 ms | no |
| 300 | 5.1 ms | 40.2 ms | 59.0 ms | 120.4 ms | no |

A single request, one client at a time: p50 1.55 ms, p99 10.2 ms.

So: **one process keeps p99 under 25 ms up to 150 requests per second.** Above that, run more processes.

Why one process is one core: Python runs one request at a time per process for this kind of work. A second process uses a second core.

To scale:

1. Start more processes on other ports (`--port 18101`, `18102`, ...). Under systemd, copy the unit as `ddi-checker@.service` or write one unit per port. Each process loads its own copy of the table (about 650 MiB each).
2. List them in the proxy as one `upstream` group:
   ```nginx
   upstream ddi_checker {
       server 127.0.0.1:18100;
       server 127.0.0.1:18101;
   }
   ```
   Then use `proxy_pass http://ddi_checker;` in the `location /v1/` block.
3. Remember the limits are per process (section 8). Two processes give a client twice the allowed rate.
4. Plan about 1 core and 1 GB of RAM per process, 150 requests per second each.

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

1. **Run at least two instances** of the service on two machines (or two containers on two hosts), each with the same table file and the same pin, behind a **health-checked load balancer**. Use `GET /v1/health` as the check; take an instance out when it fails. Two instances also let you update or restart one at a time (section 9, section 11).
2. **Client timeout and one retry.** The EMR calls with a 2 second timeout. On a connection error, a timeout, `429` or `5xx`, it retries once on the second instance (if the balancer does not already do that). A `400` or `401` is not retried: the prescription is blocked and the person on call is alarmed (the request or the key is wrong).
3. **Keep the library (or `ddi-check`) inside the EMR server as the local fallback**, loaded with the **same table file and the same pin** (INSTALL.md, Part C). If the service cannot be reached, the EMR runs the check locally, so the check still happens. It gives the same answer as the service for the same request. Open the library once at start-up and keep it open; each `ddi-check` run loads the table again (seconds), so use it for a fallback batch, not for each order. Be plain about the limit: one `ddi-check` run took 21 seconds and about 670 MiB of memory on a busy machine, and an open library costs about 650 MiB in the EMR server. An EMR that is not written in Python cannot keep the library open, so for it the second instance is the only per-order fallback. Update the table in the service instances and in the EMR's copy together: a table version that differs between them is visible in `table_version`.
4. **Only if both the service and the local check fail** is the prescription blocked.

**What the doctor sees when blocked.** A plain message at the place where the prescription would be submitted, for example:

> Interaction check unavailable. This prescription cannot be submitted until the check has run. Wait a minute and try again. If it still fails, call <on-call number>.

It never says "no interactions", and it does not offer a way round it. At the same time the EMR logs the failure and raises an alarm to whoever is on call.

**Rehearse it before go-live.** The EMR team stops the service instances and the local fallback in a test environment, and checks: the prescription is blocked, the message reads as above, the alarm reaches the person on call, and submitting works again when the service is back. Repeat the rehearsal after any change to how the EMR calls the checker.
