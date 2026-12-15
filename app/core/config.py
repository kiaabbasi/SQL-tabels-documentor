from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives next to this package: app/.env
BASE_DIR = Path(__file__).resolve().parent.parent  # .../app

load_dotenv(str(BASE_DIR / ".env"), encoding="utf-8")

# Tables that can have their own MariaDB connection. The value is the prefix
# of the env vars: MIS_Tables -> MIS_TABLES_ADDRESS, ... (see Settings).
MARIADB_TABLES: dict[str, str] = {
    "MIS_Tables": "MIS_TABLES",
    "MIS_TableFields": "MIS_TABLE_FIELDS",
    "FieldDataMappings": "FIELD_DATA_MAPPINGS",
    "PageContent": "PAGE_CONTENT",
}


class MariadbConfig(BaseModel):
    address: str | None = None
    username: str | None = None
    password: str | None = None
    database: str | None = None


class Settings(BaseSettings):
    # Neo4j configuration
    NEO4J_ADDRESS: str | None = None
    NEO4J_USERNAME: str | None = None
    NEO4J_PASSWORD: str | None = None

    # MariaDB configuration (default for every table)
    MARIADB_ADDRESS: str | None = None
    MARIADB_USERNAME: str | None = None
    MARIADB_PASSWORD: str | None = None
    MARIADB_DATABASE: str = "myDataBase"

    # Per-table MariaDB overrides. When a value is empty or missing, the
    # matching MARIADB_* value above is used.
    MIS_TABLES_ADDRESS: str | None = None
    MIS_TABLES_USERNAME: str | None = None
    MIS_TABLES_PASSWORD: str | None = None
    MIS_TABLES_DATABASE: str | None = None

    MIS_TABLE_FIELDS_ADDRESS: str | None = None
    MIS_TABLE_FIELDS_USERNAME: str | None = None
    MIS_TABLE_FIELDS_PASSWORD: str | None = None
    MIS_TABLE_FIELDS_DATABASE: str | None = None

    FIELD_DATA_MAPPINGS_ADDRESS: str | None = None
    FIELD_DATA_MAPPINGS_USERNAME: str | None = None
    FIELD_DATA_MAPPINGS_PASSWORD: str | None = None
    FIELD_DATA_MAPPINGS_DATABASE: str | None = None

    PAGE_CONTENT_ADDRESS: str | None = None
    PAGE_CONTENT_USERNAME: str | None = None
    PAGE_CONTENT_PASSWORD: str | None = None
    PAGE_CONTENT_DATABASE: str | None = None

    # LLM gateway (app/utils/ai_client.py)
    AI_X_API_KEY: str | None = None

    # Application configuration
    DEBUG: bool = True

    # Pagination configuration
    PAGINATIONSIZE: int = 50

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        extra="ignore",
        case_sensitive=False,
    )

    def mariadb(self, table: str | None = None) -> MariadbConfig:
        """Return the MariaDB connection values for one table.

        ``table`` is one of ``MARIADB_TABLES``. Use ``None`` to get the
        default ``MARIADB_*`` values. An empty or missing per-table value
        falls back to the default value.
        """
        if table is None:
            return MariadbConfig(
                address=self.MARIADB_ADDRESS,
                username=self.MARIADB_USERNAME,
                password=self.MARIADB_PASSWORD,
                database=self.MARIADB_DATABASE,
            )

        prefix = MARIADB_TABLES.get(table)
        if prefix is None:
            raise ValueError(f"Unknown MariaDB table: {table}")

        def pick(name: str, default: str | None) -> str | None:
            value = getattr(self, f"{prefix}_{name}", None)
            return value if value not in (None, "") else default

        return MariadbConfig(
            address=pick("ADDRESS", self.MARIADB_ADDRESS),
            username=pick("USERNAME", self.MARIADB_USERNAME),
            password=pick("PASSWORD", self.MARIADB_PASSWORD),
            database=pick("DATABASE", self.MARIADB_DATABASE),
        )


settings = Settings()
