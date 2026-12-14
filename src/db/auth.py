"""Local accounts protected by a numeric PIN.

How it works, in plain words:
  * Each person creates an account on this computer with a name and a 4 to 8 digit PIN.
  * The PIN is never stored. Only a salted PBKDF2-SHA256 hash is, so the database file does not reveal it.
  * 5 wrong PINs in a row lock that account for 5 minutes (stops guessing).
  * A recovery code is shown once at sign-up. It is the only way to set a new PIN if the PIN is forgotten.
  * Deleting anything needs the PIN again (see repository.delete_import and friends).

This protects the app, not the file. Someone who can copy the .db file from the disk could still open it
with other tools. For real file-level protection use disk encryption (BitLocker or FileVault).
"""
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime

from src.db.config import DBConfig
from src.db.connection import db_cursor

PIN_MIN, PIN_MAX = 4, 8
MAX_ATTEMPTS = 5
LOCK_SECONDS = 300
PBKDF2_ROUNDS = 200_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{1,31}$")
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L to avoid misreading


class AuthError(Exception):
    """Base class for every sign-in or PIN problem. str(error) is safe to show to the user."""


class InvalidPin(AuthError):
    pass


class AccountLocked(AuthError):
    def __init__(self, seconds: int):
        self.seconds = max(1, int(seconds))
        minutes = -(-self.seconds // 60)
        super().__init__(f"Too many wrong attempts. Try again in about {minutes} minute(s).")


class AccountError(AuthError):
    pass


# ---------- Small helpers ----------

def validate_pin(pin) -> str:
    text = (pin or "").strip() if isinstance(pin, str) else ""
    if not text.isdigit() or not (PIN_MIN <= len(text) <= PIN_MAX):
        raise InvalidPin(f"The PIN must be {PIN_MIN} to {PIN_MAX} digits (numbers only).")
    return text


def validate_username(name) -> str:
    text = (name or "").strip() if isinstance(name, str) else ""
    if not USERNAME_RE.match(text):
        raise AccountError(
            "Choose a name of 2 to 32 characters using letters, numbers, spaces, dots, dashes or underscores."
        )
    return text


def _hash(secret: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ROUNDS).hex()


def _new_salt() -> str:
    return secrets.token_hex(16)


def generate_recovery_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(12))
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def _normalize_code(code) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper()) if isinstance(code, str) else ""


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _public(row: dict) -> dict:
    return {"user_id": row["user_id"], "username": row["username"]}


def _check_secret(cur, conn, row: dict, secret: str, kind: str) -> None:
    """Compare a PIN or recovery code, counting failures and enforcing the lock. Raises on failure."""
    now = time.time()
    locked_until = row.get("locked_until")
    if locked_until and locked_until > now:
        raise AccountLocked(locked_until - now)

    salt_key, hash_key = ("pin_salt", "pin_hash") if kind == "pin" else ("recovery_salt", "recovery_hash")
    candidate = _hash(secret, row[salt_key])
    if hmac.compare_digest(candidate, row[hash_key]):
        if row.get("failed_attempts") or locked_until:
            cur.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?", (row["user_id"],))
            conn.commit()
        return

    attempts = int(row.get("failed_attempts") or 0) + 1
    if attempts >= MAX_ATTEMPTS:
        cur.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = ? WHERE user_id = ?",
            (now + LOCK_SECONDS, row["user_id"]),
        )
        conn.commit()
        raise AccountLocked(LOCK_SECONDS)
    cur.execute("UPDATE users SET failed_attempts = ? WHERE user_id = ?", (attempts, row["user_id"]))
    conn.commit()
    left = MAX_ATTEMPTS - attempts
    noun = "PIN" if kind == "pin" else "recovery code"
    raise InvalidPin(f"Wrong {noun}. {left} attempt(s) left before this account is locked for a few minutes.")


def _get_user_row(cur, user_id: int) -> dict:
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        raise AccountError("That account no longer exists.")
    return row


# ---------- Public API ----------

def list_accounts(config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        cur.execute("SELECT user_id, username FROM users ORDER BY username COLLATE NOCASE")
        return cur.fetchall()


def list_accounts_summary(config: DBConfig | None = None) -> list[dict]:
    """Return accounts with their business name, currency, and last login timestamp."""
    with db_cursor(config=config) as (_, cur):
        cur.execute(
            """
            SELECT u.user_id, u.username, u.last_login_at,
                   bp.business_name, bp.currency
            FROM users u
            LEFT JOIN business_profile bp ON bp.user_id = u.user_id
            ORDER BY u.last_login_at DESC, u.username COLLATE NOCASE
            """
        )
        return cur.fetchall()


def account_exists(user_id: int, config: DBConfig | None = None) -> bool:
    with db_cursor(config=config) as (_, cur):
        cur.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,))
        return cur.fetchone() is not None


def create_account(
    username: str,
    pin: str,
    business_name: str | None = None,
    currency: str = "₹",
    business_type: str = "Retail / E-Commerce",
    config: DBConfig | None = None,
) -> tuple[dict, str]:
    """Create an account plus its business profile. Returns (user, recovery_code). Show the code once."""
    name = validate_username(username)
    pin = validate_pin(pin)
    recovery = generate_recovery_code()
    pin_salt, rec_salt = _new_salt(), _new_salt()
    biz = (business_name or "").strip()[:255] or f"{name}'s Store"
    curr = (currency or "").strip()[:16] or "₹"
    btype = (business_type or "").strip()[:120] or "Retail / E-Commerce"

    with db_cursor(commit=True, config=config) as (_, cur):
        cur.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (name,))
        if cur.fetchone():
            raise AccountError("An account with that name already exists on this computer.")
        cur.execute(
            "INSERT INTO users (username, pin_salt, pin_hash, recovery_salt, recovery_hash, last_login_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, pin_salt, _hash(pin, pin_salt), rec_salt, _hash(_normalize_code(recovery), rec_salt), _now_text()),
        )
        user_id = cur.lastrowid
        cur.execute(
            "INSERT INTO business_profile (user_id, business_name, business_type, currency) VALUES (?, ?, ?, ?)",
            (user_id, biz, btype, curr),
        )
    return {"user_id": user_id, "username": name}, recovery


def login_by_username(username: str, pin: str, config: DBConfig | None = None) -> dict:
    """Sign in using account username (case-insensitive) and PIN."""
    name = (username or "").strip()
    if not name:
        raise AccountError("Enter your username.")
    pin = validate_pin(pin)
    with db_cursor(config=config) as (conn, cur):
        cur.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (name,))
        row = cur.fetchone()
        if not row:
            raise AccountError("No account found with that name.")
        _check_secret(cur, conn, row, pin, "pin")
        cur.execute("UPDATE users SET last_login_at = ? WHERE user_id = ?", (_now_text(), row["user_id"]))
        conn.commit()
        return _public(row)


def reset_pin_by_username(username: str, recovery_code: str, new_pin: str, config: DBConfig | None = None) -> tuple[dict, str]:
    """Reset PIN using username and recovery code. Returns (user, new_recovery_code)."""
    name = (username or "").strip()
    if not name:
        raise AccountError("Enter your username.")
    with db_cursor(config=config) as (_, cur):
        cur.execute("SELECT user_id, username FROM users WHERE username = ? COLLATE NOCASE", (name,))
        row = cur.fetchone()
        if not row:
            raise AccountError("No account found with that name.")
    new_code = reset_pin_with_recovery(row["user_id"], recovery_code, new_pin, config=config)
    return {"user_id": row["user_id"], "username": row["username"]}, new_code


def login(user_id: int, pin: str, config: DBConfig | None = None) -> dict:
    pin = validate_pin(pin)
    with db_cursor(config=config) as (conn, cur):
        row = _get_user_row(cur, user_id)
        _check_secret(cur, conn, row, pin, "pin")
        cur.execute("UPDATE users SET last_login_at = ? WHERE user_id = ?", (_now_text(), user_id))
        conn.commit()
        return _public(row)


def verify_pin(user_id: int, pin: str, config: DBConfig | None = None) -> None:
    """Re-check the PIN before something destructive. Raises InvalidPin / AccountLocked."""
    pin = validate_pin(pin)
    with db_cursor(config=config) as (conn, cur):
        row = _get_user_row(cur, user_id)
        _check_secret(cur, conn, row, pin, "pin")


def change_pin(user_id: int, old_pin: str, new_pin: str, config: DBConfig | None = None) -> None:
    new_pin = validate_pin(new_pin)
    verify_pin(user_id, old_pin, config=config)
    salt = _new_salt()
    with db_cursor(commit=True, config=config) as (_, cur):
        cur.execute("UPDATE users SET pin_salt = ?, pin_hash = ? WHERE user_id = ?", (salt, _hash(new_pin, salt), user_id))


def reset_pin_with_recovery(user_id: int, recovery_code: str, new_pin: str, config: DBConfig | None = None) -> str:
    """Set a new PIN using the recovery code. The old code stops working; returns a NEW recovery code."""
    new_pin = validate_pin(new_pin)
    code = _normalize_code(recovery_code)
    if len(code) != 12:
        raise InvalidPin("A recovery code looks like ABCD-EFGH-JKLM.")
    with db_cursor(config=config) as (conn, cur):
        row = _get_user_row(cur, user_id)
        _check_secret(cur, conn, row, code, "recovery")
    pin_salt, rec_salt = _new_salt(), _new_salt()
    new_code = generate_recovery_code()
    with db_cursor(commit=True, config=config) as (_, cur):
        cur.execute(
            "UPDATE users SET pin_salt = ?, pin_hash = ?, recovery_salt = ?, recovery_hash = ?, "
            "failed_attempts = 0, locked_until = NULL WHERE user_id = ?",
            (pin_salt, _hash(new_pin, pin_salt), rec_salt, _hash(_normalize_code(new_code), rec_salt), user_id),
        )
    return new_code


def delete_account(user_id: int, pin: str, config: DBConfig | None = None) -> None:
    """Permanently remove the account and EVERYTHING it owns (cascade). Needs the PIN."""
    verify_pin(user_id, pin, config=config)
    with db_cursor(commit=True, config=config) as (_, cur):
        cur.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
