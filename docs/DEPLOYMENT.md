# Deploying SENTINEL on any machine

`docker-compose.prod.yml` runs the same way on a Linux VM, a cloud PC, an on-site server or Docker Desktop. It assumes
nothing about your site: no DVR address, no cloud database, no host name. The single-PC pilot build
(`docker-compose.yml`, PC A) is a different, dev-style setup (bind-mounted source, every port published); do not use it on a server.

## What runs

| Container | Role | Reachable from outside |
|---|---|---|
| caddy | HTTPS front door, routes `/api` + `/ws` to the backend and everything else to the dashboard | yes: ports 80 / 443 |
| frontend | Next.js dashboard. The image contains **no host name**: it talks to whatever address served the page | no |
| backend | FastAPI + live camera AI | no |
| postgres | PostgreSQL + pgvector, bundled (optional, see below) | no |
| redis | login-session revocation | no |

## Requirements

- Docker Engine with Compose v2.20+ (Linux, or Docker Desktop on Windows / macOS).
- Ports 80 and 443 free (or set `HTTP_PORT` / `HTTPS_PORT`).
- CPU: live recognition runs on CPU. Measured on one i7-1255U (12 threads): two cameras use about 700-840 % CPU and
  reach 0.3-0.6 AI frames/s per camera. Nothing is measured on other hardware, so treat this as a floor.

  | Cameras live | Minimum vCPU | Comfortable | RAM |
  |---|---|---|---|
  | 1-2 | 8 | 16 | 16 GB |
  | 3-4 | 16 | 24 | 24 GB |

  Fewer CPUs only slow name confirmation (4 agreeing frames in 10 s); nothing breaks. A dashboard with no cameras needs
  far less.
- 20 GB free disk (images, logs, evidence).

## Install (about 10 minutes plus the image build)

```sh
git clone <repo> sentinel && cd sentinel
git checkout <release-tag>

# 1. Model weights (not in git). Build the bundle once where ./models already exists:
#      python3 scripts/models_bundle.py pack models-bundle.tar.gz
#    then on this machine (a file path or an http(s) URL you control; every file is verified by SHA-256):
python3 scripts/models_bundle.py unpack models-bundle.tar.gz

# 2. Settings: copy the template and fill in the blanks (three secrets and the database password).
cp .env.production.example .env
#    generate each secret separately:  python3 -c "import secrets; print(secrets.token_urlsafe(48))"

# 3. Check everything before starting.
python3 scripts/preflight.py

# 4. Start.
docker compose -f docker-compose.prod.yml --env-file .env up -d --build

# 5. Verify.
python3 scripts/smoke_check.py --base https://<PUBLIC_HOST> --insecure     # drop --insecure with a real certificate
```

The first backend start takes up to 3 minutes while models load. Open `https://<PUBLIC_HOST>` and log in as `admin` with
`ADMIN_PASSWORD`; then create named accounts (admin / operator / viewer) and stop using the root login.

### Address (`PUBLIC_HOST`)
- `localhost` (default), an IP address or an internal name: Caddy issues a certificate from its own CA; browsers warn once.
- A public DNS name pointing at the machine, with ports 80/443 reachable from the internet: Let's Encrypt certificate, no warning.
- The address is not built into any image. To change it, edit `.env` and `docker compose ... up -d`.

### Database
- Default: the bundled PostgreSQL + pgvector (`COMPOSE_PROFILES=localdb`, `POSTGRES_PASSWORD` in `.env`). Data is in the
  `pgdata` volume.
- Hosted / existing PostgreSQL (pgvector available): set `DATABASE_URL`, delete the `COMPOSE_PROFILES` line. The preflight
  checks it is reachable. Tables are created on first start.

### Cameras
Add cameras in the dashboard with any RTSP URL. **Network rule:** the machine running the backend must be able to
reach the camera addresses. Cameras on a private LAN and a server in the cloud need a route between them (VPN, site-to-site
link) or the server must sit on that LAN. This is a property of your network, not of the software; the dashboard works
and can be tested with no cameras at all.
Optional bootstrap from a DVR/NVR: set `DVR_IP`, `DVR_USERNAME`, `DVR_PASSWORD`, `DVR_CHANNELS`, `DVR_CAMERA_NAMES` in `.env`.
Per-camera tuning (tiling, thresholds) is keyed by camera id in the `camera_profiles.json` inside the `appdata` volume; an
example from a real site is in `deploy/config/examples/`.

### Detectors
Seeded on first start: face recognition only runs live. PPE, fire/smoke, vehicles, phones and pests are off for live and
on for archive analysis. Turn any of them on in the dashboard (each adds CPU per frame). `fire_smoke_yolox.onnx` and
`pest_yolox.onnx` are not part of this repository, so those two cannot run until you add the weights.

## Operating it

- **Backups:** `crontab -e`, add `0 2 * * * /path/to/sentinel/scripts/backup_db.sh >> /var/log/sentinel-backup.log 2>&1`.
  It dumps the database (the bundled one from inside its container, or an external one with a PostgreSQL 17 client), verifies
  the dump is readable and lists the core tables, and keeps 14. Copy the dumps off the machine. Also back up
  `FACE_CROP_KEY`: without it stored enrolment crops cannot be read. Restore into a scratch database first, never straight
  into production.
- **Restarts:** containers use `restart: unless-stopped`; enable Docker at boot (`systemctl enable docker`).
- **Update:** `git fetch && git checkout <tag> && docker compose -f docker-compose.prod.yml --env-file .env up -d --build`.
- **Roll back:** check out the previous tag and run the same command. Never `docker compose down -v` on a live stack: it deletes the volumes
  (database, runtime config, evidence, certificates).
- **Reset runtime config** to the seeded defaults: delete the file inside the `appdata` volume and restart the backend.

## Moving from the single-PC pilot

If you point a new stack at the **same external database** as a running pilot, both will read the same cameras and write
duplicate detections and alerts. Stop the old backend first. Moving to the bundled database means starting fresh (or
restoring a dump into it).

## Known limits

- One backend instance, no high availability: a crash or reboot means a few minutes without recognition. A camera that
  stops sending frames raises a "feed lost" alert after 90 s.
- CPU-only recognition; GPU builds are not part of this stack.
- Not load-tested on cloud hardware; the printed-photo / phone-screen attack test has not been run on real cameras.
- Backups cover the database only. Face crops, evidence clips and runtime config live in Docker volumes: back those up if you need them.
