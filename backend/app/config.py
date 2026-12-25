"""Central configuration, loaded from environment variables (or a .env file).

Every knob that affects cost, safety or pacing lives here so it can be tuned
without touching code. In production, `validate_for_production()` refuses to
start with unsafe defaults.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
REPO_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- runtime -----------------------------------------------------------
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    log_json: bool = False  # one JSON object per line, for log aggregators
    database_path: Path = BASE_DIR / "data" / "sandbox.db"
    frontend_dir: Path = REPO_DIR / "frontend"
    books_dir: Path = BASE_DIR / "data" / "books"
    recipes_path: Path = BASE_DIR / "data" / "recipes.json"

    # --- simulation pacing -------------------------------------------------
    tick_seconds: float = 1.0  # real seconds between ticks
    day_length_ticks: int = Field(default=86_400, ge=60)  # 86400 one-second ticks = one real day per in-world day
    realtime: bool = True  # keep the world clock locked to the wall clock in world_timezone
    world_timezone: str = "America/Toronto"
    site_name: str = "The Clearing"  # placeholder; the one place the public name lives
    world_width: int = 128
    world_height: int = 96
    world_seed: int = 1405
    snapshot_every_ticks: int = 120
    max_lifespan_days: int = 60  # old age; keeps generations turning over

    # --- brain / LLM -------------------------------------------------------
    brain_provider: Literal["anthropic", "instinct"] = "instinct"
    anthropic_api_key: str | None = None
    brain_model: str = "claude-haiku-5-5"
    brain_effort: Literal["low", "medium", "high"] = "low"
    brain_max_tokens: int = 2000
    think_cooldown_ticks: int = 8  # minimum ticks between two thoughts
    max_thoughts_per_day: int = 500  # model calls per creature per day (world_timezone), spread over its waking hours
    reflect_importance_threshold: int = 200  # sum of importance before a daytime reflection
    # The nightly diary runs once per in-world night on a stronger model.
    diary_model: str = "claude-sonnet-5-6"
    diary_effort: Literal["low", "medium", "high"] = "medium"
    diary_max_tokens: int = 6000
    price_diary_input_per_mtok: float = 2.00
    price_diary_output_per_mtok: float = 10.00
    # USD per million tokens, used for the spend cap (keep in sync with pricing page)
    price_input_per_mtok: float = 0.10
    price_output_per_mtok: float = 0.50
    # Hard spend caps. When hit, the creature falls back to "instinct" (no LLM).
    daily_budget_usd_global: float = 2.00
    daily_budget_usd_per_creature: float = 1.00

    # --- knowledge limits --------------------------------------------------
    searches_per_day: int = 5
    search_mode: Literal["oracle", "web"] = "oracle"
    book_borrows_per_day: int = 2

    # --- research log ------------------------------------------------------
    run_label: str = "live"  # names this run in the exported data
    sample_every_ticks: int = 60  # how often body and position are sampled

    # --- viewers -------------------------------------------
    eye_spike_threshold: int = 5  # viewer jump within a minute that summons the Eye
    max_ws_connections: int = 2000
    max_ws_per_ip: int = 5

    # --- security ----------------------------------------------------------
    admin_token: str = Field(default="dev-admin-token-change-me-please-0000000000")
    # NoDecode: take "a,b" from the environment as it is, instead of expecting JSON
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1", "testserver"]
    cors_origins: Annotated[list[str], NoDecode] = []
    trust_proxy_headers: bool = False  # only true behind a proxy you control
    rate_limit_per_minute: int = 120
    max_body_bytes: int = 16_384

    # --- payments (placeholder) -------------------------------------------
    payment_provider: Literal["dev", "disabled"] = "dev"
    payments_webhook_secret: str = "dev-webhook-secret-change-me-000000000000"
    public_base_url: str = "http://localhost:8000"

    @field_validator("allowed_hosts", "cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                return json.loads(v)
            return [p.strip() for p in v.split(",") if p.strip()]
        return v

    @field_validator("world_timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        ZoneInfo(v)  # raises if the name is wrong, so a typo fails at startup
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def validate_for_production(self) -> None:
        """Fail fast on insecure configuration instead of serving it."""
        if not self.is_production:
            return
        problems: list[str] = []
        if self.admin_token.startswith("dev-") or len(self.admin_token) < 32:
            problems.append("ADMIN_TOKEN must be a random string of 32+ chars")
        if self.payments_webhook_secret.startswith("dev-") or len(self.payments_webhook_secret) < 32:
            problems.append("PAYMENTS_WEBHOOK_SECRET must be a random string of 32+ chars")
        if self.payment_provider == "dev":
            problems.append("PAYMENT_PROVIDER=dev auto-approves payments; use 'disabled' until a real provider exists")
        if "*" in self.allowed_hosts:
            problems.append("ALLOWED_HOSTS must not contain '*'")
        if self.brain_provider == "anthropic" and not self.anthropic_api_key:
            problems.append("ANTHROPIC_API_KEY is required when BRAIN_PROVIDER=anthropic")
        if problems:
            raise RuntimeError("Refusing to start in production:\n - " + "\n - ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
