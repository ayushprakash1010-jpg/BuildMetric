# BuildMetric Hosted Demo Deployment (₹0 Setup)

Runs BuildMetric inside a hardened Docker container backed by **Neon** (free-tier PostgreSQL), **Cloudflare R2** (free-tier S3 bucket), and a pinned **`cloudflared`** tunnel from your own PC (or on a container host without a shell such as Render or Koyeb).

> **Licensing and client data gate (`LICENSING.md`):**
> While PyMuPDF is used under the GNU AGPL v3, **keep sign-in restricted to your own owner account** unless you choose an AGPL source release (`BUILDMETRIC_SOURCE_URL`), buy a commercial PyMuPDF licence, or replace PyMuPDF. Only upload **synthetic or public** drawings unless a client agrees in writing.

---

## 1. Create Neon PostgreSQL (two roles recommended, or one role fallback)

1. Create a free Neon project (Postgres 14+, 1 GB storage, 100 compute-hours/month, auto-suspends after 5 minutes idle).
2. Copy the **direct connection string** (`ep-....neon.tech`, **not** `-pooler`). BuildMetric's `storage check` warns if a `-pooler` hostname is passed because advisory locks and session timeouts need a direct Postgres connection.
3. Recommended two-role setup (run once in Neon's SQL Editor as `neondb_owner`):

   ```sql
   CREATE ROLE buildmetric_app WITH LOGIN PASSWORD 'CHOOSE_A_STRONG_APP_PASSWORD';
   ```

   Keep the owner URL in `BUILDMETRIC_DATABASE_ADMIN_URL` only for running `buildmetric storage init` from your PC, and put the `buildmetric_app` URL in `BUILDMETRIC_DATABASE_URL` for the container. Then `buildmetric_app` can never alter or drop the audit-log / baseline triggers.

   If a managed PostgreSQL refuses creating a second role, omit `BUILDMETRIC_DATABASE_ADMIN_URL` and `--app-role`, and use your single role in `BUILDMETRIC_DATABASE_URL` (the triggers still refuse edits; `storage check` prints a one-role note).

---

## 2. Create Cloudflare R2 bucket

1. Enable R2 in Cloudflare (free tier: 10 GB storage, 1M writes/month, 10M reads/month; supports conditional writes).
2. Create a **private** bucket (e.g. `buildmetric-demo`) — keep R2 public `r2.dev` access **off**.
3. Create an R2 API Token with **Object Read & Write** scoped to that bucket, and note your S3 endpoint (`https://<ACCOUNT_ID>.r2.cloudflarestorage.com`), Access Key ID, and Secret Access Key.

---

## 3. Configure and initialize from your PC

Copy placeholders and fill in your credentials (never commit `deploy/demo/.env`):

```bash
cp deploy/demo/.env.example deploy/demo/.env
```

Set `BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD` to a passphrase of your own (10 characters or more). It
is blank in the example on purpose: the container refuses to start without it, and refuses any
password containing `REPLACE` (the placeholders of this public example file), so a copied example
can never become a known owner password on a public URL.

Load those variables in your shell (PowerShell example):

```powershell
Get-Content deploy/demo/.env | Where-Object { $_ -and -not $_.StartsWith("#") } | ForEach-Object {
    $k, $v = $_ -split "=", 2
    [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), "Process")
}
```

Initialize the schema and verify everything from your PC:

```bash
uv sync --extra hosted
# With two database roles:
uv run --extra hosted buildmetric storage init --app-role buildmetric_app
# Or with one role:
# uv run --extra hosted buildmetric storage init

uv run --extra hosted buildmetric storage check
```

Optionally seed **synthetic** demo projects from a local data folder (checks size and SHA-256 of every object back, never uploads sessions or `settings.json`):

```bash
uv run --extra hosted buildmetric storage migrate --data out/demo-data
uv run --extra hosted buildmetric storage migrate --data out/demo-data --yes
```

---

## 4. Start the demo container with a Cloudflare Quick Tunnel

`deploy/demo/compose.yaml` defaults to `COMPOSE_PROFILES=quick`:
- `app` runs as non-root UID `10001`, read-only rootfs (writable `/tmp` tmpfs `256m` for uploads/temp files), all capabilities dropped, no host ports published, upload cap `90 MB`, AI disabled (`BUILDMETRIC_AI=off`), and `/healthz` healthcheck (never hitting Neon so Neon sleeps after 5 idle minutes).
- `tunnel-quick` starts a pinned `cloudflared` container forwarding HTTPS traffic to `http://app:8765`.

Start and watch the Quick Tunnel URL:

```bash
docker compose -f deploy/demo/compose.yaml up -d --build
docker compose -f deploy/demo/compose.yaml logs -f tunnel-quick
```

Sign in at the printed `https://<random>.trycloudflare.com` URL using `BUILDMETRIC_BOOTSTRAP_OWNER` and `BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD`. A brand-new Quick Tunnel URL can take ~20–45 seconds to propagate at Cloudflare's edge after startup (brief `530` or DNS delay right away is normal), and Cloudflare rejects bodies above ~100 MB at the edge (which is why `BUILDMETRIC_MAX_UPLOAD_MB=90` gives a clean `413` from the app below that cutoff).

> **Important after first sign-in:** Remove `BUILDMETRIC_BOOTSTRAP_OWNER` and `BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD` (and any `BUILDMETRIC_DATABASE_ADMIN_URL`) from `deploy/demo/.env` and recreate the `app` container so no bootstrap credentials remain in container env.

Inspect JSON request logs (never logs cookies, passwords, bodies, or query strings):

```bash
docker compose -f deploy/demo/compose.yaml logs -f app
```

Shut down when finished:

```bash
docker compose -f deploy/demo/compose.yaml down
```

---

## 5. Named tunnel + Cloudflare Access (once you have a domain)

1. In Cloudflare Zero Trust -> **Networks -> Tunnels**, create a tunnel and point a public hostname (e.g. `bm.yourdomain.com`) to service `http://app:8765`.
2. In `deploy/demo/.env`:
   - Set `COMPOSE_PROFILES=named`
   - Set `CLOUDFLARE_TUNNEL_TOKEN=...`
   - Set `BUILDMETRIC_ALLOWED_HOSTS=bm.yourdomain.com`
3. Restart: `docker compose -f deploy/demo/compose.yaml up -d`
4. Add a Cloudflare Access policy (free under 50 users) in front of `bm.yourdomain.com` so only approved email addresses reach the app edge (remember `LICENSING.md` Case B before allowing anyone else to sign in).

---

## 6. No-shell cloud hosts (Render, Koyeb, etc.)

The root `Dockerfile` runs on any Docker host without interactive SSH:
- Configure all `BUILDMETRIC_*` variables (`BUILDMETRIC_STORE=hosted`, `BUILDMETRIC_AUTH=required`, `BUILDMETRIC_ALLOWED_HOSTS=your-app.onrender.com`, Neon + R2 credentials, `BUILDMETRIC_MAX_UPLOAD_MB=90`, `BUILDMETRIC_AI=off`, `BUILDMETRIC_DEMO_BANNER=...`).
- Set `PORT` (platforms inject `PORT` automatically; `buildmetric serve` uses `$PORT` when `--port` is omitted) and set `BUILDMETRIC_TRUSTED_PROXIES` to the platform proxy range if known (or keep cookies/HTTPS headers verified).
- Point the platform's HTTP liveness/health check to **`/healthz`** (never `/readyz` on free Neon!).
- Set `BUILDMETRIC_BOOTSTRAP_OWNER` and `BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD` for the very first boot, verify sign-in, then delete both env vars in the dashboard.
- Optional OCR: build with `--build-arg INSTALL_OCR=1` if you explicitly need local Tesseract OCR in the container.
