# Pilot runbook (started 2026-12-10)

> This runbook is for the single-PC pilot on PC A. Moving to a VM or cloud PC: see [DEPLOYMENT.md](DEPLOYMENT.md).

## Scope
- **In scope:** live face recognition + alerts on **Reception (Front Desk)** and **Laboratory** only.
- **Out of scope for the pilot:** PPE / safety rules (no ROI zones or rules configured), plant cameras (faces too small for
  recognition), the other 11 cameras (the PC is CPU-bound with 2 feeds on: no GPU, ~440 % CPU).
- Most detections will be **Unknown**: only enrolled people can be named. Enrol every pilot person with 8+ samples under the
  live face model (`omz_reid_0095_v1`), ideally from the camera's own angle. `deva` and `Vanesh` still need re-enrolling.

## Accounts
| Account | Role | Use |
|---|---|---|
| `admin` (root, password in `.env` `ADMIN_PASSWORD`) | admin | system changes only |
| `sentinel_admin` | admin | day-to-day admin |
| `pilot_operator` | operator | acknowledge alerts, enrol |
| `pilot_viewer` | viewer | read-only |

Passwords are never kept in this repo. Rotate by editing `ADMIN_PASSWORD` in `D:\facial\.env` and
`docker compose up -d backend`; DB users via the admin API.

## Behaviour switches (backend env, `docker-compose.yml`)
- `LIVE_SOFT_CONFIRM=0` turns off multi-frame name confirmation (default on: 4 agreeing frames in 10 s).
- `LIVENESS_ALERT_MIN_KINDS=1` restores single-heuristic spoof alerts (default 2; moire / grey crop / edge score are strong alone).
- Presentation-attack alerts: max one critical per camera per minute.

## Before go-live (do once, 5 minutes)
1. Hold a **printed photo** and a **phone screen** with a face up to the Reception camera: a critical
   "Suspected Presentation Attack" alert should appear. (Only synthetic images were tested.)
2. Walk in as an enrolled person: after a few seconds the name should stay (no flicker to Unknown).
3. Log in as `pilot_viewer`: reading works, acknowledging an alert is refused.

## Backups
- Daily 02:00 task `facial-db-backup` (runs as `mkiru`, who must be signed in; missed runs start when available) runs
  `scripts/backup_db.ps1`: dumps the Supabase database with a PostgreSQL 17 client into `D:\facial\backups\db`, checks the
  dump lists the core tables, keeps the newest 14. Log: `D:\facial\backups\db\backup.log`.
- Run by hand: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\facial\scripts\backup_db.ps1`.
- Restore: never straight into production. Restore into a scratch database first
  (`pg_restore --no-owner -d <scratch-url> facial-<stamp>.dump` with a postgres:17 client), check, then decide.
- Supabase's own backup/PITR plan has **not** been verified: confirm it in the Supabase dashboard.

## Rollback
The pilot build is the git tag `pilot-2026-12-10`. To go back one build: check out the previous tag/commit on PC A and
`docker compose up -d --build backend frontend`. Never `docker compose down -v` (deletes the database volume).

## Watch during the pilot
- Backend CPU (`docker stats`), free space on D: (was 18 GB), `backup.log` showing OK each morning.
- Unknown-face count growing fast (unknown-subject clustering is noisy), open critical alerts that are not real.
