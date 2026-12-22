"""Print SUPABASE_DB_URL in a form Postgres tools accept.

People paste the raw password into the link, and symbols such as % or @ then
break it. Postgres' own error prints the password, so problems are reported
here without the value, and GitHub is told to hide it in the logs.
"""

import os
import re
import sys
from urllib.parse import quote, unquote


def normalize(raw: str) -> tuple[str, str]:
    """Return (url, password). Raises ValueError without quoting the input."""
    match = re.fullmatch(r"(postgres(?:ql)?://[^:/@\s]+):(.*)@([^@\s]+)", raw.strip(), re.DOTALL)
    if not match:
        raise ValueError("SUPABASE_DB_URL is not a postgresql://user:password@host:port/postgres link")
    head, password, tail = match.group(1), match.group(2).strip(), match.group(3)
    if not password or password == "[YOUR-PASSWORD]":
        raise ValueError("SUPABASE_DB_URL has no real password in it")
    encoded_already = not re.search(r"%(?![0-9A-Fa-f]{2})|[^A-Za-z0-9%._~!$&'()*+,;=-]", password)
    plain = unquote(password) if encoded_already else password
    return f"{head}:{quote(plain, safe='')}@{tail}", plain


def main() -> int:
    raw = os.environ.get("SUPABASE_DB_URL", "")
    try:
        url, password = normalize(raw)
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for value in {password, quote(password, safe=""), url}:
            print("::add-mask::" + value.replace("%", "%25"), file=sys.stderr)
    print(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
