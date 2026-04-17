import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    db_path: str
    session_path: str
    min_delay_seconds: int
    max_delay_seconds: int
    rate_limit_per_minute: int
    context_window_size: int


def load_config() -> Config:
    load_dotenv()

    api_id_raw = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")

    if not api_id_raw:
        raise ValueError("TG_API_ID is required (get it from my.telegram.org)")
    if not api_hash:
        raise ValueError("TG_API_HASH is required (get it from my.telegram.org)")

    return Config(
        api_id=int(api_id_raw),
        api_hash=api_hash,
        db_path=os.environ.get("DB_PATH", "./state.db"),
        session_path=os.environ.get("SESSION_PATH", "./session"),
        min_delay_seconds=int(os.environ.get("MIN_DELAY_SECONDS", "2")),
        max_delay_seconds=int(os.environ.get("MAX_DELAY_SECONDS", "5")),
        rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30")),
        context_window_size=int(os.environ.get("CONTEXT_WINDOW_SIZE", "30")),
    )
