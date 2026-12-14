"""Local backup & integrity-verified, safety-backed restore for Smart Business Insights."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from src.db.config import DBConfig, load_db_config
from src.db.connection import database_file_bytes, db_cursor, initialize_database
from src.db.repository import (
    _business_id,
    _now_text,
    _parse_json_field,
    _require_pin,
    _to_json_str,
    export_all_business_data,
    log_activity,
    restore_business_data,
)

REQUIRED_TABLES = {"users", "business_profile", "data_imports", "sales_records"}


def _backups_dir(config: DBConfig | None = None) -> Path:
    cfg = config or load_db_config()
    folder = cfg.path.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _log_backup(
    cur,
    business_id: int | None,
    backup_kind: str,
    file_name: str,
    checksum: str,
    size_bytes: int,
    summary: dict,
) -> None:
    cur.execute(
        """
        INSERT INTO backup_history (business_id, backup_kind, file_name, checksum_sha256, size_bytes, summary_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (business_id, backup_kind, file_name, checksum, int(size_bytes), _to_json_str(summary), _now_text()),
    )


def list_local_backups(config: DBConfig | None = None) -> list[dict]:
    """List saved backup files inside data/backups/ alongside backup_history metadata."""
    folder = _backups_dir(config)
    files = []
    for path in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file() or path.suffix.lower() not in (".db", ".json"):
            continue
        stat = path.stat()
        files.append({
            "file_name": path.name,
            "path": str(path),
            "kind": "SQLite DB" if path.suffix.lower() == ".db" else "JSON",
            "size_bytes": int(stat.st_size),
            "created_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return files


def list_backup_history(limit: int = 50, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        rows = cur.execute(
            "SELECT * FROM backup_history WHERE business_id = ? OR business_id IS NULL ORDER BY backup_id DESC LIMIT ?",
            (bid, int(limit)),
        ).fetchall()
        for r in rows:
            r["summary_json"] = _parse_json_field(r.get("summary_json"), {})
        return rows


def create_verified_json_backup(save_to_folder: bool = True, config: DBConfig | None = None) -> dict:
    """Export current account's business data with a SHA-256 integrity envelope."""
    payload = export_all_business_data(config=config)
    # Attach datasets, products, customers, expenses so complete workspace state is preserved cleanly
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        payload["datasets"] = cur.execute("SELECT * FROM datasets WHERE business_id = ?", (bid,)).fetchall()
        payload["products"] = cur.execute("SELECT * FROM products WHERE business_id = ?", (bid,)).fetchall()
        payload["customers"] = cur.execute("SELECT * FROM customers WHERE business_id = ?", (bid,)).fetchall()
        payload["expenses"] = cur.execute("SELECT * FROM expenses WHERE business_id = ?", (bid,)).fetchall()

    body_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    checksum = hashlib.sha256(body_bytes).hexdigest()
    envelope = {
        "integrity_sha256": checksum,
        "backup_version": 2,
        "created_at": _now_text(),
        "payload": payload,
    }
    raw_bytes = json.dumps(envelope, indent=2, ensure_ascii=False, default=str).encode("utf-8")
    fname = f"sbi_business_backup_{datetime.now():%Y%m%d_%H%M%S}.json"
    saved_path = None
    if save_to_folder:
        target = _backups_dir(config) / fname
        target.write_bytes(raw_bytes)
        saved_path = str(target)

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        summary = {
            "imports": len(payload.get("data_imports", [])),
            "sales_records": len(payload.get("sales_records", [])),
            "datasets": len(payload.get("datasets", [])),
            "expenses": len(payload.get("expenses", [])),
        }
        _log_backup(cur, bid, "json_export", fname, checksum, len(raw_bytes), summary)
        log_activity(cur, bid, "backup", f"Created verified JSON backup '{fname}'", summary)

    return {
        "file_name": fname,
        "bytes": raw_bytes,
        "checksum": checksum,
        "size_bytes": len(raw_bytes),
        "path": saved_path,
        "created_at": envelope["created_at"],
    }


def create_database_snapshot(prefix: str = "sbi_db_backup", kind: str = "db_snapshot", config: DBConfig | None = None) -> dict:
    """Create a hot SQLite backup copy in data/backups/ with SHA-256 verification."""
    raw_bytes = database_file_bytes(config=config)
    checksum = hashlib.sha256(raw_bytes).hexdigest()
    fname = f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.db"
    target = _backups_dir(config) / fname
    target.write_bytes(raw_bytes)

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        summary = {"size_mb": round(len(raw_bytes) / 1_048_576, 2)}
        _log_backup(cur, bid, kind, fname, checksum, len(raw_bytes), summary)
        if kind != "pre_restore_safety":
            log_activity(cur, bid, "backup", f"Created local SQLite snapshot '{fname}'", summary)

    return {
        "file_name": fname,
        "bytes": raw_bytes,
        "checksum": checksum,
        "size_bytes": len(raw_bytes),
        "path": str(target),
        "created_at": _now_text(),
    }


def verify_json_backup(raw_bytes: bytes) -> tuple[dict, dict]:
    """Validate JSON backup format and SHA-256 envelope checksum. Returns (payload, info)."""
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Backup file is not valid JSON: {exc}")

    if not isinstance(parsed, dict):
        raise ValueError("Invalid backup structure.")

    if "payload" in parsed and "integrity_sha256" in parsed:
        payload = parsed["payload"]
        expected = str(parsed["integrity_sha256"])
        actual = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
        if actual != expected:
            raise ValueError("Backup integrity check failed: file contents do not match SHA-256 checksum.")
        verified = True
    elif "business_profile" in parsed:
        payload = parsed
        verified = False
    else:
        raise ValueError("Unrecognized Smart Business Insights JSON backup format.")

    if not isinstance(payload, dict) or "business_profile" not in payload:
        raise ValueError("Backup is missing business profile metadata.")

    info = {
        "checksum_verified": verified,
        "backup_version": parsed.get("backup_version", payload.get("backup_version", 1)),
        "exported_at": payload.get("exported_at") or parsed.get("created_at") or "Unknown",
        "imports": len(payload.get("data_imports", [])),
        "sales_records": len(payload.get("sales_records", [])),
        "customer_reviews": len(payload.get("customer_reviews", [])),
        "datasets": len(payload.get("datasets", [])),
        "expenses": len(payload.get("expenses", [])),
    }
    return payload, info


def verify_sqlite_backup(raw_bytes: bytes) -> dict:
    """Validate that uploaded bytes form a healthy SQLite DB with Smart Business Insights tables."""
    if len(raw_bytes) < 100 or not raw_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("File is not a valid SQLite database backup.")
    fd, tmp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp_name).write_bytes(raw_bytes)
        conn = sqlite3.connect(tmp_name)
        try:
            chk = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if str(chk).lower() != "ok":
                raise ValueError(f"Database integrity check failed: {chk}")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            missing = REQUIRED_TABLES - tables
            if missing:
                raise ValueError(f"Database backup is missing core tables: {', '.join(sorted(missing))}")
            users_cnt = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
            imports_cnt = int(conn.execute("SELECT COUNT(*) FROM data_imports WHERE deleted_at IS NULL").fetchone()[0])
            sales_cnt = int(conn.execute("SELECT COUNT(*) FROM sales_records").fetchone()[0])
        finally:
            conn.close()
        return {
            "integrity": "ok",
            "users": users_cnt,
            "imports": imports_cnt,
            "sales_records": sales_cnt,
            "checksum": hashlib.sha256(raw_bytes).hexdigest(),
        }
    finally:
        try:
            os.remove(tmp_name)
        except OSError:
            pass


def restore_json_with_safety(
    raw_bytes: bytes,
    pin: str,
    *,
    replace_existing: bool = True,
    config: DBConfig | None = None,
) -> dict:
    """Verify backup integrity, take an automatic safety backup first, and restore cleanly."""
    _require_pin(pin)
    payload, info = verify_json_backup(raw_bytes)
    safety = create_database_snapshot(prefix="safety_pre_restore", kind="pre_restore_safety", config=config)

    try:
        res = restore_business_data(payload, replace_existing=replace_existing, pin=pin, config=config)
        # Restore extended tables (datasets, products, customers, expenses) cleanly if present
        with db_cursor(commit=True, config=config) as (_, cur):
            bid = _business_id(cur)
            for ds in payload.get("datasets", []):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO datasets (
                        business_id, name, description, dataset_type, period_preset,
                        start_date, end_date, status, created_at, updated_at, archived_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid, ds.get("name"), ds.get("description"), ds.get("dataset_type", "sales"),
                        ds.get("period_preset", "custom"), ds.get("start_date"), ds.get("end_date"),
                        ds.get("status", "active"), ds.get("created_at") or _now_text(),
                        ds.get("updated_at") or _now_text(), ds.get("archived_at"),
                    ),
                )
            for pr in payload.get("products", []):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO products (
                        business_id, sku, name, category, current_price, unit_cost, notes, status, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid, pr.get("sku"), pr.get("name"), pr.get("category"),
                        pr.get("current_price", 0), pr.get("unit_cost"), pr.get("notes"),
                        pr.get("status", "active"), pr.get("created_at") or _now_text(),
                        pr.get("updated_at") or _now_text(),
                    ),
                )
            for cu in payload.get("customers", []):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO customers (
                        business_id, customer_code, name, phone, email, region, notes, status, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid, cu.get("customer_code"), cu.get("name"), cu.get("phone"),
                        cu.get("email"), cu.get("region"), cu.get("notes"),
                        cu.get("status", "active"), cu.get("created_at") or _now_text(),
                        cu.get("updated_at") or _now_text(),
                    ),
                )
            for ex in payload.get("expenses", []):
                cur.execute(
                    """
                    INSERT INTO expenses (
                        business_id, expense_date, category, title, amount, payment_method, notes, status, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid, ex.get("expense_date"), ex.get("category", "Other"),
                        ex.get("title", "Expense"), ex.get("amount", 0), ex.get("payment_method"),
                        ex.get("notes"), ex.get("status", "active"),
                        ex.get("created_at") or _now_text(), ex.get("updated_at") or _now_text(),
                    ),
                )
            _log_backup(cur, bid, "restore", safety["file_name"], safety["checksum"], len(raw_bytes), res)
            log_activity(cur, bid, "backup", f"Restored JSON backup ({res['imports']} dataset(s)) with safety backup '{safety['file_name']}'")
        return {**res, "safety_backup": safety["file_name"], "info": info}
    except Exception:
        # Automatic recovery from pre-restore SQLite safety snapshot if JSON restore fails mid-way
        cfg = config or load_db_config()
        shutil.copy2(safety["path"], cfg.path)
        raise


def restore_sqlite_with_safety(raw_bytes: bytes, pin: str, config: DBConfig | None = None) -> dict:
    """Verify full SQLite backup, save pre-restore safety snapshot, replace safely with automatic rollback."""
    _require_pin(pin)
    info = verify_sqlite_backup(raw_bytes)
    safety = create_database_snapshot(prefix="safety_pre_restore", kind="pre_restore_safety", config=config)
    cfg = config or load_db_config()

    fd, tmp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp_name).write_bytes(raw_bytes)
        shutil.copy2(tmp_name, cfg.path)
        status = initialize_database(cfg)
        if not status.ok:
            raise RuntimeError(status.message)
        return {"restored": True, "safety_backup": safety["file_name"], **info}
    except Exception:
        shutil.copy2(safety["path"], cfg.path)
        raise
    finally:
        try:
            os.remove(tmp_name)
        except OSError:
            pass
