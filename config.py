from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    database_path: str = "./data/context_engine.db"
    audit_hmac_key: str = "development-only-change-me"
    dev_auth_mode: bool = True

    jwt_issuer: str = ""
    jwt_audience: str = "engineering-intelligence-platform"
    jwt_jwks_url: str = ""

    gitlab_base_url: str = ""
    gitlab_token: str = ""
    gitlab_webhook_signing_token: str = ""
    gitlab_webhook_secret_token: str = ""

    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    confluence_base_url: str = ""

    servicenow_base_url: str = ""
    servicenow_token: str = ""
    servicenow_username: str = ""
    servicenow_password: str = ""

    model_external_max_classification: str = "CONFIDENTIAL"
    webhook_max_age_seconds: int = 300

    # Repository scanner authentication. Production should supply these through a
    # managed secret store, not an environment file checked into source control.
    scanner_hmac_keys_json: str = '{"development":"development-scanner-key"}'
    scanner_max_bundle_bytes: int = 50_000_000
    scanner_max_chunks: int = 200_000
    scanner_max_clock_skew_seconds: int = 300
    auto_queue_remote_enrichment: bool = True
    scanner_require_registered_repository: bool = False
    repository_policy_json: str = "{}"
    remote_source_acl_mode: str = "repository"

    # Organisational-memory consolidation. The central worker can run on a timer,
    # but also triggers early when enough new observations or contradictions arrive.
    memory_consolidation_interval_hours: int = 24
    memory_consolidation_min_pending_observations: int = 25
    memory_consolidation_window_days: int = 30
    memory_stale_after_days: int = 180
    memory_quick_reference_limit: int = 10

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def ensure_directories(self) -> None:
        Path(self.database_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
