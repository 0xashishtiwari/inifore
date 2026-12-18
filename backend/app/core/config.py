"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings.

    Values are read from the process environment and, if present, a
    local ``.env`` file (see ``.env.example``). Defaults match the
    example so the application runs out of the box.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Inifore"
    app_version: str = "0.1.0"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_format: str = "json"

    # --- Auth / JWT -------------------------------------------------------
    # AUTH_SECRET_KEY signs access tokens; the default is a local-dev
    # placeholder ONLY — always override it via .env in real deployments.
    auth_secret_key: str = "dev-only-change-me-secret-0123456789abcdef"
    auth_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30

    # --- Database -------------------------------------------------------
    # Either set DATABASE_URL directly, or leave it empty and the URL is
    # built from the POSTGRES_* parts below (which also feed Docker
    # Compose). The defaults are local-development values only; override
    # every one of them via .env in any real deployment.
    database_url: str | None = None
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "app_user"
    postgres_password: str = "app_password"
    postgres_db: str = "universal_api"

    # --- Redis / Celery ---------------------------------------------------
    # Explicit REDIS_URL / CELERY_*_URL values win; otherwise URLs are
    # built from REDIS_HOST/REDIS_PORT/REDIS_DB (REDIS_PORT also feeds the
    # Docker Compose port mapping). Defaults are local-dev values only.
    redis_url: str | None = None
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None
    celery_task_track_started: bool = True
    celery_timezone: str = "UTC"

    # --- GitHub App -------------------------------------------------------
    # All values are optional at settings level so the rest of the app
    # runs without GitHub configured; GitHub operations validate their
    # requirements explicitly (see app.services.github_auth_service).
    # Secrets stay server-side: the client secret is a SecretStr (never
    # printed in reprs/logs) and only the private key *path* is configured
    # here — the key material itself is read from that local file at use.
    github_app_id: int | None = None
    github_app_client_id: str | None = None
    github_app_client_secret: SecretStr | None = None
    github_app_slug: str | None = None
    github_private_key_path: Path | None = None
    github_api_base_url: str = "https://api.github.com"
    github_install_state_ttl_minutes: int = 10
    # Base used to build clone URLs from validated owner/repo segments
    # (never from user input); defaults to github.com.
    github_web_base_url: str = "https://github.com"

    # --- Repository import / cloning ------------------------------------
    # Managed workspaces live under this root (one uuid-named directory
    # per import). Relative paths resolve against the working directory.
    repository_imports_root: Path = Path("data/repository_imports")
    # Per-git-command timeout for clone/fetch/checkout operations.
    repository_clone_timeout_seconds: int = 120
    # Post-checkout source limits (defense against oversized imports):
    # 500 MiB / 100k files by default.
    repository_import_max_size_bytes: int = 500 * 1024 * 1024
    repository_import_max_files: int = 100_000
    # Celery-level retries for transient import failures.
    repository_import_max_retries: int = 2

    # --- Repository scanning ---------------------------------------------
    # Static-analysis limits for imported workspaces (defense against
    # oversized/hostile repositories).  Excluded directory names may be
    # extended (comma-separated) without code changes.
    repository_scan_max_file_size_bytes: int = 1_000_000
    repository_scan_max_files: int = 10_000
    repository_scan_max_total_size_bytes: int = 100 * 1024 * 1024
    repository_scan_timeout_seconds: float = 120.0
    repository_scan_max_retries: int = 2
    repository_scan_excluded_dirs: str = ""
    # Comma-separated hostnames owned by the scanned applications
    # (e.g. "app.example.com"). Absolute URLs on these hosts classify
    # as INTERNAL_API instead of third-party.
    first_party_domains: str = ""

    # --- Monitoring agent (Gemini) -----------------------------------------
    # The monitoring agent takes the scanner's consolidated integration
    # records, filters them down to genuine third-party APIs worth
    # watching, and (when a key is configured) asks Gemini to confirm
    # the verdict + explain it.  Without a key the agent runs purely
    # deterministic rules, so scanning/monitoring approval still works.
    # The key is a SecretStr: never printed, never sent anywhere except
    # the Gemini API endpoint, and never exposed to the frontend.
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = 30.0
    # Cap on integrations sent to the LLM per analysis (cost/latency).
    monitoring_agent_max_candidates: int = 25
    # Optional in-pipeline AI reclassification of scanner finding groups
    # (validated downgrades only; deterministic fallback when off).
    scanner_ai_classification_enabled: bool = False

    # --- API monitoring ------------------------------------------------------
    # Approved APIs are re-checked on this interval by Celery beat.
    monitoring_interval_hours: float = 24.0
    # Per-source fetch limits (SSRF/size/timeout defense in depth).
    monitoring_fetch_timeout_seconds: float = 20.0
    monitoring_max_source_bytes: int = 5 * 1024 * 1024
    monitoring_user_agent: str = "inifore-api-monitor/0.1"
    # When a breaking change is detected, automatically open a pull
    # request on the user's repository (requires the GitHub App to have
    # Contents + Pull requests write permissions).  Set to false to
    # only record changes and let users click "Create PR" themselves.
    monitoring_auto_create_pr: bool = True

    # --- Contract discovery (Phase 1) ----------------------------------------
    # Max candidate URLs probed per discovery run, and the largest
    # canonical contract stored verbatim (larger contracts keep only
    # hash + fingerprint).
    contract_max_candidates: int = 12
    contract_max_snapshot_bytes: int = 5 * 1024 * 1024

    @property
    def github_app_configured(self) -> bool:
        """True only when every GitHub App setting is present."""
        return all(
            value is not None and value != ""
            for value in (
                self.github_app_id,
                self.github_app_client_id,
                self.github_app_client_secret,
                self.github_app_slug,
                self.github_private_key_path,
            )
        )

    @field_validator(
        "database_url",
        "redis_url",
        "celery_broker_url",
        "celery_result_backend",
        "github_app_id",
        "github_app_client_id",
        "github_app_client_secret",
        "github_app_slug",
        "github_private_key_path",
        "gemini_api_key",
        mode="before",
    )
    @classmethod
    def _empty_url_is_unset(cls, value: object) -> object:
        """Treat an empty *_URL (as in .env.example) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def resolved_database_url(self) -> str:
        """Return the SQLAlchemy URL to use.

        An explicit ``DATABASE_URL`` wins; a bare ``postgresql://`` URL
        is upgraded to the ``postgresql+psycopg://`` driver form.
        Otherwise the URL is composed (with URL-escaped credentials)
        from the ``POSTGRES_*`` settings.
        """
        if self.database_url:
            url = self.database_url
            if url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://") :]
            elif url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://") :]
            return url
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password, safe="")
        db = quote(self.postgres_db, safe="")
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{db}"
        )

    @property
    def resolved_redis_url(self) -> str:
        """Return the Redis URL: explicit REDIS_URL or composed parts."""
        if self.redis_url:
            return self.redis_url
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @property
    def resolved_celery_broker_url(self) -> str:
        """Return the Celery broker URL (defaults to the Redis URL)."""
        return self.celery_broker_url or self.resolved_redis_url

    @property
    def resolved_celery_result_backend(self) -> str:
        """Return the Celery result-backend URL (defaults to Redis)."""
        return self.celery_result_backend or self.resolved_redis_url

    @field_validator("auth_secret_key", mode="after")
    @classmethod
    def _secret_key_must_not_be_empty(cls, value: str) -> str:
        """Reject a blank signing secret (fail closed, never sign weakly)."""
        if not value or not value.strip():
            raise ValueError("AUTH_SECRET_KEY must not be empty")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        """Accept log levels case-insensitively (e.g. ``info``)."""
        if isinstance(value, str):
            return value.upper()
        return value

    @field_validator("log_format", mode="before")
    @classmethod
    def _lower_log_format(cls, value: object) -> object:
        """Accept log formats case-insensitively (e.g. ``JSON``)."""
        if isinstance(value, str):
            return value.lower()
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings (single instance)."""
    return Settings()
