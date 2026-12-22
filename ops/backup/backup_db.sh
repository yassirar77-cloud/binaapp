#!/usr/bin/env bash
# Dump the Supabase database into $1 and check that the dump is readable.
# Needs: SUPABASE_DB_URL, and pg_dump/psql/pg_restore of the server's major
# version or newer.
set -euo pipefail
OUT="${1:?usage: backup_db.sh OUTPUT_DIR}"
SUPABASE_DB_URL=$(python3 "$(dirname "$0")/db_url.py")
mkdir -p "$OUT"

q() { psql "$SUPABASE_DB_URL" -X -v ON_ERROR_STOP=1 -At -c "$1"; }

echo "Database size: $(q 'select pg_size_pretty(pg_database_size(current_database()))')"
q "select extname || ' ' || nspname from pg_extension e join pg_namespace n on n.oid = e.extnamespace order by 1" > "$OUT/extensions.txt"

# All BinaApp tables, functions, policies and grants.
pg_dump "$SUPABASE_DB_URL" -Fc --no-owner -n public -f "$OUT/public.dump"
# Login accounts (password hashes included) and the bucket settings. Sessions
# are left out on purpose: people just log in again after a restore.
pg_dump "$SUPABASE_DB_URL" -Fc --no-owner --data-only \
  -t auth.users -t auth.identities -t storage.buckets -f "$OUT/accounts.dump"
# Reference only: our triggers on auth.users and policies on storage.objects
# live in schemas that Supabase owns, so they are re-created by hand.
pg_dump "$SUPABASE_DB_URL" --schema-only --no-owner -n auth -n storage \
  -f "$OUT/supabase_schemas_reference.sql" \
  || echo "::warning::auth/storage schema reference could not be dumped"

# Read both archives end to end, then compare row counts with the live tables.
pg_restore -f /dev/null "$OUT/public.dump"
pg_restore -f /dev/null "$OUT/accounts.dump"
rows() { # archive schema table
  pg_restore --data-only -n "$2" -t "$3" -f - "$1" \
    | awk '/^COPY /{c=1;next} /^\\\.$/{c=0} c{n++} END{print n+0}'
}
check() { # archive schema table
  local live dumped
  live=$(q "select count(*) from $2.$3")
  dumped=$(rows "$1" "$2" "$3")
  echo "$2.$3: $dumped rows in backup, $live live"
  # A few rows may come or go between the dump and this count.
  if [ "$live" -gt 0 ] && [ "$dumped" -lt $(( live * 9 / 10 )) ]; then
    echo "::error::$2.$3 is incomplete in the backup"; exit 1
  fi
}
check "$OUT/accounts.dump" auth users
check "$OUT/public.dump" public profiles
check "$OUT/public.dump" public websites
check "$OUT/public.dump" public subscriptions
