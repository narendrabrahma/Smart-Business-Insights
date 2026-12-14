"""Where the local database file lives.

Everything is stored in ONE file (data/smart_insights.db) inside the project folder.
Set the SMART_INSIGHTS_DB environment variable to keep it somewhere else.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "smart_insights.db"


@dataclass
class DBConfig:
    path: Path = field(default_factory=lambda: DEFAULT_DB_PATH)

    def __post_init__(self):
        self.path = Path(self.path)


def load_db_config() -> DBConfig:
    override = os.environ.get("SMART_INSIGHTS_DB", "").strip()
    return DBConfig(path=Path(override).expanduser() if override else DEFAULT_DB_PATH)
