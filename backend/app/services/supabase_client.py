"""
Supabase Client Service
Handles all Supabase interactions using REST API
"""
import re
from contextlib import asynccontextmanager
from typing import List, Any, AsyncIterator, Dict, Optional

import httpx

from app.core.config import settings

#: PostgREST's answer when the request names a column the schema does not
#: have: {"code":"PGRST204","message":"Could not find the 'integrations'
#: column of 'websites' in the schema cache"}.
_UNKNOWN_COLUMN_RE = re.compile(r"Could not find the '([^']+)' column", re.IGNORECASE)

#: Columns whose absence is a broken deployment, not drift. Writing a website
#: row without its HTML would report success and store nothing.
CRITICAL_WEBSITE_COLUMNS = frozenset(
    {"id", "user_id", "subdomain", "html_content", "status"}
)


def unknown_column(status_code: int, body: str) -> Optional[str]:
    """The column PostgREST says does not exist, or None."""
    if status_code not in (400, 404):
        return None
    if "PGRST204" not in (body or ""):
        return None
    match = _UNKNOWN_COLUMN_RE.search(body or "")
    return match.group(1) if match else None


class SupabaseService:
    """Supabase service using REST API (no SDK conflicts)"""

    def __init__(self):
        self.url = settings.SUPABASE_URL
        self.anon_key = settings.SUPABASE_ANON_KEY
        self.service_key = settings.SUPABASE_SERVICE_ROLE_KEY

        # One pooled AsyncClient shared by all methods — reuses TCP/TLS
        # connections instead of paying a fresh handshake per REST call.
        # Created lazily on first use; closed via aclose() on app shutdown.
        self._pooled_client: Optional[httpx.AsyncClient] = None

        # SECURITY: Use service role key for admin operations (bypasses RLS)
        # This should ONLY be used for:
        # - Customer-facing operations (widgets, order creation)
        # - Admin operations
        # - Migrations
        self.service_headers = {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json"
        }

        # For backwards compatibility, default headers use service key
        # TODO: Gradually migrate to use get_user_headers() for business operations
        self.headers = self.service_headers

    def _get_pooled_client(self) -> httpx.AsyncClient:
        """Return the shared pooled client, (re)creating it if needed."""
        if self._pooled_client is None or self._pooled_client.is_closed:
            self._pooled_client = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
        return self._pooled_client

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[httpx.AsyncClient]:
        """Context manager yielding the shared pooled client.

        Keeps the same `async with ... as client:` call shape the methods
        below always used, but no longer opens/closes a client per call —
        the underlying connection pool stays alive across requests.
        """
        yield self._get_pooled_client()

    async def aclose(self) -> None:
        """Close the pooled client (call on application shutdown)."""
        if self._pooled_client is not None and not self._pooled_client.is_closed:
            await self._pooled_client.aclose()

    def get_user_headers(self, user_token: str) -> Dict[str, str]:
        """
        Get headers for authenticated user operations (respects RLS).

        Use this for business owner operations where RLS should be enforced.

        Args:
            user_token: JWT token from authenticated user

        Returns:
            Headers with anon key and user's JWT token
        """
        return {
            "apikey": self.anon_key,  # Use anon key, not service key
            "Authorization": f"Bearer {user_token}",  # User's JWT
            "Content-Type": "application/json"
        }
    
    async def upload_file(self, bucket: str, path: str, file_data: bytes, content_type: str = "application/octet-stream") -> Optional[str]:
        """
        Upload file to Supabase Storage with proper Content-Type for HTML rendering.

        SECURITY NOTE: Uses service role key because storage operations need admin access.
        """
        try:
            url = f"{self.url}/storage/v1/object/{bucket}/{path}"

            # Critical headers for Supabase Storage to serve HTML correctly
            # Content-Type MUST be set to text/html for browsers to render (not download)
            # SECURITY: Explicitly use service_key for storage operations
            upload_headers = {
                "apikey": self.service_key,
                "Authorization": f"Bearer {self.service_key}",
                "Content-Type": content_type,
                "x-upsert": "true",
                "Cache-Control": "public, max-age=3600",
                # Additional headers to ensure proper MIME type storage
                "content-type": content_type,  # lowercase variant for compatibility
            }

            async with self._client() as client:
                response = await client.post(
                    url,
                    headers=upload_headers,
                    content=file_data,
                    timeout=30.0
                )

            if response.status_code in [200, 201]:
                # Return public URL with .html extension for proper serving
                public_url = f"{self.url}/storage/v1/object/public/{bucket}/{path}"
                print(f"✅ File uploaded with Content-Type: {content_type}")
                return public_url
            else:
                print(f"❌ Upload failed: {response.status_code} - {response.text}")
                return None

        except Exception as e:
            print(f"❌ Upload error: {str(e)}")
            return None
    
    async def get_file_url(self, bucket: str, path: str) -> str:
        """Get public URL for a file"""
        return f"{self.url}/storage/v1/object/public/{bucket}/{path}"
    
    async def delete_file(self, bucket: str, path: str) -> bool:
        """Delete file from storage"""
        try:
            url = f"{self.url}/storage/v1/object/{bucket}/{path}"
            
            async with self._client() as client:
                response = await client.delete(url, headers=self.headers)
            
            return response.status_code in [200, 204]
        except Exception as e:
            print(f"❌ Delete error: {str(e)}")
            return False
    
    async def create_user(self, email: str, password: str, full_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Create a new user using Supabase Admin API.

        CRITICAL: Uses /auth/v1/admin/users endpoint with SERVICE_ROLE_KEY
        This bypasses RLS and is required for user creation.
        """
        try:
            # CRITICAL: Use admin endpoint, NOT /auth/v1/signup
            # /auth/v1/signup fails with "Database error saving new user" due to RLS
            url = f"{self.url}/auth/v1/admin/users"

            payload = {
                "email": email,
                "password": password,
                "email_confirm": True,  # Auto-confirm email for now
                "user_metadata": {}
            }

            # Add user metadata if full_name is provided
            if full_name:
                payload["user_metadata"]["full_name"] = full_name

            # MUST use service_headers with SERVICE_ROLE_KEY for admin operations
            async with self._client() as client:
                response = await client.post(
                    url,
                    headers=self.service_headers,
                    json=payload
                )

            if response.status_code in [200, 201]:
                data = response.json()
                user_id = data.get("id")
                print(f"✅ Created auth user: {user_id}")
                # Wrap response to provide consistent interface
                return {"user": data, "raw": data}
            else:
                error_text = response.text
                print(f"❌ Create user failed: {response.status_code} - {error_text}")
                lowered = error_text.lower()
                if "email_exists" in lowered or "already been registered" in lowered or "already registered" in lowered:
                    # No "user" key, so callers that only check for a user
                    # still treat this as a failure.
                    return {"error": "email_exists"}
                return None
        except Exception as e:
            print(f"❌ Create user error: {str(e)}")
            return None

    async def delete_user(self, user_id: str) -> bool:
        """
        Delete an auth user via the Supabase Admin API.

        Used to roll back a just-created account when a required post-creation
        step (e.g. sending the email-verification code) fails, so the email is
        freed and the user can register again cleanly instead of being stuck
        with a taken-but-unverifiable account. Deleting the auth user cascades
        to profiles / subscriptions / verification codes via their FK
        ON DELETE CASCADE constraints.
        """
        try:
            url = f"{self.url}/auth/v1/admin/users/{user_id}"
            async with self._client() as client:
                response = await client.delete(url, headers=self.service_headers)
            if response.status_code in [200, 204]:
                print(f"✅ Rolled back auth user: {user_id}")
                return True
            print(f"❌ Delete user failed: {response.status_code} - {response.text}")
            return False
        except Exception as e:
            print(f"❌ Delete user error: {str(e)}")
            return False

    async def update_user_email(self, user_id: str, new_email: str) -> Dict[str, Any]:
        """
        Change an auth user's email via the Supabase Admin API.

        Used when someone mistyped their address at signup and the
        verification code can never reach them. Returns {"ok": True} on
        success, {"ok": False, "error": "email_exists"} when the address
        belongs to another account, {"ok": False} otherwise.
        """
        try:
            url = f"{self.url}/auth/v1/admin/users/{user_id}"
            async with self._client() as client:
                response = await client.put(
                    url,
                    headers=self.service_headers,
                    json={"email": new_email, "email_confirm": True},
                )
                if response.status_code not in [200, 201]:
                    error_text = response.text
                    print(f"❌ Update user email failed: {response.status_code} - {error_text}")
                    lowered = error_text.lower()
                    if "email_exists" in lowered or "already been registered" in lowered or "already registered" in lowered:
                        return {"ok": False, "error": "email_exists"}
                    return {"ok": False}

                # Keep the copy on profiles in step. Best-effort: the auth
                # user is the source of truth for login.
                try:
                    await client.patch(
                        f"{self.url}/rest/v1/profiles",
                        headers=self.service_headers,
                        params={"id": f"eq.{user_id}"},
                        json={"email": new_email},
                    )
                except Exception as e:
                    print(f"⚠️ Could not sync profiles.email for {user_id}: {e}")
            return {"ok": True}
        except Exception as e:
            print(f"❌ Update user email error: {str(e)}")
            return {"ok": False}

    async def create_user_profile(self, user_id: str, email: str, full_name: Optional[str] = None, role: str = "customer") -> Optional[Dict[str, Any]]:
        """
        Create a user profile in the public.profiles table.

        This is called after creating the auth user to ensure the profile exists.
        Uses SERVICE ROLE headers to bypass RLS.

        NOTE: The table is 'profiles' not 'users' per DATABASE_SCHEMA.sql
        """
        try:
            url = f"{self.url}/rest/v1/profiles"

            # Profile data matching the 'profiles' table schema
            # Columns: id, full_name, business_name, avatar_url, phone, created_at, updated_at
            profile_data = {
                "id": user_id,
                "full_name": full_name
            }

            # MUST use service_headers to bypass RLS
            async with self._client() as client:
                response = await client.post(
                    url,
                    headers={**self.service_headers, "Prefer": "return=representation"},
                    json=profile_data
                )

            if response.status_code in [200, 201]:
                result = response.json()
                print(f"✅ Created user profile: {user_id}")
                return result[0] if isinstance(result, list) else result
            else:
                error_text = response.text
                print(f"❌ Failed to create user profile: {response.status_code} - {error_text}")
                return None
        except Exception as e:
            print(f"❌ Create user profile error: {str(e)}")
            return None

    async def delete_auth_user(self, user_id: str) -> bool:
        """
        Delete a user from Supabase Auth (rollback operation).

        Used when profile creation fails after auth user was created.
        """
        try:
            url = f"{self.url}/auth/v1/admin/users/{user_id}"

            async with self._client() as client:
                response = await client.delete(
                    url,
                    headers=self.service_headers
                )

            if response.status_code in [200, 204]:
                print(f"✅ Deleted auth user (rollback): {user_id}")
                return True
            else:
                print(f"❌ Failed to delete auth user: {response.status_code} - {response.text}")
                return False
        except Exception as e:
            print(f"❌ Delete auth user error: {str(e)}")
            return False
    
    async def sign_in(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        """Sign in a user"""
        try:
            url = f"{self.url}/auth/v1/token?grant_type=password"

            async with self._client() as client:
                response = await client.post(
                    url,
                    headers=self.headers,
                    json={"email": email, "password": password}
                )

            if response.status_code == 200:
                data = response.json()
                # Supabase returns: { user: {...}, access_token: ..., ... }
                # Wrap to provide consistent interface
                return {"user": data.get("user"), "session": data, "raw": data}
            else:
                error_text = response.text
                print(f"❌ Sign in failed: {response.status_code} - {error_text}")
                return None
        except Exception as e:
            print(f"❌ Sign in error: {str(e)}")
            return None
    
    async def insert_record(self, table: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Insert a record into a table"""
        try:
            url = f"{self.url}/rest/v1/{table}"

            print(f"[DB INSERT] Table: {table}")
            print(f"[DB INSERT] Columns: {list(data.keys())}")

            async with self._client() as client:
                response = await client.post(
                    url,
                    headers={**self.headers, "Prefer": "return=representation"},
                    json=data
                )

            if response.status_code in [200, 201]:
                result = response.json()
                print(f"✅ [DB INSERT] Success! Inserted into {table}")
                # Supabase returns an array, extract first element
                if isinstance(result, list) and len(result) > 0:
                    return result[0]
                return result
            else:
                # CRITICAL: Log the actual error from Supabase
                error_text = response.text
                print(f"❌ [DB INSERT] Failed: {response.status_code}")
                print(f"❌ [DB INSERT] Error: {error_text}")
                print(f"❌ [DB INSERT] Table: {table}, Data keys: {list(data.keys())}")
                # Check for common issues
                if "violates row-level security" in error_text.lower():
                    print("❌ [DB INSERT] RLS VIOLATION - Check user_id and auth token")
                if "violates foreign key constraint" in error_text.lower():
                    print("❌ [DB INSERT] FOREIGN KEY ERROR - user_id may not exist in auth.users")
                if "duplicate key" in error_text.lower():
                    print("❌ [DB INSERT] DUPLICATE KEY - Record already exists")
                return None
        except Exception as e:
            print(f"❌ [DB INSERT] Exception: {str(e)}")
            import traceback
            traceback.print_exc()
            return None
    
    async def select_records(
        self, table: str, filters: Optional[Dict[str, Any]] = None, columns: Optional[str] = None,
    ) -> Optional[list]:
        """Select records from a table (``columns``: a PostgREST select list)."""
        try:
            url = f"{self.url}/rest/v1/{table}"
            params = {}
            if columns:
                params["select"] = columns
            
            if filters:
                for key, value in filters.items():
                    params[key] = f"eq.{value}"
            
            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )
            
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            print(f"❌ Select error: {str(e)}")
            return None
    
    async def get_user_websites(self, user_id: str, columns: Optional[str] = None) -> Optional[list]:
        """Get all websites for a user (all columns unless ``columns`` is given)"""
        try:
            return await self.select_records("websites", {"user_id": user_id}, columns=columns)
        except Exception as e:
            print(f"❌ Get user websites error: {str(e)}")
            return []

    async def count_user_websites(self, user_id: str) -> int:
        """How many website rows a user has (every status), without reading
        the rows: each carries its full HTML (about 60 KB), and callers that
        only want the number were downloading all of it. 0 on error."""
        try:
            async with self._client() as client:
                response = await client.get(
                    f"{self.url}/rest/v1/websites",
                    headers={**self.headers, "Prefer": "count=exact"},
                    params={"user_id": f"eq.{user_id}", "select": "id", "limit": "1"},
                )
            if response.status_code in (200, 206):
                content_range = response.headers.get("content-range", "")
                if "/" in content_range:
                    total = content_range.split("/")[1]
                    if total.isdigit():
                        return int(total)
            # No usable count header: count the ids instead (still no HTML).
            rows = await self.get_user_websites(user_id, columns="id")
            return len(rows or [])
        except Exception as e:
            print(f"❌ Count user websites error: {str(e)}")
            return 0

    async def create_website(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Create a new website record"""
        try:
            return await self.insert_record("websites", data)
        except Exception as e:
            print(f"❌ Create website error: {str(e)}")
            return None

    async def get_website(self, website_id: str) -> Optional[Dict[str, Any]]:
        """Get a website by ID"""
        try:
            url = f"{self.url}/rest/v1/websites"
            params = {"id": f"eq.{website_id}"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                records = response.json()
                return records[0] if records else None
            return None
        except Exception as e:
            print(f"❌ Get website error: {str(e)}")
            return None

    async def get_menu_items(self, website_id: str) -> List[Dict[str, Any]]:
        """The stored menu for a website in the generator's item shape
        ({name, price, category, ...}); [] when none or on any error."""
        try:
            async with self._client() as client:
                items_resp = await client.get(
                    f"{self.url}/rest/v1/menu_items",
                    headers=self.headers,
                    params={"website_id": f"eq.{website_id}", "select": "*"},
                )
                cats_resp = await client.get(
                    f"{self.url}/rest/v1/menu_categories",
                    headers=self.headers,
                    params={"website_id": f"eq.{website_id}", "select": "*"},
                )
            if items_resp.status_code != 200:
                return []
            from app.services.menu_persistence import items_from_rows
            cats = cats_resp.json() if cats_resp.status_code == 200 else []
            return items_from_rows(items_resp.json() or [], cats or [])
        except Exception as e:
            print(f"❌ Get menu items error: {str(e)}")
            return []

    async def update_website(self, website_id: str, data: Dict[str, Any]) -> bool:
        """
        Update a website record.

        CRITICAL FIX: Uses return=representation to verify rows were actually updated.
        Supabase returns 204 even when 0 rows match, so we must check the response body.

        A PATCH is all-or-nothing, so ONE column the schema does not have throws
        the whole write away. A regeneration on 2026-09-13 wrote a derived
        ``integrations`` list that no migration ever created: PostgREST answered
        PGRST204, and the freshly generated HTML, meta tags, sections and
        generation_count went with it. Code and schema land in either order in
        production, so this cannot be prevented by being careful — an unknown
        column is dropped and the write retried, loudly, so schema drift costs
        a field instead of the merchant's website.
        """
        payload = dict(data)
        dropped: list = []
        try:
            url = f"{self.url}/rest/v1/websites"
            params = {"id": f"eq.{website_id}"}

            # One attempt, plus one per column PostgREST says does not exist.
            for _attempt in range(len(payload) + 1):
                async with self._client() as client:
                    response = await client.patch(
                        url,
                        # CRITICAL: Use return=representation to get updated rows back
                        # return=minimal returns 204 even when 0 rows are updated!
                        headers={**self.headers, "Prefer": "return=representation"},
                        params=params,
                        json=payload
                    )

                if response.status_code in [200, 204]:
                    # CRITICAL: Check if any rows were actually updated
                    result = response.json() if response.text else []
                    if isinstance(result, list) and len(result) > 0:
                        if dropped:
                            print(
                                f"⚠️ [DB UPDATE] Website {website_id} updated WITHOUT "
                                f"{dropped} — the schema has no such column(s)"
                            )
                        else:
                            print(f"✅ [DB UPDATE] Website {website_id} updated successfully")
                        return True
                    # No rows updated - this is a failure!
                    print(f"❌ [DB UPDATE] Website {website_id}: 0 rows affected (record may not exist)")
                    print(f"❌ [DB UPDATE] Response: {response.text}")
                    return False

                unknown = unknown_column(response.status_code, response.text)
                if not unknown or unknown not in payload:
                    print(f"❌ [DB UPDATE] Failed: {response.status_code} - {response.text}")
                    return False
                if unknown in CRITICAL_WEBSITE_COLUMNS:
                    # Dropping one of these would "succeed" while writing
                    # nothing that mattered. Fail instead, so it is fixed.
                    print(
                        f"❌ [DB UPDATE] Failed: the schema has no {unknown!r} column and "
                        f"it is not optional — {response.status_code} {response.text}"
                    )
                    return False
                print(
                    f"⚠️ [DB UPDATE] Website {website_id}: dropping unknown column "
                    f"{unknown!r} and retrying"
                )
                payload.pop(unknown, None)
                dropped.append(unknown)
                if not payload:
                    print(f"❌ [DB UPDATE] Website {website_id}: nothing left to write")
                    return False
            print(f"❌ [DB UPDATE] Website {website_id}: gave up after dropping {dropped}")
            return False
        except Exception as e:
            print(f"❌ Update website error: {str(e)}")
            return False

    async def delete_from_table(self, table: str, column: str, value: str) -> Dict[str, Any]:
        """Delete records from a table by column value"""
        try:
            url = f"{self.url}/rest/v1/{table}"
            params = {column: f"eq.{value}"}

            async with self._client() as client:
                response = await client.delete(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code in [200, 204]:
                print(f"✅ Deleted from {table} where {column}={value}")
                return {"success": True, "deleted": table}
            else:
                error_text = response.text
                print(f"⚠️ Delete from {table} returned {response.status_code}: {error_text}")
                # Check if it's a foreign key constraint error (code 23503)
                if "23503" in error_text or "foreign key constraint" in error_text.lower():
                    print(f"❌ Foreign key constraint prevents deletion from {table}")
                    return {"success": False, "table": table, "error": f"Foreign key constraint: {error_text}"}
                # For 404 or empty results, it's okay - no matching records
                return {"success": True, "deleted": table, "note": "No matching records or already deleted"}
        except Exception as e:
            print(f"❌ Delete from {table} error: {str(e)}")
            return {"success": False, "table": table, "error": str(e)}

    async def nullify_column_by_ids(self, table: str, column_to_nullify: str, filter_column: str, ids: list) -> Dict[str, Any]:
        """Set a column to NULL for records matching given IDs"""
        if not ids:
            return {"success": True, "updated": 0}
        try:
            url = f"{self.url}/rest/v1/{table}"
            # Use 'in' filter for multiple IDs
            id_list = ",".join(ids)
            params = {filter_column: f"in.({id_list})"}

            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params=params,
                    json={column_to_nullify: None}
                )

            if response.status_code in [200, 204]:
                print(f"✅ Nullified {column_to_nullify} in {table} for {len(ids)} records")
                return {"success": True, "updated": len(ids)}
            else:
                print(f"⚠️ Nullify {column_to_nullify} in {table} returned {response.status_code}: {response.text}")
                return {"success": False, "error": response.text}
        except Exception as e:
            print(f"❌ Nullify {column_to_nullify} in {table} error: {str(e)}")
            return {"success": False, "error": str(e)}

    async def nullify_column_by_website(self, table: str, column_to_nullify: str, website_id: str) -> Dict[str, Any]:
        """Set a column to NULL for all records of a website"""
        try:
            url = f"{self.url}/rest/v1/{table}"
            params = {"website_id": f"eq.{website_id}"}

            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params=params,
                    json={column_to_nullify: None}
                )

            if response.status_code in [200, 204]:
                print(f"✅ Nullified {column_to_nullify} in {table} for website {website_id}")
                return {"success": True}
            else:
                print(f"⚠️ Nullify {column_to_nullify} in {table} returned {response.status_code}: {response.text}")
                return {"success": False, "error": response.text}
        except Exception as e:
            print(f"❌ Nullify {column_to_nullify} in {table} error: {str(e)}")
            return {"success": False, "error": str(e)}

    async def get_rider_ids_for_website(self, website_id: str) -> list:
        """Get all rider IDs for a website"""
        try:
            url = f"{self.url}/rest/v1/riders"
            params = {"website_id": f"eq.{website_id}", "select": "id"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                riders = response.json()
                return [r['id'] for r in riders]
            return []
        except Exception as e:
            print(f"❌ Get rider IDs error: {str(e)}")
            return []

    async def get_conversation_ids_for_website(self, website_id: str) -> list:
        """Get all conversation IDs for a website"""
        try:
            url = f"{self.url}/rest/v1/chat_conversations"
            params = {"website_id": f"eq.{website_id}", "select": "id"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                conversations = response.json()
                return [c['id'] for c in conversations]
            return []
        except Exception as e:
            print(f"❌ Get conversation IDs error: {str(e)}")
            return []

    async def delete_by_ids(self, table: str, column: str, ids: list) -> Dict[str, Any]:
        """Delete records by a list of IDs"""
        if not ids:
            return {"success": True, "deleted": 0}

        try:
            url = f"{self.url}/rest/v1/{table}"
            # Use the 'in' operator for multiple IDs
            ids_str = ",".join([f'"{id}"' for id in ids])
            params = {column: f"in.({ids_str})"}

            async with self._client() as client:
                response = await client.delete(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code in [200, 204]:
                print(f"✅ Deleted {len(ids)} records from {table}")
                return {"success": True, "deleted": len(ids)}
            else:
                print(f"⚠️ Delete by IDs from {table} returned {response.status_code}")
                return {"success": True, "deleted": 0}
        except Exception as e:
            print(f"❌ Delete by IDs from {table} error: {str(e)}")
            return {"success": False, "error": str(e)}

    async def delete_website_cascade(self, website_id: str) -> Dict[str, Any]:
        """
        Delete a website and ALL related data in the correct order
        IMPORTANT: Delete children before parent to avoid foreign key errors
        """
        try:
            deleted_tables = []

            print(f"[Delete Cascade] Starting deletion for website: {website_id}")

            # STEP 1: Get IDs we need for nested deletions
            rider_ids = await self.get_rider_ids_for_website(website_id)
            conversation_ids = await self.get_conversation_ids_for_website(website_id)

            print(f"[Delete Cascade] Found {len(rider_ids)} riders, {len(conversation_ids)} conversations")

            # STEP 2: Delete chat messages (child of chat_conversations)
            if conversation_ids:
                result = await self.delete_by_ids("chat_messages", "conversation_id", conversation_ids)
                deleted_tables.append(f"chat_messages ({result.get('deleted', 0)} records)")
            print("[Delete Cascade] Deleted chat messages")

            # STEP 3: Delete chat conversations
            await self.delete_from_table("chat_conversations", "website_id", website_id)
            deleted_tables.append("chat_conversations")
            print("[Delete Cascade] Deleted chat conversations")

            # STEP 4: Delete rider locations (child of riders)
            if rider_ids:
                result = await self.delete_by_ids("rider_locations", "rider_id", rider_ids)
                deleted_tables.append(f"rider_locations ({result.get('deleted', 0)} records)")
            print("[Delete Cascade] Deleted rider locations")

            # STEP 5: Delete order items (child of delivery_orders)
            # First get order IDs
            order_ids = await self.get_order_ids_for_website(website_id)
            if order_ids:
                result = await self.delete_by_ids("order_items", "order_id", order_ids)
                deleted_tables.append(f"order_items ({result.get('deleted', 0)} records)")
            print("[Delete Cascade] Deleted order items")

            # STEP 5.5: Nullify rider_id on delivery_orders BEFORE deleting them
            # This prevents FK constraint errors when deleting riders later
            await self.nullify_column_by_website("delivery_orders", "rider_id", website_id)
            print("[Delete Cascade] Nullified rider_id on delivery_orders")

            # STEP 6: Delete delivery orders
            result = await self.delete_from_table("delivery_orders", "website_id", website_id)
            if not result.get("success"):
                print(f"⚠️ [Delete Cascade] Warning: delivery_orders deletion may have failed: {result}")
            deleted_tables.append("delivery_orders")
            print("[Delete Cascade] Deleted delivery orders")

            # STEP 7: Delete menu items
            await self.delete_from_table("menu_items", "website_id", website_id)
            deleted_tables.append("menu_items")
            print("[Delete Cascade] Deleted menu items")

            # STEP 8: Delete menu categories
            await self.delete_from_table("menu_categories", "website_id", website_id)
            deleted_tables.append("menu_categories")
            print("[Delete Cascade] Deleted menu categories")

            # STEP 9: Delete delivery zones
            await self.delete_from_table("delivery_zones", "website_id", website_id)
            deleted_tables.append("delivery_zones")
            print("[Delete Cascade] Deleted delivery zones")

            # STEP 10: Delete delivery settings
            await self.delete_from_table("delivery_settings", "website_id", website_id)
            deleted_tables.append("delivery_settings")
            print("[Delete Cascade] Deleted delivery settings")

            # STEP 11: Delete riders - CRITICAL for website deletion
            rider_result = await self.delete_from_table("riders", "website_id", website_id)
            if not rider_result.get("success"):
                # If riders can't be deleted, try setting website_id to NULL instead
                print("⚠️ [Delete Cascade] Riders delete failed, trying to nullify website_id")
                nullify_result = await self.nullify_column_by_ids("riders", "website_id", "id", rider_ids)
                if not nullify_result.get("success"):
                    print(f"❌ [Delete Cascade] Cannot delete or nullify riders: {rider_result}")
                    return {
                        "success": False,
                        "message": f"Failed to remove riders association: {rider_result.get('error', 'Unknown error')}",
                        "deleted_tables": deleted_tables
                    }
            deleted_tables.append("riders")
            print("[Delete Cascade] Deleted/nullified riders")

            # STEP 12: Delete generation jobs
            await self.delete_from_table("generation_jobs", "website_id", website_id)
            deleted_tables.append("generation_jobs")
            print("[Delete Cascade] Deleted generation jobs")

            # STEP 13: FINALLY delete the website itself
            url = f"{self.url}/rest/v1/websites"
            params = {"id": f"eq.{website_id}"}

            async with self._client() as client:
                response = await client.delete(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code in [200, 204]:
                print(f"✅ [Delete Cascade] Website deleted successfully: {website_id}")
                return {
                    "success": True,
                    "message": "Website and all related data deleted successfully",
                    "deleted_tables": deleted_tables
                }
            else:
                error_detail = response.text
                print(f"❌ [Delete Cascade] Website delete failed: {response.status_code} - {error_detail}")
                return {
                    "success": False,
                    "message": f"Failed to delete website: {error_detail}",
                    "status_code": response.status_code,
                    "deleted_tables": deleted_tables
                }

        except Exception as e:
            print(f"❌ [Delete Cascade] Exception: {str(e)}")
            import traceback
            traceback.print_exc()
            return {"success": False, "message": f"Exception: {str(e)}"}

    async def get_order_ids_for_website(self, website_id: str) -> list:
        """Get all order IDs for a website"""
        try:
            url = f"{self.url}/rest/v1/delivery_orders"
            params = {"website_id": f"eq.{website_id}", "select": "id"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                orders = response.json()
                return [o['id'] for o in orders]
            return []
        except Exception as e:
            print(f"❌ Get order IDs error: {str(e)}")
            return []

    async def delete_website(self, website_id: str) -> Dict[str, Any]:
        """Delete a website record and all related data (CASCADE)"""
        # Use the new cascade delete method
        return await self.delete_website_cascade(website_id)

    async def get_user_subscription(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user's subscription details"""
        try:
            url = f"{self.url}/rest/v1/subscriptions"
            params = {"user_id": f"eq.{user_id}"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                records = response.json()
                return records[0] if records else None
            return None
        except Exception as e:
            print(f"❌ Get subscription error: {str(e)}")
            return None

    async def update_user_subscription(self, user_id: str, data: Dict[str, Any]) -> bool:
        """Update user's subscription. Uses service_headers to bypass RLS."""
        try:
            # First check if subscription exists
            existing = await self.get_user_subscription(user_id)

            url = f"{self.url}/rest/v1/subscriptions"

            if existing:
                # Update existing subscription
                params = {"user_id": f"eq.{user_id}"}

                async with self._client() as client:
                    response = await client.patch(
                        url,
                        headers={**self.service_headers, "Prefer": "return=minimal"},
                        params=params,
                        json=data
                    )

                success = response.status_code in [200, 204]
                if success:
                    print(f"✅ Updated subscription for user: {user_id}")
                else:
                    print(f"❌ Failed to update subscription: {response.status_code} - {response.text}")
                return success
            else:
                # Create new subscription using service_headers to bypass RLS
                data["user_id"] = user_id
                async with self._client() as client:
                    response = await client.post(
                        url,
                        headers={**self.service_headers, "Prefer": "return=representation"},
                        json=data
                    )

                success = response.status_code in [200, 201]
                if success:
                    print(f"✅ Created subscription for user: {user_id}")
                else:
                    print(f"❌ Failed to create subscription: {response.status_code} - {response.text}")
                return success

        except Exception as e:
            print(f"❌ Update subscription error: {str(e)}")
            return False

    async def update_subscription(self, user_id: str, data: Dict[str, Any]) -> bool:
        """Alias for update_user_subscription"""
        return await self.update_user_subscription(user_id, data)

    async def update_payment_status(self, payment_id: str, status: str) -> bool:
        """Update payment status"""
        try:
            url = f"{self.url}/rest/v1/payments"
            params = {"id": f"eq.{payment_id}"}

            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params=params,
                    json={"status": status}
                )

            return response.status_code in [200, 204]
        except Exception as e:
            print(f"❌ Update payment status error: {str(e)}")
            return False

    async def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user from Supabase Auth by ID"""
        try:
            url = f"{self.url}/auth/v1/admin/users/{user_id}"

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers
                )

            if response.status_code == 200:
                data = response.json()
                # Return as a simple object-like dict with common accessors
                return type('User', (), {
                    'id': data.get('id'),
                    'email': data.get('email'),
                    'user_metadata': data.get('user_metadata', {}),
                    'raw': data
                })()
            return None
        except Exception as e:
            print(f"❌ Get user error: {str(e)}")
            return None

    async def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user by ID (UUID string) from users table"""
        try:
            url = f"{self.url}/rest/v1/users"
            params = {"id": f"eq.{user_id}", "select": "*"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.headers,
                    params=params
                )

            if response.status_code == 200:
                records = response.json()
                return records[0] if records else None
            return None
        except Exception as e:
            print(f"❌ Get user by ID error: {str(e)}")
            return None


    async def storage_object_exists(self, bucket: str, path: str) -> bool:
        """True if ``path`` exists in ``bucket``. Uses the list endpoint with
        the object's own folder as prefix and its name as the search term, so
        a miss costs one small request and no 400 in the logs."""
        try:
            folder, _, name = path.rpartition("/")
            if not name:
                return False
            url = f"{self.url}/storage/v1/object/list/{bucket}"
            async with self._client() as client:
                response = await client.post(
                    url,
                    headers=self.service_headers,
                    json={"prefix": folder, "search": name, "limit": 20, "offset": 0},
                    timeout=15.0,
                )
            if response.status_code != 200:
                return False
            return any((item or {}).get("name") == name for item in response.json() or [])
        except Exception as e:
            print(f"❌ storage_object_exists error: {str(e)}")
            return False

    async def list_storage_folders(self, bucket: str) -> list:
        """
        List all top-level folders in a storage bucket.
        This is used to find websites in storage that may be missing from the database.

        Returns a list of folder names (subdomains).
        """
        try:
            url = f"{self.url}/storage/v1/object/list/{bucket}"

            # Use service headers to bypass RLS
            async with self._client() as client:
                response = await client.post(
                    url,
                    headers=self.service_headers,
                    json={
                        "prefix": "",
                        "limit": 1000,
                        "offset": 0,
                        "sortBy": {"column": "name", "order": "asc"}
                    },
                    timeout=30.0
                )

            if response.status_code == 200:
                items = response.json()
                # Filter to only get folders (items with no dot extension that look like subdomains)
                # Folders in Supabase storage are represented by their name
                folders = []
                for item in items:
                    name = item.get("name", "")
                    # Skip if it's a file (has extension) or empty
                    if name and "." not in name:
                        folders.append(name)
                    # Also check if it's a UUID-like folder (for user_id paths)
                    elif name and len(name) == 36 and name.count("-") == 4:
                        folders.append(name)
                return folders
            else:
                print(f"❌ List storage folders failed: {response.status_code} - {response.text}")
                return []
        except Exception as e:
            print(f"❌ List storage folders error: {str(e)}")
            return []

    async def list_all_websites_from_db(self) -> list:
        """
        Get all websites from the database.
        Returns list of website records with id, subdomain, user_id, business_name, status.
        """
        try:
            url = f"{self.url}/rest/v1/websites"
            params = {"select": "id,subdomain,user_id,business_name,status,created_at"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.service_headers,
                    params=params
                )

            if response.status_code == 200:
                return response.json()
            else:
                print(f"❌ List all websites failed: {response.status_code}")
                return []
        except Exception as e:
            print(f"❌ List all websites error: {str(e)}")
            return []

    async def get_website_by_subdomain(self, subdomain: str) -> Optional[Dict[str, Any]]:
        """Get a website by its subdomain"""
        try:
            url = f"{self.url}/rest/v1/websites"
            params = {"subdomain": f"eq.{subdomain}", "select": "*"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.service_headers,
                    params=params
                )

            if response.status_code == 200:
                records = response.json()
                return records[0] if records else None
            return None
        except Exception as e:
            print(f"❌ Get website by subdomain error: {str(e)}")
            return None

    async def check_subdomain_available(self, subdomain: str) -> bool:
        """Check if a subdomain is available (not in use)"""
        website = await self.get_website_by_subdomain(subdomain)
        return website is None

    async def check_profile_exists(self, user_id: str) -> bool:
        """
        Check if a profile exists for the given user_id.

        This is CRITICAL because the websites table has a foreign key to profiles,
        NOT to auth.users. If a profile doesn't exist, website creation will fail
        with a foreign key constraint error.
        """
        try:
            url = f"{self.url}/rest/v1/profiles"
            params = {"id": f"eq.{user_id}", "select": "id"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.service_headers,
                    params=params
                )

            if response.status_code == 200:
                records = response.json()
                exists = len(records) > 0
                if exists:
                    print(f"✅ [PROFILE CHECK] Profile exists for user: {user_id}")
                else:
                    print(f"⚠️ [PROFILE CHECK] Profile NOT found for user: {user_id}")
                return exists
            else:
                print(f"❌ [PROFILE CHECK] Error checking profile: {response.status_code}")
                return False
        except Exception as e:
            print(f"❌ [PROFILE CHECK] Exception: {str(e)}")
            return False

    async def ensure_profile_exists(self, user_id: str, email: Optional[str] = None) -> bool:
        """
        Ensure a profile exists for the user, creating one if necessary.

        This is a safety mechanism for cases where:
        1. User registered before the profile trigger was added
        2. Profile creation failed during registration
        3. Database was migrated without profile records

        Returns True if profile exists or was created, False on error.
        """
        try:
            # First check if profile already exists
            if await self.check_profile_exists(user_id):
                return True

            print(f"⚠️ [PROFILE ENSURE] Profile missing for user {user_id}, auto-creating...")

            # Try to get user email from auth if not provided
            if not email:
                user = await self.get_user(user_id)
                if user:
                    email = user.email

            # Create the missing profile
            url = f"{self.url}/rest/v1/profiles"
            profile_data = {
                "id": user_id,
                "full_name": email.split("@")[0] if email else "User",  # Default name from email
                "created_at": "now()",
                "updated_at": "now()"
            }

            async with self._client() as client:
                response = await client.post(
                    url,
                    headers={**self.service_headers, "Prefer": "return=representation"},
                    json=profile_data
                )

            if response.status_code in [200, 201]:
                print(f"✅ [PROFILE ENSURE] Auto-created profile for user: {user_id}")
                return True
            elif "duplicate key" in response.text.lower() or "23505" in response.text:
                # Profile was created between our check and insert (race condition)
                print(f"✅ [PROFILE ENSURE] Profile already exists (race condition): {user_id}")
                return True
            else:
                print(f"❌ [PROFILE ENSURE] Failed to create profile: {response.status_code} - {response.text}")
                return False
        except Exception as e:
            print(f"❌ [PROFILE ENSURE] Exception: {str(e)}")
            return False

    async def list_auth_users(self) -> list:
        """
        List all users from Supabase Auth.
        Used for orphan detection to find users without profiles.
        """
        try:
            url = f"{self.url}/auth/v1/admin/users"

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.service_headers,
                    timeout=30.0
                )

            if response.status_code == 200:
                data = response.json()
                users = data.get("users", [])
                print(f"✅ [AUTH] Retrieved {len(users)} auth users")
                return users
            else:
                print(f"❌ [AUTH] Failed to list users: {response.status_code}")
                return []
        except Exception as e:
            print(f"❌ [AUTH] Exception listing users: {str(e)}")
            return []

    async def list_all_profiles(self) -> list:
        """
        List all profiles from the profiles table.
        Used for orphan detection.
        """
        try:
            url = f"{self.url}/rest/v1/profiles"
            params = {"select": "id,full_name,created_at"}

            async with self._client() as client:
                response = await client.get(
                    url,
                    headers=self.service_headers,
                    params=params
                )

            if response.status_code == 200:
                profiles = response.json()
                print(f"✅ [PROFILES] Retrieved {len(profiles)} profiles")
                return profiles
            else:
                print(f"❌ [PROFILES] Failed to list: {response.status_code}")
                return []
        except Exception as e:
            print(f"❌ [PROFILES] Exception: {str(e)}")
            return []

    async def create_missing_website_record(
        self,
        subdomain: str,
        user_id: Optional[str] = None,
        business_name: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Create a missing website record for an orphaned storage folder.
        This is used to fix websites that exist in storage but not in the database.

        Args:
            subdomain: The subdomain/folder name
            user_id: The owner's user ID (if known)
            business_name: The business name (if known, otherwise derived from subdomain)
        """
        import uuid
        from datetime import datetime

        try:
            # Generate a new UUID for the website if not extractable from storage
            website_id = str(uuid.uuid4())

            # Use subdomain as business name if not provided
            if not business_name:
                # Convert subdomain to readable format (e.g., "wowo-makan" -> "Wowo Makan")
                business_name = subdomain.replace("-", " ").replace("_", " ").title()

            # If user_id is not known, we'll need to either:
            # 1. Set it to a system/admin user
            # 2. Try to extract from storage metadata
            # For now, we'll create without user_id if not provided (will need manual fix)
            website_data = {
                "id": website_id,
                "subdomain": subdomain,
                "business_name": business_name,
                "status": "published",  # Assume published since it's in storage
                "created_at": datetime.utcnow().isoformat(),
                "updated_at": datetime.utcnow().isoformat()
            }

            if user_id:
                website_data["user_id"] = user_id

            url = f"{self.url}/rest/v1/websites"

            async with self._client() as client:
                response = await client.post(
                    url,
                    headers={**self.service_headers, "Prefer": "return=representation"},
                    json=website_data
                )

            if response.status_code in [200, 201]:
                result = response.json()
                created = result[0] if isinstance(result, list) else result
                print(f"✅ Created missing website record: {subdomain} -> {website_id}")
                return created
            else:
                print(f"❌ Create missing website failed: {response.status_code} - {response.text}")
                return None
        except Exception as e:
            print(f"❌ Create missing website error: {str(e)}")
            return None


    # =====================================================================
    # Email verification (block-at-publish/pay)
    # =====================================================================

    async def is_email_verified(self, user_id: str) -> bool:
        """
        Return True if the user's email has been verified.

        Source of truth is profiles.email_verified (set when the user enters
        the 6-digit code). Existing accounts were grandfathered to verified by
        migration 045.

        FAIL-OPEN on read errors (returns True). This gate is anti-abuse, not
        a security boundary protecting money or data, so the dangerous failure
        mode is locking out legitimate users — e.g. if this code deploys before
        migration 045 runs the `email_verified` column won't exist and the read
        400s. In that case we must NOT block everyone; we let the action through
        and log loudly. A real (post-migration, healthy DB) row always reads
        cleanly, so new unverified accounts are still correctly blocked.
        """
        try:
            url = f"{self.url}/rest/v1/profiles"
            params = {"id": f"eq.{user_id}", "select": "email_verified"}

            async with self._client() as client:
                response = await client.get(url, headers=self.service_headers, params=params)

            if response.status_code == 200:
                records = response.json()
                if records:
                    return bool(records[0].get("email_verified"))
                # No profile row at all — anomalous (the signup trigger creates
                # one). Don't hard-block; treat as verified and log.
                print(f"⚠️ [VERIFY] No profile row for {user_id}; allowing (fail-open)")
                return True
            # Non-200: most likely the column/migration isn't present yet.
            print(
                f"⚠️ [VERIFY] is_email_verified read returned {response.status_code} "
                f"({response.text[:200]}); allowing (fail-open)"
            )
            return True
        except Exception as e:
            print(f"⚠️ [VERIFY] is_email_verified error: {str(e)}; allowing (fail-open)")
            return True

    async def mark_email_verified(self, user_id: str) -> bool:
        """Flip profiles.email_verified = true (idempotent)."""
        try:
            url = f"{self.url}/rest/v1/profiles"
            params = {"id": f"eq.{user_id}"}
            data = {"email_verified": True, "email_verified_at": "now()"}

            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.service_headers, "Prefer": "return=representation"},
                    params=params,
                    json=data,
                )

            if response.status_code in [200, 204]:
                result = response.json() if response.text else []
                if isinstance(result, list) and len(result) == 0:
                    # No profile row — ensure one exists then retry once.
                    await self.ensure_profile_exists(user_id)
                    async with self._client() as client:
                        response = await client.patch(
                            url,
                            headers={**self.service_headers, "Prefer": "return=representation"},
                            params=params,
                            json=data,
                        )
                    result = response.json() if response.text else []
                ok = isinstance(result, list) and len(result) > 0
                if ok:
                    print(f"✅ [VERIFY] Email marked verified for user: {user_id}")
                return ok
            print(f"❌ [VERIFY] mark_email_verified failed: {response.status_code} - {response.text}")
            return False
        except Exception as e:
            print(f"❌ [VERIFY] mark_email_verified error: {str(e)}")
            return False

    async def create_verification_code(self, user_id: str, code_hash: str, expires_at_iso: str) -> bool:
        """
        Store a new verification code hash, invalidating any prior unconsumed
        codes for this user (only the newest code is valid).
        """
        try:
            base = f"{self.url}/rest/v1/email_verification_codes"

            # Invalidate previous unconsumed codes (mark consumed=now) so the
            # latest emailed code is the only one that can succeed.
            async with self._client() as client:
                await client.patch(
                    base,
                    headers={**self.service_headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}", "consumed_at": "is.null"},
                    json={"consumed_at": "now()"},
                )

                response = await client.post(
                    base,
                    headers={**self.service_headers, "Prefer": "return=representation"},
                    json={
                        "user_id": user_id,
                        "code_hash": code_hash,
                        "expires_at": expires_at_iso,
                    },
                )

            if response.status_code in [200, 201]:
                print(f"✅ [VERIFY] Stored verification code for user: {user_id}")
                return True
            print(f"❌ [VERIFY] create_verification_code failed: {response.status_code} - {response.text}")
            return False
        except Exception as e:
            print(f"❌ [VERIFY] create_verification_code error: {str(e)}")
            return False

    async def get_active_verification_code(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Return the newest unconsumed verification-code row for a user, or None."""
        try:
            url = f"{self.url}/rest/v1/email_verification_codes"
            params = {
                "user_id": f"eq.{user_id}",
                "consumed_at": "is.null",
                "select": "id,code_hash,expires_at,attempts,created_at",
                "order": "created_at.desc",
                "limit": "1",
            }

            async with self._client() as client:
                response = await client.get(url, headers=self.service_headers, params=params)

            if response.status_code == 200:
                records = response.json()
                return records[0] if records else None
            return None
        except Exception as e:
            print(f"❌ [VERIFY] get_active_verification_code error: {str(e)}")
            return None

    async def increment_verification_attempts(self, code_id: str, attempts: int) -> bool:
        """Bump the attempt counter on a verification-code row."""
        try:
            url = f"{self.url}/rest/v1/email_verification_codes"
            params = {"id": f"eq.{code_id}"}
            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.service_headers, "Prefer": "return=minimal"},
                    params=params,
                    json={"attempts": attempts},
                )
            return response.status_code in [200, 204]
        except Exception as e:
            print(f"❌ [VERIFY] increment_verification_attempts error: {str(e)}")
            return False

    async def consume_verification_code(self, code_id: str) -> bool:
        """Mark a verification-code row as consumed so it cannot be reused."""
        try:
            url = f"{self.url}/rest/v1/email_verification_codes"
            params = {"id": f"eq.{code_id}"}
            async with self._client() as client:
                response = await client.patch(
                    url,
                    headers={**self.service_headers, "Prefer": "return=minimal"},
                    params=params,
                    json={"consumed_at": "now()"},
                )
            return response.status_code in [200, 204]
        except Exception as e:
            print(f"❌ [VERIFY] consume_verification_code error: {str(e)}")
            return False


# Create singleton instance
supabase_service = SupabaseService()


async def get_supabase_client():
    """
    Async helper function to get the supabase client.
    Returns the supabase client from the service instance.
    """
    return supabase_service.supabase