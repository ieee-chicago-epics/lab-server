from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from environment variables or a local .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # Discord or Slack webhook for station alerts. Without it, alerts are only logged.
    alert_webhook_url: str | None = None


settings = Settings()
