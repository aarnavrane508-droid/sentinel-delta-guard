"""One settings module. Configuration comes ONLY from environment variables; invalid config
fails fast at startup. Secrets are never logged, echoed or sent to the frontend."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

PROD_URL = "https://api.india.delta.exchange"
TESTNET_URL = "https://cdn-ind.testnet.deltaex.org"
SYMBOLS = {"BTCUSD": "Bitcoin perpetual", "ETHUSD": "Ether perpetual"}


class SettingsError(RuntimeError):
    pass


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    delta_api_key: str = field(repr=False, default="")
    delta_api_secret: str = field(repr=False, default="")
    delta_env: str = "testnet"
    webhook_token: str = field(repr=False, default="")
    webhook_hmac_secret: str = field(repr=False, default="")
    llm_api_key: str = field(repr=False, default="")
    llm_model: str = "claude-opus-5-5"
    db_path: str = "sentinel.db"
    app_env: str = "dev"                 # dev | prod
    auto_execute: bool = False           # webhook auto-sends approved orders to testnet
    history_days: int = 950
    max_order_contracts: int = 500
    cors_origins: tuple[str, ...] = ()
    default_account_id: str = "demo"
    webhook_rate_per_min: int = 30
    data_cache_dir: str = "data/cache"

    @property
    def trade_url(self) -> str:
        return PROD_URL if self.delta_env == "production" else TESTNET_URL

    @property
    def has_keys(self) -> bool:
        return bool(self.delta_api_key and self.delta_api_secret)

    def public_view(self) -> dict[str, object]:
        """Safe to send to the browser: no secrets, only booleans and URLs."""
        return {"order_env": self.delta_env, "order_url": self.trade_url, "market_data_url": PROD_URL,
                "api_key_configured": self.has_keys, "llm_configured": bool(self.llm_api_key),
                "auto_execute": self.auto_execute, "app_env": self.app_env,
                "max_order_contracts": self.max_order_contracts, "webhook_hmac": bool(self.webhook_hmac_secret)}


def load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines). Never overrides variables already set in the environment.
    The file is gitignored and its values are never logged."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def load_settings() -> Settings:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    env = os.getenv("DELTA_ENV", "testnet").strip().lower()
    if env not in ("testnet", "production"):
        raise SettingsError("DELTA_ENV must be 'testnet' or 'production'")
    app_env = os.getenv("APP_ENV", "dev").strip().lower()
    if app_env not in ("dev", "prod"):
        raise SettingsError("APP_ENV must be 'dev' or 'prod'")
    key, sec = os.getenv("DELTA_API_KEY", ""), os.getenv("DELTA_API_SECRET", "")
    if bool(key) != bool(sec):
        raise SettingsError("Set both DELTA_API_KEY and DELTA_API_SECRET, or neither")
    token = os.getenv("WEBHOOK_TOKEN", "")
    if app_env == "prod" and len(token) < 24:
        raise SettingsError("In prod, WEBHOOK_TOKEN must be set to a random value of 24+ characters")
    if not token:
        token = secrets.token_urlsafe(24)   # dev: random per process, shown only as a path in the local UI
    if env == "production" and not _bool("ALLOW_PRODUCTION_ORDERS", False):
        raise SettingsError("DELTA_ENV=production requires ALLOW_PRODUCTION_ORDERS=1 (real money)")
    try:
        max_c = int(os.getenv("MAX_ORDER_CONTRACTS", "500"))
        days = int(os.getenv("HISTORY_DAYS", "950"))
        rate = int(os.getenv("WEBHOOK_RATE_PER_MIN", "30"))
    except ValueError as e:
        raise SettingsError(f"numeric setting invalid: {e}") from e
    if not 1 <= max_c <= 5000 or not 120 <= days <= 2000:
        raise SettingsError("MAX_ORDER_CONTRACTS must be 1..5000 and HISTORY_DAYS 120..2000")
    origins = tuple(o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip())
    root = Path(__file__).resolve().parent.parent
    return Settings(
        delta_api_key=key, delta_api_secret=sec, delta_env=env, webhook_token=token,
        webhook_hmac_secret=os.getenv("WEBHOOK_HMAC_SECRET", ""), llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "claude-opus-5-5"),
        db_path=os.getenv("SENTINEL_DB", str(root / "sentinel.db")), app_env=app_env,
        auto_execute=_bool("AUTO_EXECUTE", False), history_days=days, max_order_contracts=max_c,
        cors_origins=origins, webhook_rate_per_min=rate, data_cache_dir=os.getenv("DATA_CACHE_DIR", str(root / "data" / "cache")),
    )
