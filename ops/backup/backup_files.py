"""Download Supabase Storage files that are new or changed since the last run.

usage: backup_files.py OUTPUT_DIR [PREVIOUS_MANIFEST]

Only changed files are fetched because every download counts towards the
Supabase egress quota. Writes OUTPUT_DIR/files/<bucket>/<path> and
OUTPUT_DIR/manifest.json, the state the next run compares against.
Needs: SUPABASE_DB_URL, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY and psql.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from db_url import normalize

QUERY = """select coalesce(json_agg(json_build_object(
  'bucket', bucket_id, 'name', name, 'version', updated_at::text,
  'type', metadata->>'mimetype') order by bucket_id, name), '[]')
  from storage.objects where metadata is not null"""


def list_objects() -> list[dict]:
    out = subprocess.run(
        ["psql", normalize(os.environ["SUPABASE_DB_URL"])[0], "-X", "-v", "ON_ERROR_STOP=1", "-At", "-c", QUERY],
        check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(out)


def download(bucket: str, name: str, attempts: int = 3) -> bytes:
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    base = os.environ["SUPABASE_URL"].rstrip("/")
    url = f"{base}/storage/v1/object/{urllib.parse.quote(bucket)}/{urllib.parse.quote(name)}"
    request = urllib.request.Request(url, headers={"apikey": key, "Authorization": f"Bearer {key}"})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == attempts:
                raise
            time.sleep(2 * attempt)
    raise AssertionError("unreachable")


def main() -> int:
    out = Path(sys.argv[1])
    previous: dict = {}
    if len(sys.argv) > 2 and Path(sys.argv[2]).exists():
        previous = json.loads(Path(sys.argv[2]).read_text())
    root = (out / "files").resolve()
    root.mkdir(parents=True, exist_ok=True)

    manifest: dict = {}
    fetched = size = 0
    failed: list[str] = []
    for obj in list_objects():
        path = f"{obj['bucket']}/{obj['name']}"
        entry = {"version": obj["version"], "type": obj["type"]}
        if previous.get(path) == entry:
            manifest[path] = entry
            continue
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            failed.append(path)
            continue
        try:
            data = download(obj["bucket"], obj["name"])
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            print(f"could not download {path}: {error}")
            failed.append(path)  # stays different from the live version, so the next run retries it
            if path in previous:
                manifest[path] = previous[path]  # the older copy is still restorable
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest[path] = entry
        fetched += 1
        size += len(data)

    (out / "manifest.json").write_text(json.dumps(manifest, indent=0, sort_keys=True))
    print(f"{fetched} new or changed files ({size / 1e6:.1f} MB), {len(manifest)} tracked, {len(failed)} failed")
    if failed:
        print(f"::warning::{len(failed)} storage files could not be backed up; the next run retries them")
    # Everything failing means a bad key or URL, not a few odd files.
    return 1 if failed and not manifest else 0


if __name__ == "__main__":
    raise SystemExit(main())
