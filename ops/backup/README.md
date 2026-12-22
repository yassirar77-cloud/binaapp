# BinaApp backups

Supabase Free has no backups, so a GitHub Actions job makes them every night
at about 03:23 Malaysia time. It runs in a **private** repository
(`binaapp-backups`) and stores each backup as a release there. This folder is
the source; `binaapp` itself is public, so the job must never run here (it
refuses to in a public repository).

| Backup | Contents | Kept |
|---|---|---|
| `db-<date>` | All tables in `public`, login accounts, bucket settings | 30 days |
| `files-<date>` | Website pages and images added or changed since the last one | Always (a restore needs all of them) |

Not included: login sessions (people log in again), and the secrets stored in
Render, Vercel and Supabase.

## Setup

1. In the private `binaapp-backups` repository, put the four scripts at the
   top level and `backup-workflow.yml` at `.github/workflows/backup.yml`.
2. Settings → Secrets and variables → Actions → New repository secret:
   - `SUPABASE_DB_URL`: Supabase → Connect → **Session pooler** (port 5432),
     with the database password filled in. The direct connection does not work
     from GitHub, and special characters in the password must be URL-encoded.
   - `SUPABASE_SERVICE_ROLE_KEY`: Supabase → Project Settings → API Keys.
3. Actions → Daily backup → Run workflow, and check that it turns green.

GitHub emails the owner when a nightly run fails. The log shows the database
size: each run downloads about that much, and Supabase Free allows 5 GB of
egress a month, so above roughly 100 MB run it less often or move to Pro.

## Restore

Always into a **new, empty** Supabase project. Needs Postgres 17 tools.

1. Download the newest `db-*.tar.gz` and unpack it. Then:
   `TARGET_DB_URL='<new project session pooler URL>' ./restore_db.sh db`
2. From `db/supabase_schemas_reference.sql`, re-create BinaApp's own triggers
   on `auth.users` and policies on `storage.objects` in the SQL editor.
3. Unpack every `files-*.tar.gz` in date order into one folder. With the
   newest `manifest.json`:
   `TARGET_SUPABASE_URL=... TARGET_SERVICE_ROLE_KEY=... python3 restore_files.py files manifest.json`
4. Point Render and Vercel at the new project (URL and keys). Saved image
   links that contain the old project's address need replacing too.
