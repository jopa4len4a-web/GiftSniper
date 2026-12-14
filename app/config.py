import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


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


@dataclass(frozen=True)
class Config:
    bot_token: str = (os.getenv("BOT_TOKEN") or "").strip()
    admin_id: int = _int_env("ADMIN_ID", 0)
    db_path: str = (os.getenv("DB_PATH") or "data/giftsniper.db").strip()
    default_threshold: float = _float_env("DEFAULT_THRESHOLD_PERCENT", 10)
    scan_interval: int = _int_env("SCAN_INTERVAL_SECONDS", 60)
    market_interval: int = _int_env("MARKET_SYNC_INTERVAL_SECONDS", 300)
    tg_api_id: int = _int_env("TG_API_ID", 0)
    tg_api_hash: str = (os.getenv("TG_API_HASH") or "").strip()
    tg_session_path: str = (os.getenv("TG_SESSION_PATH") or "data/telegram_userbot").strip()
    tg_session_encryption_key: str = (os.getenv("TG_SESSION_ENCRYPTION_KEY") or "").strip()


config = Config()
