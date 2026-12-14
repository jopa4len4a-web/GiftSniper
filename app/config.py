import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Config:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    admin_id: int = int(os.getenv("ADMIN_ID", "0"))
    db_path: str = os.getenv("DB_PATH", "data/giftsniper.db")
    default_threshold: float = float(os.getenv("DEFAULT_THRESHOLD_PERCENT", "10"))
    scan_interval: int = int(os.getenv("SCAN_INTERVAL_SECONDS", "60"))

config = Config()
