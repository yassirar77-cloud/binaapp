# Supabase advisor: RLS disabled on `public.spatial_ref_sys`

Status: **prepared only. Nothing in this document has been run on production.**
Checked on 24 Dec 2026 with read-only queries against the BinaApp project.

## Short answer

- The table is not ours. It is PostGIS's built-in list of coordinate systems
  (about 8,500 rows, no customer data). PostGIS created it when migration
  `026_delivery_zones_postgis.sql` ran `create extension postgis`.
- **We cannot enable RLS on it ourselves.** The table is owned by
  `supabase_admin`. The role our SQL editor and migrations use (`postgres`) is
  not a superuser and not a member of `supabase_admin`, so
  `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` fails with
  `must be owner of table spatial_ref_sys`.
- Supabase's own PostGIS guide says the same: enabling RLS "isn't possible for
  your `postgres` role, and it isn't the fix". Their fix is to move PostGIS out
  of the `public` schema, which Supabase Support can do without a rebuild.
- Enabling RLS **with** a read policy would not break delivery zones.
  Enabling RLS **without** a read policy could break them. See "What delivery
  zones need" below.
- Recommendation: do not touch it before the marketing launch. Open a Supabase
  Support ticket (text below) and do the change after it has been tried on a
  branch database.

## What we found (read-only)

| Item | Value |
| --- | --- |
| Table | `public.spatial_ref_sys`, about 8,500 rows, RLS off |
| Owner | `supabase_admin` |
| Belongs to | extension `postgis` 3.3.7, installed in schema `public`, extension owner `supabase_admin`, not relocatable |
| Our SQL role | `postgres`: not superuser, not a member of `supabase_admin` |
| Who can read | `PUBLIC` (everyone) has `SELECT` |
| Who can write | `anon` and `authenticated` have `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`, `MAINTAIN`. All grants were made by `supabase_admin`. |

The last row is the real risk, and it is small but not zero: because the
table is in `public`, it is reachable through the Data API, so a caller with
only the public (anon) key could change or delete rows in it. It holds no
customer data, but deleting the row for SRID 4326 would break delivery zones
(see below). `postgres` cannot revoke these grants either, because it did not
make them.

The security advisor reports one ERROR for this table
(`rls_disabled_in_public`) and one related WARN (`extension_in_public` for
`postgis`).

## What delivery zones need

The only spatial column in the database is `delivery_zones.polygon`,
type `geography(Polygon, 4326)`. Four functions use PostGIS:

| Function | Runs as | PostGIS calls |
| --- | --- | --- |
| `find_zone_for_point` | caller | `ST_Covers`, `ST_SetSRID`, `ST_MakePoint`, `ST_Area` |
| `list_delivery_zones` | caller | `ST_AsGeoJSON`, `ST_Area` |
| `insert_delivery_zone` | owner (`postgres`, security definer) | `ST_GeomFromGeoJSON(...)::geography` |
| `update_delivery_zone` | owner (`postgres`, security definer) | `ST_GeomFromGeoJSON(...)::geography` |

The backend calls all four with the service-role key
(`backend/app/api/v1/endpoints/delivery_zones.py`, `delivery.py`).

PostGIS looks up SRID 4326 in `spatial_ref_sys` with an ordinary query, run as
the **current role**, when it works with `geography` values (this is how
PostGIS is built; it was not run here, see the last section). So every role
that touches zones must be able to **read** the table. Nobody needs to write
to it.

- RLS on, with a policy `FOR SELECT USING (true)`: every role still reads all
  rows. `service_role` and `postgres` bypass RLS anyway. Delivery zones keep
  working.
- RLS on, with **no** policy: `anon` and `authenticated` see zero rows. Any
  zone lookup made as one of those roles can fail with "Cannot find SRID
  (4326) in spatial_ref_sys". **Never enable RLS on this table without the
  read policy in the same transaction.**

## Options

### Option A (recommended): ask Supabase Support

Two possible requests. The first is what Supabase recommends; the second is the
smaller change the owner asked about.

1. Move PostGIS from `public` to the `extensions` schema. This clears both
   advisor findings. Supabase's guide lists the SQL their support team runs for
   this (it needs superuser). Risk: our four zone functions call `ST_...`
   without a schema prefix and have no fixed `search_path`. They keep working
   only if the calling role's `search_path` includes `extensions` (the Supabase
   default does). This must be tested on a branch database first.
2. Or run the prepared statement below as `supabase_admin`. This clears the
   RLS finding and removes the write grants. The `extension_in_public` warning
   stays.

Suggested ticket text:

> Project ref `wjaztxkbaeqjabybxhct`. The security advisor reports
> `rls_disabled_in_public` for `public.spatial_ref_sys`. PostGIS 3.3.7 is
> installed in `public` and the table is owned by `supabase_admin`, so our
> `postgres` role cannot alter it. `anon` and `authenticated` also hold write
> grants on it. We use PostGIS for one `geography(Polygon, 4326)` column and
> four functions. Please either (a) relocate the `postgis` extension to the
> `extensions` schema as described in your PostGIS guide, or (b) run the SQL
> below as the table owner. Please tell us which you did, and whether a
> PostGIS upgrade would undo it.

### Option B: try it ourselves in the SQL editor

Expected to fail with `must be owner of table spatial_ref_sys` and change
nothing. Harmless to try, but it will not fix the finding.

### Option C: drop and recreate PostGIS in another schema ourselves

`DROP EXTENSION postgis CASCADE` removes `delivery_zones.polygon` and the four
functions. Every merchant's delivery zones would have to be restored from a
backup. **Do not do this before launch.**

### Option D: accept the finding for now

Reasonable for the launch. The table holds no customer data. The remaining
risk is someone with the public key deleting coordinate-system rows, which
would stop zone lookups until the rows are restored.

## Prepared SQL (not run; must be run by the table owner)

```sql
-- Run as supabase_admin (Supabase Support). The SQL editor role "postgres"
-- is not the owner and gets: ERROR: must be owner of table spatial_ref_sys
BEGIN;

-- 1. Everyone may still READ. The policy is created before RLS is switched
--    on, so there is no moment where the table is unreadable.
CREATE POLICY "spatial_ref_sys is readable by everyone"
    ON public.spatial_ref_sys
    FOR SELECT
    TO public
    USING (true);

ALTER TABLE public.spatial_ref_sys ENABLE ROW LEVEL SECURITY;

-- 2. Data API roles keep SELECT only.
REVOKE ALL ON public.spatial_ref_sys FROM anon, authenticated;
GRANT SELECT ON public.spatial_ref_sys TO anon, authenticated;

COMMIT;
```

Rollback (same owner):

```sql
BEGIN;
ALTER TABLE public.spatial_ref_sys DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "spatial_ref_sys is readable by everyone" ON public.spatial_ref_sys;
COMMIT;
-- The old write grants are deliberately not given back.
```

## Checks

Before (read-only), to confirm nothing changed since this was written:

```sql
SELECT c.relname, pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity AS rls_on
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = 'spatial_ref_sys';

SELECT grantee, string_agg(privilege_type, ', ' ORDER BY privilege_type) AS privileges
FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND table_name = 'spatial_ref_sys'
GROUP BY grantee ORDER BY grantee;
```

After (read-only):

```sql
-- expect rls_on = true and one policy
SELECT relrowsecurity AS rls_on FROM pg_class WHERE oid = 'public.spatial_ref_sys'::regclass;
SELECT policyname, cmd, roles, qual FROM pg_policies WHERE tablename = 'spatial_ref_sys';

-- expect 1 for each role: SRID 4326 is still readable
BEGIN;
SET LOCAL ROLE anon;
SELECT count(*) FROM public.spatial_ref_sys WHERE srid = 4326;
ROLLBACK;
BEGIN;
SET LOCAL ROLE authenticated;
SELECT count(*) FROM public.spatial_ref_sys WHERE srid = 4326;
ROLLBACK;

-- expect false, false
SELECT has_table_privilege('anon', 'public.spatial_ref_sys', 'DELETE') AS anon_can_delete,
       has_table_privilege('authenticated', 'public.spatial_ref_sys', 'UPDATE') AS authenticated_can_update;
```

Delivery-zone smoke test, in this order:

1. Read-only: pick a website that has an active zone and a point inside it,
   then run `SELECT * FROM public.find_zone_for_point('<website id>', <lat>, <lng>);`
   and `SELECT * FROM public.list_delivery_zones('<website id>');`.
   Both must return the zone, as before.
2. In the app, on a test shop: open Dashboard > Penghantaran, draw a new zone,
   save it, edit its fee, save again. This exercises `insert_delivery_zone` and
   `update_delivery_zone`.
3. On that shop's public site, start a delivery order with an address inside
   the zone and check the zone fee appears at checkout.
4. Re-run the security advisor. `rls_disabled_in_public` for
   `public.spatial_ref_sys` should be gone.

## What was and was not tested

- Tested on a throwaway local PostgreSQL 16 with a stand-in table laid out like
  production (owned by a `supabase_admin` role, a non-owner `postgres`-like
  role, `anon`, `authenticated`, `service_role`):
  - the non-owner role gets `must be owner of table` and its `REVOKE` removes
    nothing;
  - RLS on with no policy: `anon` sees 0 rows;
  - the prepared statement: `anon`, `authenticated` and `service_role` can
    still read SRID 4326, `anon` can no longer delete, `authenticated` can no
    longer update;
  - the rollback switches RLS off again.
- **Not tested:** anything on the real database (no DDL was run), and the
  PostGIS functions themselves after the change. PostGIS is not installed in
  the test environment, so the statement "zones keep working with the read
  policy" rests on how PostGIS reads this table, not on a run. The smoke test
  above is what proves it.
- Also open: whether a future PostGIS upgrade recreates the grants or drops the
  policy. Ask Support (it is in the ticket text).
