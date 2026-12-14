"""Local SQLite database package for Smart E-Commerce Insights (no server, no setup)."""
from src.db.config import DBConfig, load_db_config
from src.db.connection import get_connection, initialize_database, test_connection

__all__ = [
    "DBConfig",
    "load_db_config",
    "get_connection",
    "initialize_database",
    "test_connection",
]
