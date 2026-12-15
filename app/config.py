import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _first_env(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or str(default)).strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} должен быть целым числом, получено: {raw!r}") from exc


def _float_env(name: str, default: float) -> float:
    raw = (os.getenv(name) or str(default)).strip().replace(",", ".")
    try:
        return float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} должен быть числом, получено: {raw!r}") from exc


def _owner_id() -> int:
    raw = _first_env("ADMIN_ID", "OWNER_ID") or "0"
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"ADMIN_ID/OWNER_ID должен быть целым числом, получено: {raw!r}") from exc


@dataclass(frozen=True)
class Config:
    bot_token: str = (os.getenv("BOT_TOKEN") or "").strip()
    # ADMIN_ID (existing) or OWNER_ID (alias) - the only user who may manage the session.
    admin_id: int = _owner_id()
    db_path: str = (os.getenv("DB_PATH") or "data/giftsniper.db").strip()
    default_threshold: float = _float_env("DEFAULT_THRESHOLD_PERCENT", 15)
    scan_interval: int = _int_env("SCAN_INTERVAL_SECONDS", 60)
    market_interval: int = _int_env("MARKET_SYNC_INTERVAL_SECONDS", 300)
    tg_api_id: int = _int_env("TG_API_ID", 0)
    tg_api_hash: str = (os.getenv("TG_API_HASH") or "").strip()
    tg_phone: str = (os.getenv("TG_PHONE") or "").strip()
    tg_session_path: str = (os.getenv("TG_SESSION_PATH") or "data/telegram_userbot").strip()
    # TG_SESSION_ENCRYPTION_KEY (existing) or SESSION_ENC_KEY (alias): 32 bytes, hex or base64.
    tg_session_encryption_key: str = _first_env("TG_SESSION_ENCRYPTION_KEY", "SESSION_ENC_KEY")
    # Autobuy: buy resale gifts priced strictly below this value (Stars). 0 = disabled.
    floor_threshold: float = _float_env("FLOOR_THRESHOLD", 0)
    # Rolling 24h spending cap in Stars. 0 blocks all live purchases.
    autobuy_daily_limit: float = _float_env("AUTOBUY_DAILY_LIMIT", 1000)
    autobuy_cooldown: int = _int_env("AUTOBUY_COOLDOWN_SECONDS", 60)
    autobuy_max_per_cycle: int = _int_env("AUTOBUY_MAX_PER_CYCLE", 1)


config = Config()
