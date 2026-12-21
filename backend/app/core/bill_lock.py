"""One-at-a-time processing of a paid bill.

The gateway's callback and the customer's return to the success page reach
the server within moments of each other. Both read the transaction as
pending, both grant the plan (or the add-on credits), and only then is the
row marked success: a doubled grant. The backend runs as one process, so
holding a lock per bill code while "read status → grant → mark success"
runs makes the second arrival see the first one's result.

If the service is ever run with more than one worker or instance, this
needs a database-side claim instead.
"""

import asyncio
from contextlib import asynccontextmanager
from typing import Dict, Tuple

_locks: Dict[str, Tuple[asyncio.Lock, int]] = {}


@asynccontextmanager
async def bill_lock(bill_code: str):
    key = str(bill_code or "")
    lock, users = _locks.get(key, (None, 0))
    if lock is None:
        lock = asyncio.Lock()
    _locks[key] = (lock, users + 1)
    try:
        async with lock:
            yield
    finally:
        lock, users = _locks[key]
        if users <= 1:
            del _locks[key]
        else:
            _locks[key] = (lock, users - 1)
