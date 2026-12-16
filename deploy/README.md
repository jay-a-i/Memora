# Production deployment runbook

This stack runs the whole backend on **one small VM** and serves the
frontend from **Cloudflare Pages**:

```text
Browser ──► https://app.<DOMAIN>        (Cloudflare Pages, static build)
Browser ──► https://api.<DOMAIN>        (Caddy :443 on the VM)
                                      └─► backend:8000 (one process)
                                            ├─► postgres (pgvector, internal)
                                            └─► redis (internal, rate limits)
```

Only Caddy publishes ports. Postgres and Redis live on an internal Docker
network and are unreachable from the internet. The backend stays
single-process (`WEB_CONCURRENCY=1`) with uploads on local disk — that is
a deliberate constraint of the app, not a simplification to "fix" later
without reading `backend/README.md` ("Deployment constraints").

Work through the sections in order the first time. Later, day-2 operations
are [Updates](#updates-and-rollback) and [Backups](#backups-and-restore).

> **⚠️ Read before you rely on this VM: Oracle Always Free instances can be
> reclaimed when idle.** Oracle periodically reclaims idle Always Free
> compute instances. Read Oracle's *current* rules in your account/console
> before trusting this VM with anything you cannot afford to lose — rules
> and thresholds change, and other operators often suggest upgrading to
> Pay As You Go to avoid reclamation. Treat that as a community suggestion
> to evaluate, not a fact. What protects you either way: the nightly
> off-VM backups below, and keeping your real secrets (provider keys) only
> in the provider dashboards, where you can rotate them on a new VM.

## 1. Create the Oracle account and pick a home region

1. Create an Oracle Cloud account (Always Free tier).
2. When prompted, pick a **home region near your users** (for example a
   region in India if your users are there). The home region **cannot be
   changed later**, and Always Free Ampere A1 capacity is per home region.
3. Add a payment card when asked (required to activate Always Free
   resources; you are not agreeing to paid usage).

## 2. Create the Ampere A1 instance

1. **Compute → Instances → Create instance.**
2. Image: **Ubuntu 24.04** (Canonical). Shape: **Ampere (ARM) →
   VM.Standard.A1.Flex**, 2 OCPU / 12 GB RAM (the Always Free maximum).
3. Boot volume: 50 GB is a comfortable start (free allowance is pooled
   across boot + block volumes; leave headroom for Docker images and
   dumps). Larger is fine, but remember backups must leave the VM anyway.
4. Networking: assign a public IPv4 address. Note it down — it is your
   Cloudflare DNS target and it changes if the instance is recreated.
5. SSH keys: **add your public key only; disable password authentication**
   (default for the cloud image). Save the matching private key somewhere
   safe; there is no password fallback.
6. Create. Wait until the instance state is **Running**.

### "Out of host capacity" error

If creation fails with *Out of host capacity*, the region/availability
domain is simply full right now — this is common for Always Free A1 and
not a mistake in your form. Workarounds, in order:

- Retry in a **different availability domain** in the same home region.
- Retry at different times of day for a few days (capacity frees up as
  instances are reclaimed — the same mechanism warned about above).
- Keep requests minimal and identical each attempt (same shape/image);
  scripting retries is common, but stay within Oracle's terms.
- Only as a last resort, consider a different home region — remember it
  can never be changed afterwards and decides where Always Free capacity
  and latency live.

## 3. Open the network: security list **and** instance firewall

Both layers must allow the same ports; either one alone blocks traffic.

**VCN security list** (Networking → Virtual Cloud Networks → your VCN →
Security Lists) — add ingress rules:

| Source | Protocol/port | Purpose |
| --- | --- | --- |
| `0.0.0.0/0` | TCP 80 | HTTP → HTTPS redirect + ACME challenges |
| `0.0.0.0/0` | TCP 443 (and UDP 443) | HTTPS API |
| `<your-IP>/32` | TCP 22 | SSH, only from where you administer from |

**Instance firewall**: Oracle Ubuntu images ship restrictive `iptables`
rules (an `INPUT` chain that drops most inbound traffic), persisted via
`netfilter-persistent`. HTTP/HTTPS may still be blocked after the
security list allows them. From your SSH session, add the holes
*above* the existing drop rule, then persist — carefully, without
locking yourself out (your established SSH accept rule must stay, and
test a second session before closing the first):

```bash
sudo iptables -I INPUT -p tcp --dport 22 -s YOUR.IP.ADDRESS/32 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
sudo iptables -L INPUT -n --line-numbers   # verify order: ACCEPTs before the final DROP
```

Do not flush the table (`iptables -F`) — you would remove Oracle's
baseline rules (including loopback and established-connection handling)
and can lock yourself out of the instance.

## 4. First boot: user, updates, swap, Docker

SSH in with your key (`ssh ubuntu@<VM-IP>`), then:

```bash
# A named, non-root operator account (you will deploy as this user;
# keep the ubuntu account as the break-glass account).
sudo adduser deploy
sudo usermod -aG sudo deploy

# Automatic security updates.
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades   # enable if prompted

# A small swap file (the arm64 image build spikes memory; 4 GB is enough
# as a safety net, not as RAM).
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Docker Engine + Compose plugin (official convenience script), then let
# the deploy user run it. Note: membership in the docker group is
# effectively root-equivalent — that's accepted for a single-operator VM.
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker deploy
```

Log out and back in as `deploy` (for the group to take effect), then
verify: `docker version` and `docker compose version`.

## 5. Clone and configure

```bash
sudo mkdir -p /opt/memora && sudo chown deploy:deploy /opt/memora
git clone <your-repo-url> /opt/memora
cd /opt/memora
cp deploy/.env.production.example deploy/.env.production
chmod 600 deploy/.env.production
```

Fill `deploy/.env.production` (it is git-ignored; never commit it):

- Replace **every `change_me...`** with a real value. Generate strong
  passwords with e.g. `openssl rand -hex 24`. **`POSTGRES_PASSWORD` and
  `REDIS_PASSWORD` must contain only letters and digits** — Compose
  inserts them into `DATABASE_URL`/`REDIS_URL`, so symbols would corrupt
  the URL (`deploy.sh` checks this and fails with a clear message).
  `POSTGRES_PASSWORD` and the
  password inside `DATABASE_URL` must match each other (compose also
  builds `DATABASE_URL` from `POSTGRES_PASSWORD`, so keep them the same),
  likewise `REDIS_PASSWORD` / `REDIS_URL`.
- `DOMAIN` = your registrable domain (the example ships the current one;
  change it here only — code never hardcodes it).
- `LLM`, `EMBEDDING_MODEL`, `MODEL_PRICES`: copy the real model ids and
  per-token prices from the provider pages (see "Setting prices" in
  `backend/README.md`). Prices must not be zero in production unless the
  model id ends in `:free`.
- `EMBEDDING_PRICE_PER_MTOK_USD`: the real Cohere price per million
  tokens (§ "Setting prices" in `backend/README.md`).
- SMTP: a real mailbox/relay with `starttls`, or signup verification mail
  will fail (signup still succeeds; users can resend).
- `APP_ENV=production` is already set in the template. **Verify it stays
  `production`** before the first start: with placeholders or an insecure
  cookie the backend now refuses to boot — that refusal is the guardrail
  working, fix the env value it names rather than working around it.

Sanity-check the stack renders before building anything:

```bash
docker compose --env-file deploy/.env.production \
  -f deploy/docker-compose.prod.yml config --quiet && echo "compose OK"
```

## 6. DNS (Cloudflare, DNS only at first)

In the Cloudflare dashboard for your domain, add:

| Type | Name | Content | Proxy |
| --- | --- | --- | --- |
| A | `api` | `<VM public IPv4>` | **DNS only (grey cloud)** |

DNS-only is deliberate at first: the proxy's timeouts and body-size caps
interfere with long SSE streams and 25 MB uploads, while Caddy terminates
TLS at the origin and gets a public certificate for `api.<DOMAIN>`
automatically once DNS resolves to the VM and ports 80/443 are open.
(The frontend's Pages custom domain, `app.<DOMAIN>`, is attached in the
Pages dashboard in step 8 — not as a manual record here.)

## 7. First deploy

```bash
cd /opt/memora
docker compose --env-file deploy/.env.production \
  -f deploy/docker-compose.prod.yml up -d --build
docker compose --env-file deploy/.env.production \
  -f deploy/docker-compose.prod.yml ps
```

What to expect: `postgres` and `redis` become healthy, the one-shot
`migrate` service runs `alembic upgrade head` against the empty database
(baseline creates the `vector` extension and all tables) and exits 0,
then `backend` starts and `caddy` obtains the TLS certificate. First
boot under emulation-free native arm64 still takes a minute or two;
watch with `docker compose ... logs -f backend caddy` if anything stalls.

Then smoke-test the public surface (the two checks that need a login are
skipped until you set test credentials — see step 9):

```bash
deploy/smoke.sh https://api.<DOMAIN>/api/v1 https://app.<DOMAIN>
```

## 8. Frontend on Cloudflare Pages

Create a Pages project from the same repository with:

| Setting | Value |
| --- | --- |
| Root directory | `frontend` |
| Build command | `npm ci && npm run build` |
| Build output directory | `dist` |
| Node.js version | `22` (`frontend/.nvmrc` pins it; also set `NODE_VERSION=22` if needed) |
| `VITE_API_BASE_URL` | `https://api.<DOMAIN>/api/v1` |

`VITE_API_BASE_URL` is baked in **at build time** — changing the API
domain later means changing this variable and rebuilding. Attach the
custom domain `app.<DOMAIN>` to the Pages project. The SPA fallback
(`public/_redirects`) and security headers (`public/_headers`) ship with
the build; see `frontend/README.md` for the full list, including why
there is intentionally no CSP yet.

## 9. First admin, test credits, and the login checks

Sign up through the UI, then promote yourself (email verification still
applies — verify via the emailed link first, or set it in SQL):

```bash
cd /opt/memora
docker compose --env-file deploy/.env.production \
  -f deploy/docker-compose.prod.yml exec postgres \
  psql -U memora -d memora \
  -c "UPDATE users SET role = 'admin' WHERE email = 'you@example.com';"
```

Grant yourself test credits as that admin (units, not credits — at the
default scale 1,000,000 units = 100 user-facing credits):

```bash
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"user_id":"<your-user-id>","units":1000000,"reason":"first deploy test","idempotency_key":"first-deploy-grant-1"}' \
  https://api.<DOMAIN>/api/v1/admin/credits/grant
```

(Find your user id in the `GET /api/v1/auth/me` response while logged in.
The `idempotency_key` makes a repeated grant safe: resending the same key
returns the original entry instead of double-granting.)

Now the full smoke test, including cookie flags and a live SSE stream:

```bash
TEST_EMAIL=you@example.com TEST_PASSWORD='<your-password>' \
  deploy/smoke.sh https://api.<DOMAIN>/api/v1 https://app.<DOMAIN>
```

## 10. Provider safety rails (do not skip)

- In the **OpenRouter dashboard**, set a **spending limit** and a
  **low-balance alert** for the API key in `deploy/.env.production`. The
  app meters usage into credits, but the provider bill is real money if
  prices are misconfigured — the limit is your hard backstop.
- Do the same sanity pass for Cohere (ingestion embeddings) and Tavily
  (web search) console limits where offered.
- Rotate any key immediately if it ever lands in git history or a log.

## 11. Uptime monitoring

Point a free external monitor (e.g. UptimeRobot's free tier) at
`https://api.<DOMAIN>/api/v1/health` every 5 minutes. A 200 means
PostgreSQL **and** Redis both answer; anything else (503 or no response)
means the API is down even if the VM itself pings. Alert to an email you
actually read — an unmonitored monitor is decoration.

## Backups and restore

Nightly dumps run through `deploy/backup.sh` (custom-format `pg_dump`
from the postgres container into `/var/backups/app`, newest 14 kept,
non-zero exit on failure). Install the timer once:

```bash
sudo cp /opt/memora/deploy/systemd/app-backup.service \
        /opt/memora/deploy/systemd/app-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now app-backup.timer
systemctl list-timers app-backup.timer
sudo systemctl start app-backup.service   # first run by hand; check journalctl -u app-backup
```

If you cloned somewhere other than `/opt/memora`, fix the `ExecStart=`
path in the service file to match.

**Restore drill (do this once before you trust the backups):**

```bash
deploy/restore.sh /var/backups/app/memora-<latest>.dump
```

It restores into a fresh scratch database (`memora_restore_<timestamp>`)
— never the production database — and proves the schema with
`alembic current`. Read the head revision, then drop the scratch
database with the command the script prints.

**Get dumps off the VM.** A dump that only exists on a reclaimed VM is
no backup. Pick an archive destination you control and copy regularly,
for example:

```bash
# scp to your own machine / another server:
scp /var/backups/app/memora-*.dump you@archive-host:~/memora-backups/

# or rclone to object storage you own (configure the remote yourself;
# never put cloud credentials in this repo):
rclone copy /var/backups/app/ remote:memora-backups/
```

Test one off-VM copy by restoring from the copy, not just by listing it.

## Updates and rollback

```bash
deploy/deploy.sh   # git pull --ff-only, build, migrate, up -d, smoke
```

`deploy.sh` runs the migration service before restarting the backend, so
a failed migration stops the deploy instead of booting new code against
an old schema. To roll back code: check out the previous commit
(`git -C /opt/memora checkout <previous-sha>`) and run `deploy.sh` again.
Migrations are forward-only in practice here — if the newer code migrated
the schema incompatibly, restore the pre-update dump (see above) into
the production database during a maintenance window instead of trying to
downgrade blindly.

## Troubleshooting

| Symptom | First look |
| --- | --- |
| Site times out from your browser but works via SSH | Step 3: **both** the VCN security list and the instance `iptables` rules must allow 80/443. |
| Certificate never appears in `caddy` logs | DNS for `api.<DOMAIN>` must resolve to this VM (grey cloud) with 80/443 reachable; check `dig +short api.<DOMAIN>`. |
| Backend exits immediately, naming a config key | The production guards in `core/config.py` — fix the named env value in `deploy/.env.production`, then `docker compose ... up -d backend`. |
| `migrate` fails on an empty database | `docker compose ... logs migrate`; the baseline is tested on empty DBs, so this usually means wrong `DATABASE_URL`/password drift. |
| Uploads fail at exactly the size limit | Expected at `MAX_UPLOAD_BYTES` (25 MiB); Caddy's cap sits just above the backend's own allowance. |
| Chat stream hangs in the browser | Confirm DNS is **grey-cloud** and `flush_interval -1` is in the Caddyfile; a buffering proxy is the usual cause (smoke.sh checks this). |
| VM disappeared entirely | Reclamation (see the warning at the top). Recreate from this runbook, restore the latest off-VM dump, rotate provider keys. |
