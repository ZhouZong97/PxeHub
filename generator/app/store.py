"""SQLite persistence and local administrator authentication."""
import json
import os
import secrets
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from argon2 import PasswordHasher
from cryptography.fernet import Fernet

DATA = Path(os.environ.get("GENERATOR_DATA_DIR", "/data"))
DB = DATA / "generator.sqlite3"
KEY = DATA / "secret.key"
INITIAL = DATA / "initial-password.txt"
BLOB_MAGIC = b"PXEHUB-ENC:"
ph = PasswordHasher()


def connect():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def init():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not KEY.exists():
        fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    with connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS admin (id INTEGER PRIMARY KEY CHECK(id=1), password_hash TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, last_active INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL, data TEXT NOT NULL, sha256 TEXT NOT NULL, created_at INTEGER NOT NULL, filename TEXT, output BLOB)")
        version_columns = {row[1] for row in db.execute("PRAGMA table_info(versions)")}
        if "filename" not in version_columns:
            db.execute("ALTER TABLE versions ADD COLUMN filename TEXT")
        if "output" not in version_columns:
            db.execute("ALTER TABLE versions ADD COLUMN output BLOB")
        db.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, action TEXT NOT NULL, detail TEXT NOT NULL, created_at INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS login_attempts (address TEXT NOT NULL, created_at INTEGER NOT NULL)")
        if db.execute("SELECT 1 FROM admin").fetchone() is None:
            password = secrets.token_urlsafe(24)
            db.execute("INSERT INTO admin(id,password_hash) VALUES (1,?)", (ph.hash(password),))
            fd = os.open(INITIAL, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("管理员账号：admin\n首次密码：" + password + "\n首次成功登录后此文件自动删除。\n")
            print("首次管理员密码已写入 /data/initial-password.txt；首次成功登录后删除。", flush=True)


def cipher():
    return Fernet(KEY.read_bytes())


def seal_blob(raw: bytes | None) -> bytes | None:
    """Encrypt arbitrary bytes (e.g. rendered XML/YAML snapshots) at rest with Fernet."""
    if raw is None:
        return None
    data = bytes(raw)
    if data.startswith(BLOB_MAGIC):
        return data
    return BLOB_MAGIC + cipher().encrypt(data)


def open_blob(val: bytes | None) -> bytes | None:
    """Decrypt blob encrypted by seal_blob(); passes legacy plaintext blobs through cleanly."""
    if val is None:
        return None
    data = bytes(val)
    if data.startswith(BLOB_MAGIC):
        return cipher().decrypt(data[len(BLOB_MAGIC):])
    return data


def backup_db(keep: int = 7) -> Path | None:
    """Create a daily online SQLite backup in DATA/backups and prune old copies."""
    if not DB.is_file():
        return None
    backup_dir = DATA / "backups"
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    dest = backup_dir / f"generator-{today}.sqlite3"
    if not dest.exists():
        tmp = backup_dir / f".generator-{today}-{secrets.token_hex(4)}.tmp"
        try:
            with sqlite3.connect(DB, timeout=10) as src, sqlite3.connect(tmp) as dst:
                src.backup(dst)
            os.chmod(tmp, 0o600)
            tmp.replace(dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
    existing = sorted(backup_dir.glob("generator-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9].sqlite3"))
    for old in existing[:-max(1, keep)]:
        old.unlink(missing_ok=True)
    return dest


def seal_plan(data):
    stored = dict(data)
    for field in ("windows_password", "windows_product_key", "domain_password"):
        if stored.get(field):
            stored[field] = cipher().encrypt(stored[field].encode()).decode()
    return json.dumps(stored, ensure_ascii=False)


def open_plan(value):
    data = json.loads(value)
    for field in ("windows_password", "windows_product_key", "domain_password"):
        if data.get(field):
            data[field] = cipher().decrypt(data[field].encode()).decode()
    return data


def verify_password(password):
    with connect() as db:
        row = db.execute("SELECT password_hash FROM admin WHERE id=1").fetchone()
    try:
        return ph.verify(row[0], password)
    except Exception:
        return False


def login_limited(address):
    cutoff = int(time.time()) - 900
    with connect() as db:
        db.execute("DELETE FROM login_attempts WHERE created_at<?", (cutoff,))
        return db.execute("SELECT count(*) FROM login_attempts WHERE address=?", (address,)).fetchone()[0] >= 5


def login_failed(address):
    with connect() as db:
        db.execute("INSERT INTO login_attempts VALUES (?,?)", (address, int(time.time())))


def login_succeeded(address):
    with connect() as db:
        db.execute("DELETE FROM login_attempts WHERE address=?", (address,))


def audit(action, detail):
    with connect() as db:
        db.execute("INSERT INTO audit(action,detail,created_at) VALUES (?,?,?)", (action, detail, int(time.time())))


def new_session():
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    import hashlib
    digest = hashlib.sha256(token.encode()).hexdigest()
    with connect() as db:
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest, csrf, int(time.time())))
    if INITIAL.exists():
        INITIAL.unlink()
    return token, csrf


def session(token, touch=False):
    if not token:
        return None
    import hashlib
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = int(time.time())
    with connect() as db:
        row = db.execute("SELECT csrf,last_active FROM sessions WHERE token_hash=?", (digest,)).fetchone()
        if not row:
            return None
        if now - row["last_active"] >= 3600:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (digest,))
            return None
        if touch:
            db.execute("UPDATE sessions SET last_active=? WHERE token_hash=?", (now, digest))
        return row["csrf"]


def logout(token):
    if token:
        import hashlib
        with connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))


def change_password(new_password):
    if len(new_password) < 12:
        raise ValueError("新密码至少 12 位。")
    with connect() as db:
        db.execute("UPDATE admin SET password_hash=? WHERE id=1", (ph.hash(new_password),))
        db.execute("DELETE FROM sessions")
    if INITIAL.exists():
        INITIAL.unlink()


def reset_password_cli():
    init()
    password = secrets.token_urlsafe(24)
    change_password(password)
    print("管理员账号：admin\n新密码：" + password)


if __name__ == "__main__" and sys.argv[1:] == ["reset-password"]:
    reset_password_cli()
