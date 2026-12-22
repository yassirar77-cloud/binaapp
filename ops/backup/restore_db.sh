#!/usr/bin/env bash
# Restore a backup into a NEW, EMPTY Supabase project.
# usage: TARGET_DB_URL=postgresql://... restore_db.sh BACKUP_DIR
set -euo pipefail
DIR="${1:?usage: restore_db.sh BACKUP_DIR}"
: "${TARGET_DB_URL:?TARGET_DB_URL is not set (the NEW project, never the live one)}"

q() { psql "$TARGET_DB_URL" -X -v ON_ERROR_STOP=1 -At -c "$1"; }

if [ "$(q "select (to_regclass('public.websites') is not null) or exists (select 1 from auth.users)")" = "t" ]; then
  echo "The target already has BinaApp tables or users. Restore only into a new, empty project." >&2
  exit 1
fi

while read -r ext schema; do
  if [ "$ext" = plpgsql ]; then continue; fi
  q "create schema if not exists \"$schema\"" >/dev/null 2>&1 || true
  q "create extension if not exists \"$ext\" with schema \"$schema\"" >/dev/null 2>&1 \
    || echo "note: extension $ext was not created; enable it in the dashboard if the restore needs it"
done < "$DIR/extensions.txt"

# Accounts first: public tables have foreign keys to auth.users.
pg_restore --no-owner --exit-on-error --single-transaction -d "$TARGET_DB_URL" "$DIR/accounts.dump"
# The public schema already exists in every project, so skip creating it.
# Grants go in a second, tolerant pass: some belong to Supabase's own roles
# and are refused, which must not undo the data restore.
LIST=$(mktemp); trap 'rm -f "$LIST" "$LIST.acl"' EXIT
pg_restore --list "$DIR/public.dump" > "$LIST.all"
grep -vE ' SCHEMA - public | COMMENT - SCHEMA public | ACL ' "$LIST.all" > "$LIST"
grep -E ' ACL ' "$LIST.all" > "$LIST.acl" || true
rm -f "$LIST.all"
pg_restore --no-owner --exit-on-error --single-transaction -L "$LIST" -d "$TARGET_DB_URL" "$DIR/public.dump"
pg_restore --no-owner -L "$LIST.acl" -d "$TARGET_DB_URL" "$DIR/public.dump" \
  || echo "note: some grants were refused (normal for ones owned by Supabase's own roles)"

echo "Restored: $(q 'select count(*) from auth.users') users, $(q 'select count(*) from public.websites') websites"
echo "Next: re-create the triggers and storage policies (see README), then upload the files."
