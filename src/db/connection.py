"""SQLite connection handling. No server, no password, no .env: one file that is created on first run."""
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from src.db.config import DBConfig, load_db_config
from src.db.schema import ALTER_COLUMNS, POST_MIGRATION_INDEXES, SCHEMA_STATEMENTS, SCHEMA_VERSION


@dataclass
class ConnectionStatus:
    ok: bool
    message: str
    hint: str = ""
    error_code: int | None = None
    database_ready: bool = False
    path: str = ""


def _dict_factory(cursor, row):
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


def get_connection(config: DBConfig | None = None, create: bool = False) -> sqlite3.Connection:
    """Open a connection whose rows are dicts and whose foreign keys (cascade deletes) are enforced.

    The file is only ever created by initialize_database() (create=True). Any other caller finds it
    missing and gets a clear error, instead of silently creating an empty, table-less database.
    """
    cfg = config or load_db_config()
    if create:
        cfg.path.parent.mkdir(parents=True, exist_ok=True)
    elif not cfg.path.exists():
        raise sqlite3.OperationalError(f"unable to open database file: {cfg.path} does not exist yet")
    conn = sqlite3.connect(str(cfg.path), timeout=15)
    conn.row_factory = _dict_factory
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db_cursor(commit: bool = False, config: DBConfig | None = None):
    """Yield (connection, cursor). Commits on success when commit=True, always rolls back on error."""
    conn = get_connection(config)
    cur = conn.cursor()
    try:
        yield conn, cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def _explain(exc: Exception, path: Path) -> tuple[str, str]:
    text = str(exc).lower()
    if isinstance(exc, PermissionError) or "readonly" in text or "read-only" in text or "permission" in text:
        return (
            f"The app cannot write to its database file: {path}",
            "Move the project to a normal folder you own (for example Documents), or close any program that "
            "has the file open, then press Retry.",
        )
    if "unable to open" in text:
        return (
            f"The database file could not be opened: {path}",
            "Check that the folder exists and is not on a protected or read-only drive, then press Retry.",
        )
    if "locked" in text:
        return (
            "The database is busy.",
            "Another copy of the app may be running. Close it and press Retry.",
        )
    if "malformed" in text or "not a database" in text or "corrupt" in text:
        return (
            f"The database file looks damaged: {path}",
            "Rename or move that file so the app can create a fresh one, then restore your data from a JSON backup.",
        )
    return (f"Could not open the local database: {exc}", "Press Retry. If it keeps failing, check the file location.")


def _backfill_snapshot_rollups(conn: sqlite3.Connection) -> None:
    """Populate summary_stats_json rollup fields once for existing snapshots so list_imports() stays instant."""
    import json as _json

    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT s.snapshot_id, s.import_id, s.summary_stats_json
        FROM analysis_snapshots s
        WHERE json_extract(s.summary_stats_json, '$.sales_row_count') IS NULL
        """
    ).fetchall()
    if not rows:
        return

    for row in rows:
        imp_id = row["import_id"]
        sr = cur.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(revenue), 0) AS rev, COALESCE(SUM(profit), 0) AS prof "
            "FROM sales_records WHERE import_id = ?",
            (imp_id,),
        ).fetchone()
        cr = cur.execute(
            "SELECT COUNT(*) AS c FROM customer_reviews WHERE import_id = ?",
            (imp_id,),
        ).fetchone()
        try:
            stats = _json.loads(row["summary_stats_json"]) if row["summary_stats_json"] else {}
        except Exception:
            stats = {}
        if not isinstance(stats, dict):
            stats = {}
        stats["sales_row_count"] = int(sr["c"]) if sr else 0
        stats["total_revenue"] = float(sr["rev"]) if sr else 0.0
        stats["total_profit"] = float(sr["prof"]) if sr else 0.0
        stats["review_row_count"] = int(cr["c"]) if cr else 0
        cur.execute(
            "UPDATE analysis_snapshots SET summary_stats_json = ? WHERE snapshot_id = ?",
            (_json.dumps(stats, ensure_ascii=False), row["snapshot_id"]),
        )


def _apply_safe_migrations(conn: sqlite3.Connection) -> None:
    """Safely upgrade existing tables with new v2 columns, indexes, and business_id backfills."""
    cur = conn.cursor()
    for table_name, columns in ALTER_COLUMNS.items():
        existing = {r["name"] for r in cur.execute(f"PRAGMA table_info({table_name})").fetchall()}
        for col_name, col_def in columns:
            if col_name not in existing:
                cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")

    for idx_sql in POST_MIGRATION_INDEXES:
        cur.execute(idx_sql)

    if cur.execute("SELECT 1 FROM sales_records WHERE business_id IS NULL LIMIT 1").fetchone():
        cur.execute(
            """
            UPDATE sales_records
            SET business_id = (
                SELECT di.business_id FROM data_imports di WHERE di.import_id = sales_records.import_id
            )
            WHERE business_id IS NULL
            """
        )

    if cur.execute("SELECT 1 FROM customer_reviews WHERE business_id IS NULL LIMIT 1").fetchone():
        cur.execute(
            """
            UPDATE customer_reviews
            SET business_id = (
                SELECT di.business_id FROM data_imports di WHERE di.import_id = customer_reviews.import_id
            )
            WHERE business_id IS NULL
            """
        )


def initialize_database(config: DBConfig | None = None) -> ConnectionStatus:
    """Create the file and all tables when missing. Safe to call on every start."""
    cfg = config or load_db_config()
    try:
        conn = get_connection(cfg, create=True)
        try:
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)
            _apply_safe_migrations(conn)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            _backfill_snapshot_rollups(conn)
            conn.commit()
            conn.execute("SELECT COUNT(*) FROM users").fetchone()
        finally:
            conn.close()
        return ConnectionStatus(
            ok=True,
            message="Local database is ready.",
            database_ready=True,
            path=str(cfg.path),
        )
    except (sqlite3.Error, OSError) as exc:
        message, hint = _explain(exc, cfg.path)
        return ConnectionStatus(ok=False, message=message, hint=hint, path=str(cfg.path))


def test_connection(config: DBConfig | None = None, auto_init: bool = False) -> ConnectionStatus:
    return initialize_database(config)


def database_file_bytes(config: DBConfig | None = None) -> bytes:
    """A consistent copy of the whole database file (safe even while the app is using it)."""
    cfg = config or load_db_config()
    src = get_connection(cfg)
    fd, tmp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dest = sqlite3.connect(tmp_name)
        try:
            src.backup(dest)
        finally:
            dest.close()
        return Path(tmp_name).read_bytes()
    finally:
        src.close()
        try:
            os.remove(tmp_name)
        except OSError:
            pass
