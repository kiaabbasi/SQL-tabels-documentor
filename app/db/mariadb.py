import mariadb

from app.core.config import settings

# One pool per distinct connection target. Tables that share the same
# address/user/password/database share one pool.
_connection_pools: dict[tuple, object] = {}


def get_connection_pool(table: str | None = None):
    """Create the MariaDB connection pool for one table lazily.

    ``table`` is one of the table names in ``app.core.config.MARIADB_TABLES``.
    ``None`` uses the default ``MARIADB_*`` settings.
    """
    config = settings.mariadb(table)

    if not config.address:
        raise RuntimeError(
            "MARIADB_ADDRESS, MARIADB_USERNAME and MARIADB_PASSWORD must be configured."
        )

    key = (config.address, config.username, config.password, config.database)

    pool = _connection_pools.get(key)
    if pool is None:
        host, port = config.address.rsplit(":", 1)

        pool = mariadb.ConnectionPool(
            pool_name=f"fastapi_pool_{len(_connection_pools)}",
            pool_size=5,
            host=host,
            port=int(port),
            user=config.username,
            password=config.password,
            database=config.database,
        )
        _connection_pools[key] = pool

    return pool


def execute(query: str, params: tuple = (), table: str | None = None) -> int:
    """Run a write statement on a pooled connection and return its row count.

    The connection is committed on success and rolled back on error, so a
    failed write never leaves a half-open transaction in the pool.
    ``table`` selects the table connection settings (``None`` = default).
    """
    connection = get_connection_pool(table).get_connection()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(query, params)
            rowcount = cursor.rowcount
        finally:
            cursor.close()

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return rowcount


def fetch_rows(query: str, params: tuple = (), table: str | None = None) -> list[dict]:
    """Run a query on a pooled connection and map the rows to dicts.

    ``table`` selects the table connection settings (``None`` = default).
    """
    connection = get_connection_pool(table).get_connection()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(query, params)

            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        # Return the connection to the pool.
        connection.close()

    return [dict(zip(columns, row)) for row in rows]
