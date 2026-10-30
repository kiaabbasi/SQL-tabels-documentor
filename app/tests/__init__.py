"""Test package.

Importing any repository pulls in `app.db.mariadb`, which imports the native
`mariadb` client. That client needs libmariadb + a compiler and may be missing
from a dev machine, while the suite never opens a real connection (tests patch
`fetch_rows` / `get_driver`). So a minimal stand-in is registered **only** when
the real module cannot be imported.

The stand-in refuses to be instantiated, so a test that accidentally reaches the
real connection path fails loudly instead of silently passing. Every other
missing dependency still raises at import time.
"""

try:
    import mariadb  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    import sys
    import types

    _stub = types.ModuleType("mariadb")

    class ConnectionPool:  # pragma: no cover - guard, never used by tests
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "mariadb is not installed; tests must patch "
                "app.db.mariadb.fetch_rows instead of connecting"
            )

    _stub.ConnectionPool = ConnectionPool
    sys.modules["mariadb"] = _stub
