from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives next to this package: app/.env
BASE_DIR = Path(__file__).resolve().parent.parent  # .../app

load_dotenv(str(BASE_DIR / ".env"), encoding="utf-8")

class Settings(BaseSettings):
    # Neo4j configuration
    NEO4J_ADDRESS: str | None = None
    NEO4J_USERNAME: str | None = None
    NEO4J_PASSWORD: str | None = None

    # MariaDB configuration
    MARIADB_ADDRESS: str | None = None
    MARIADB_USERNAME: str | None = None
    MARIADB_PASSWORD: str | None = None
    MARIADB_DATABASE: str = "myDataBase"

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


settings = Settings()