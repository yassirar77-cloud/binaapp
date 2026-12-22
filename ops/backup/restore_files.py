"""Upload backed-up Storage files to a new Supabase project.

usage: restore_files.py FILES_DIR MANIFEST

FILES_DIR is the "files" folder after unpacking every files-*.tar.gz in
date order. Needs: TARGET_SUPABASE_URL, TARGET_SERVICE_ROLE_KEY.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def main() -> int:
    root = Path(sys.argv[1])
    manifest = json.loads(Path(sys.argv[2]).read_text())
    base = os.environ["TARGET_SUPABASE_URL"].rstrip("/")
    key = os.environ["TARGET_SERVICE_ROLE_KEY"]
    failed = 0
    # Only what the newest manifest lists: files deleted since stay deleted.
    for path, entry in manifest.items():
        request = urllib.request.Request(
            f"{base}/storage/v1/object/{urllib.parse.quote(path)}",
            method="POST",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Content-Type": entry["type"] or "application/octet-stream",
                "x-upsert": "true",
            },
        )
        try:
            request.data = (root / path).read_bytes()
            urllib.request.urlopen(request, timeout=120).close()
        except OSError as error:
            failed += 1
            print(f"could not restore {path}: {error}")
    print(f"{len(manifest) - failed} files restored, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
