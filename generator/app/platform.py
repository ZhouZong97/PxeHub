"""PXE platform: image import, boot profiles and short-lived boot URLs."""
from __future__ import annotations

import asyncio
import base64
import binascii
import gzip
import hashlib
import hmac
import io
import ipaddress
import json
import os
import psutil
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import yaml
from fastapi import APIRouter, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import renderers, store

router = APIRouter()
DATA = store.DATA / "platform"
IMAGES = DATA / "images"
LINUX = DATA / "linux"
WINPE = DATA / "winpe"
DRIVERS = DATA / "drivers"
DRIVER_CACHE = DRIVERS / ".cache"
ACCESS_DIR = DATA / ".access"
POOLS = DATA / "pools"
WIM_SHARE = DATA / "wim-share"
HOST_ROOT = Path("/host-root")
BOOTFILES_SRC = Path(os.environ.get("PXE_BOOTFILES_SRC", "/bootfiles-src"))
CONTROL = DATA / "pxe-control"
STATUS = DATA / "pxe-status"
CHUNK_MAX_AGE_SECONDS = 3600
LINUX_KINDS = ("ubuntu", "centos", "debian", "kali", "arch", "deepin", "uos")
AUTO_LINUX_KINDS = ("ubuntu", "centos", "debian", "kali", "arch")
MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")
UBUNTU_ISO_RE = re.compile(r"ubuntu[-_]\d{2}\.\d{2}.*live-server", re.I)
MAX_IMAGE_BYTES = 20 * 1024**3
CHUNK_UPLOAD_SIZE = 16 * 1024 * 1024
MAX_DRIVER_BYTES = 2 * 1024**3
MAX_WINPE_DRIVER_BYTES = 128 * 1024**2
REPORT_TTL = 2 * 24 * 3600
# Files wimboot needs, mapped to their case-insensitive location inside a WinPE/Windows ISO.
WINPE_FILES = {"boot.wim": "sources/boot.wim", "boot.sdi": "boot/boot.sdi",
               "bcd-bios": "boot/bcd", "bcd-efi": "efi/microsoft/boot/bcd"}
WIM_MAGIC = (b"MSWIM\x00\x00\x00", b"WLPWM\x00\x00\x00")
WIN_DEPLOY_TTL = 4 * 3600
# Installer-reported stages accepted from the autoinstall/WinPE callback.
REPORT_STAGES = {"installing", "installed", "failed", "first_boot"}
_INF_STORAGE_CLASSES = {"scsiadapter", "hdc", "diskdrive", "storagevolume", "nvme"}
_INF_STORAGE_GUIDS = {"{4d36e97b-e325-11ce-bfc1-08002be10318}", "{4d36e96a-e325-11ce-bfc1-08002be10318}",
                      "{4d36e967-e325-11ce-bfc1-08002be10318}"}
_INF_NET_CLASSES = {"net", "nettrans", "netclient", "netservice"}
_INF_NET_GUIDS = {"{4d36e972-e325-11ce-bfc1-08002be10318}"}
_INF_DISPLAY_CLASSES = {"display"}
_INF_DISPLAY_GUIDS = {"{4d36e968-e325-11ce-bfc1-08002be10318}"}


def init() -> None:
    for folder in (DATA, IMAGES, LINUX, WINPE, DRIVERS, DRIVER_CACHE, ACCESS_DIR, POOLS, WIM_SHARE):
        folder.mkdir(parents=True, exist_ok=True)
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_images (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
            kernel_path TEXT, initrd_path TEXT, created_at INTEGER NOT NULL)""")
        img_cols = {row[1] for row in db.execute("PRAGMA table_info(pxe_images)")}
        if "boot_dir" not in img_cols:
            db.execute("ALTER TABLE pxe_images ADD COLUMN boot_dir TEXT")
        if "wim_path" not in img_cols:
            db.execute("ALTER TABLE pxe_images ADD COLUMN wim_path TEXT")
        if "wim_indexes" not in img_cols:
            db.execute("ALTER TABLE pxe_images ADD COLUMN wim_indexes TEXT")
        if "storage_pool_id" not in img_cols:
            db.execute("ALTER TABLE pxe_images ADD COLUMN storage_pool_id INTEGER NOT NULL DEFAULT 0")
        if "boot_mode" not in img_cols:
            db.execute("ALTER TABLE pxe_images ADD COLUMN boot_mode TEXT")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_storage_pools (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            target TEXT NOT NULL, username TEXT NOT NULL DEFAULT '',
            password_enc TEXT NOT NULL DEFAULT '', options TEXT NOT NULL DEFAULT '',
            is_default INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_profiles (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, image_id INTEGER NOT NULL,
            version_id INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL, FOREIGN KEY(image_id) REFERENCES pxe_images(id))""")
        cols = {row[1] for row in db.execute("PRAGMA table_info(pxe_profiles)")}
        for col, ddl in (("output", "BLOB"), ("sha256", "TEXT"), ("firmware", "TEXT"),
                         ("kind", "TEXT"), ("winpe_image_id", "INTEGER"),
                         ("wim_index", "INTEGER"), ("disk_number", "INTEGER"),
                         ("windows_gb", "INTEGER"), ("plan_data", "TEXT")):
            if col not in cols:
                db.execute(f"ALTER TABLE pxe_profiles ADD COLUMN {col} {ddl}")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_boot_events (
            id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL, client_mac TEXT NOT NULL,
            stage TEXT NOT NULL, created_at INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_tasks (
            id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL, client_mac TEXT NOT NULL,
            client_ip TEXT, status TEXT NOT NULL, started_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL)""")
        task_cols = {row[1] for row in db.execute("PRAGMA table_info(pxe_tasks)")}
        if "computer_name" not in task_cols:
            db.execute("ALTER TABLE pxe_tasks ADD COLUMN computer_name TEXT")
        if "client_model" not in task_cols:
            db.execute("ALTER TABLE pxe_tasks ADD COLUMN client_model TEXT")
        if "retry_count" not in task_cols:
            db.execute("ALTER TABLE pxe_tasks ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
        if "last_error" not in task_cols:
            db.execute("ALTER TABLE pxe_tasks ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_task_logs (
            id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL,
            level TEXT NOT NULL DEFAULT 'info', source TEXT NOT NULL DEFAULT 'system',
            message TEXT NOT NULL, created_at INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_pxe_task_logs_task ON pxe_task_logs(task_id, id)")
        db.execute("CREATE TABLE IF NOT EXISTS pxe_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_drivers (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'both',
            target_os TEXT NOT NULL DEFAULT 'all', model_match TEXT NOT NULL DEFAULT '',
            sha256 TEXT NOT NULL, size INTEGER NOT NULL, full_path TEXT NOT NULL,
            winpe_path TEXT, inf_total INTEGER NOT NULL DEFAULT 0,
            storage_count INTEGER NOT NULL DEFAULT 0, network_count INTEGER NOT NULL DEFAULT 0,
            graphics_count INTEGER NOT NULL DEFAULT 0, other_count INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS pxe_auth (id INTEGER PRIMARY KEY CHECK(id=1), password_hash TEXT NOT NULL)")
        pxe_auth_cols = {row[1] for row in db.execute("PRAGMA table_info(pxe_auth)")}
        if "enabled" not in pxe_auth_cols:
            db.execute("ALTER TABLE pxe_auth ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
        if "grub_hash" not in pxe_auth_cols:
            db.execute("ALTER TABLE pxe_auth ADD COLUMN grub_hash TEXT")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_login_attempts (
            address TEXT NOT NULL, created_at INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS pxe_pending_targets (
            mac TEXT PRIMARY KEY, entry TEXT NOT NULL, expires_at REAL NOT NULL)""")
    _remount_all_pools()
    _sync_wim_share()
    _sync_access_whitelist()
    _cleanup_stale_chunk_uploads()
    _purge_expired_logs()
    if BOOTFILES_SRC.is_dir():
        _ensure_mok_assets()
    try:
        store.backup_db()
    except Exception:
        pass


_FORBIDDEN_LOCAL_PREFIXES = (
    "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/proc", "/sys",
    "/dev", "/boot", "/root", "/run", "/var/lib/docker", "/opt/ppp",
)


def _pool_mountpoint(pool_id: int) -> Path:
    return POOLS / f"pool-{pool_id}"


def _is_mounted(mp: Path) -> bool:
    try:
        resolved = str(mp.resolve())
        for line in Path("/proc/mounts").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].replace("\\040", " ") == resolved:
                return True
    except OSError:
        pass
    return False


def _validate_storage_target(kind: str, target: str) -> str:
    clean = target.strip()
    if not clean or any(c in clean for c in "\r\n\x00"):
        raise HTTPException(422, "存储路径或地址无效")
    if kind == "local":
        if not clean.startswith("/") or ".." in Path(clean).parts:
            raise HTTPException(422, "本地存储路径必须是合法的宿主机绝对路径，例如 /mnt/disk2/ppp")
        norm = "/" + "/".join(p for p in Path(clean).parts if p != "/")
        if norm == "/" or any(norm == p or norm.startswith(p + "/") for p in _FORBIDDEN_LOCAL_PREFIXES):
            raise HTTPException(422, "不能将系统关键目录或平台自身目录作为存储池")
        if HOST_ROOT.is_dir():
            host_base = HOST_ROOT.resolve()
            resolved = (host_base / norm.lstrip("/")).resolve()
            try:
                rel = resolved.relative_to(host_base)
            except ValueError:
                raise HTTPException(422, "本地存储路径包含指向受限位置的符号链接")
            real_norm = "/" + rel.as_posix().lstrip("/")
            if real_norm == "/" or any(real_norm == p or real_norm.startswith(p + "/") for p in _FORBIDDEN_LOCAL_PREFIXES):
                raise HTTPException(422, "本地存储路径解析后指向系统关键目录或平台自身目录")
        return norm
    if kind == "smb":
        if not re.fullmatch(r"//[^/\s]+/[^\s]+", clean):
            raise HTTPException(422, "SMB 共享地址格式应为 //服务器IP/共享名，例如 //10.10.10.20/isos")
        return clean
    if kind == "nfs":
        if not re.fullmatch(r"[^:\s]+:/[^\s]*", clean):
            raise HTTPException(422, "NFS 导出地址格式应为 服务器IP:/路径，例如 10.10.10.20:/export/isos")
        return clean
    raise HTTPException(422, "存储类型仅支持 local、smb 或 nfs")


def _mount_pool(row: dict) -> None:
    mp = _pool_mountpoint(row["id"])
    mp.mkdir(parents=True, exist_ok=True)
    if _is_mounted(mp):
        for sub in ("images", "linux", "winpe"):
            (mp / sub).mkdir(exist_ok=True)
        return
    kind = row["kind"]
    target = row["target"]
    extra_opts = (row.get("options") or "").strip()
    if any(c in extra_opts for c in "\r\n\x00;"):
        raise HTTPException(422, "挂载选项包含非法字符")
    if kind == "local":
        src = (HOST_ROOT / target.lstrip("/")) if HOST_ROOT.is_dir() else Path(target)
        try:
            src.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise HTTPException(422, f"无法访问或创建本地目录 {target}：{e}") from e
        res = subprocess.run(["mount", "--bind", str(src), str(mp)], capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise HTTPException(500, f"挂载本地目录失败：{res.stderr.strip() or 'mount error'}")
    elif kind == "smb":
        password = ""
        if row.get("password_enc"):
            try:
                password = store.cipher().decrypt(row["password_enc"].encode()).decode()
            except Exception:
                password = ""
        cred_file = None
        try:
            opts = ["iocharset=utf8", "file_mode=0644", "dir_mode=0755"]
            if row.get("username"):
                fd, cred_path = tempfile.mkstemp(prefix=".smbcred-")
                os.chmod(cred_path, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(f"username={row['username']}\npassword={password}\n")
                cred_file = Path(cred_path)
                opts.append(f"credentials={cred_path}")
            else:
                opts.append("guest")
            if extra_opts:
                opts.append(extra_opts)
            res = subprocess.run(["mount", "-t", "cifs", target, str(mp), "-o", ",".join(opts)],
                                 capture_output=True, text=True, timeout=30)
            if res.returncode != 0 and "vers=" not in extra_opts:
                res2 = subprocess.run(["mount", "-t", "cifs", target, str(mp), "-o", ",".join(opts + ["vers=2.1"])],
                                      capture_output=True, text=True, timeout=30)
                if res2.returncode == 0:
                    res = res2
            if res.returncode != 0:
                raise HTTPException(500, f"SMB 挂载失败：{res.stderr.strip() or 'mount.cifs error'}")
        finally:
            if cred_file:
                cred_file.unlink(missing_ok=True)
    elif kind == "nfs":
        opts = ["nolock", "soft", "timeo=30"]
        if extra_opts:
            opts.append(extra_opts)
        res = subprocess.run(["mount", "-t", "nfs", "-o", ",".join(opts), target, str(mp)],
                             capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise HTTPException(500, f"NFS 挂载失败：{res.stderr.strip() or 'mount.nfs error'}")
    for sub in ("images", "linux", "winpe"):
        try:
            (mp / sub).mkdir(exist_ok=True)
        except OSError as e:
            _unmount_pool(row["id"])
            raise HTTPException(500, f"存储已挂载但不可写：{e}") from e


def _unmount_pool(pool_id: int) -> None:
    mp = _pool_mountpoint(pool_id)
    if _is_mounted(mp):
        subprocess.run(["umount", "-l", str(mp)], capture_output=True, text=True, timeout=15)
    try:
        if mp.exists() and not _is_mounted(mp):
            mp.rmdir()
    except OSError:
        pass


def _remount_all_pools() -> None:
    try:
        with store.connect() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM pxe_storage_pools WHERE enabled=1 ORDER BY id ASC")]
        for row in rows:
            try:
                _mount_pool(row)
            except Exception:
                pass
    except Exception:
        pass


def _default_pool_id() -> int:
    with store.connect() as db:
        row = db.execute("SELECT id FROM pxe_storage_pools WHERE enabled=1 AND is_default=1 LIMIT 1").fetchone()
    return int(row["id"]) if row else 0


def _pool_dirs(pool_id: int) -> tuple[Path, str]:
    if not pool_id:
        return DATA, ""
    with store.connect() as db:
        row = db.execute("SELECT * FROM pxe_storage_pools WHERE id=? AND enabled=1", (pool_id,)).fetchone()
    if not row:
        raise HTTPException(404, "指定的存储池不存在或已停用")
    mp = _pool_mountpoint(pool_id)
    if not _is_mounted(mp):
        _mount_pool(dict(row))
    for sub in ("images", "linux", "winpe"):
        (mp / sub).mkdir(exist_ok=True)
    return mp, f"pools/pool-{pool_id}/"


def _storage_rows() -> list[dict]:
    with store.connect() as db:
        counts = {int(r["storage_pool_id"]): int(r["c"]) for r in db.execute(
            "SELECT COALESCE(storage_pool_id,0) AS storage_pool_id, COUNT(*) AS c FROM pxe_images GROUP BY storage_pool_id"
        )}
        ext_rows = [dict(r) for r in db.execute("SELECT * FROM pxe_storage_pools ORDER BY id ASC")]
    has_ext_default = any(r["is_default"] and r["enabled"] for r in ext_rows)
    try:
        du = shutil.disk_usage(DATA)
        builtin_stat = {"total_bytes": du.total, "used_bytes": du.used, "free_bytes": du.free}
    except OSError:
        builtin_stat = {"total_bytes": 0, "used_bytes": 0, "free_bytes": 0}
    result = [{
        "id": 0, "name": "默认本地存储", "kind": "builtin",
        "target": "/opt/ppp/generator/data/platform",
        "username": "", "options": "", "is_default": not has_ext_default,
        "enabled": True, "mounted": True,
        "image_count": counts.get(0, 0), **builtin_stat,
    }]
    for r in ext_rows:
        mp = _pool_mountpoint(r["id"])
        mounted = _is_mounted(mp)
        stat = {"total_bytes": 0, "used_bytes": 0, "free_bytes": 0}
        if mounted:
            try:
                du = shutil.disk_usage(mp)
                stat = {"total_bytes": du.total, "used_bytes": du.used, "free_bytes": du.free}
            except OSError:
                pass
        result.append({
            "id": r["id"], "name": r["name"], "kind": r["kind"], "target": r["target"],
            "username": r["username"], "options": r["options"],
            "is_default": bool(r["is_default"]), "enabled": bool(r["enabled"]),
            "mounted": mounted, "image_count": counts.get(r["id"], 0), **stat,
        })
    return result


def _sync_wim_share() -> None:
    """Maintain human-readable symlinks in WIM_SHARE (\\<server>\\wim) for WinPE / DISM++."""
    try:
        WIM_SHARE.mkdir(parents=True, exist_ok=True)
        for item in list(WIM_SHARE.iterdir()):
            if item.is_symlink() or item.is_file():
                item.unlink(missing_ok=True)
        with store.connect() as db:
            rows = db.execute("SELECT id,name,kind,wim_path FROM pxe_images WHERE wim_path IS NOT NULL ORDER BY id ASC").fetchall()
        used_names: set[str] = set()
        for row in rows:
            src = DATA / row["wim_path"]
            if not src.is_file():
                continue
            ext = src.suffix.lower() or ".wim"
            if row["kind"] == "wim":
                fname = Path(row["name"]).name
            else:
                fname = f"{Path(row['name']).stem}_install{ext}"
            if fname.lower() in used_names:
                fname = f"{Path(fname).stem}-{row['id']}{ext}"
            used_names.add(fname.lower())
            rel_target = os.path.relpath(src, WIM_SHARE)
            try:
                (WIM_SHARE / fname).symlink_to(rel_target)
            except OSError:
                pass
    except Exception:
        pass


DEFAULT_LOG_RETENTION_DAYS = 30
_last_purge_at = 0


def _set_pending_uefi_target(mac: str, entry: str, ttl: int = 180) -> None:
    now = time.time()
    key = (mac or "").strip().lower()
    if not key:
        return
    with store.connect() as db:
        db.execute("DELETE FROM pxe_pending_targets WHERE expires_at < ?", (now,))
        db.execute(
            "INSERT OR REPLACE INTO pxe_pending_targets(mac, entry, expires_at) VALUES (?,?,?)",
            (key, entry, now + ttl),
        )


def _pop_pending_uefi_target(mac: str) -> str | None:
    now = time.time()
    key = (mac or "").strip().lower()
    if not key:
        return None
    with store.connect() as db:
        row = db.execute("SELECT entry, expires_at FROM pxe_pending_targets WHERE mac=?", (key,)).fetchone()
        if row:
            db.execute("DELETE FROM pxe_pending_targets WHERE mac=?", (key,))
    if not row or float(row["expires_at"]) < now:
        return None
    return str(row["entry"])


def _get_retention_days() -> int:
    try:
        with store.connect() as db:
            row = db.execute("SELECT value FROM pxe_settings WHERE key='log_retention_days'").fetchone()
        if row:
            days = int(row["value"])
            if 1 <= days <= 365:
                return days
    except Exception:
        pass
    return DEFAULT_LOG_RETENTION_DAYS


def _purge_expired_logs(days: int | None = None) -> dict[str, int]:
    global _last_purge_at
    keep_days = max(1, min(365, int(days if days is not None else _get_retention_days())))
    now = int(time.time())
    cutoff = now - keep_days * 86400
    _last_purge_at = now
    with store.connect() as db:
        c_logs = db.execute("DELETE FROM pxe_task_logs WHERE created_at<?", (cutoff,)).rowcount
        c_tasks = db.execute("DELETE FROM pxe_tasks WHERE updated_at<?", (cutoff,)).rowcount
        c_events = db.execute("DELETE FROM pxe_boot_events WHERE created_at<?", (cutoff,)).rowcount
        c_audit = db.execute("DELETE FROM audit WHERE created_at<?", (cutoff,)).rowcount
    return {"task_logs": c_logs, "tasks": c_tasks, "events": c_events, "audit": c_audit}


def _parse_allowed_cidrs(raw: str | list[str]) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[\s,;]+", str(raw or ""))
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError as exc:
            raise HTTPException(422, f"白名单网段格式无效：{text}（示例：192.168.1.0/24 或 10.0.0.5）") from exc
        norm = str(net)
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def _get_allowed_cidrs() -> list[str]:
    try:
        with store.connect() as db:
            row = db.execute("SELECT value FROM pxe_settings WHERE key='allowed_cidrs'").fetchone()
        if row and row["value"]:
            data = json.loads(row["value"])
            if isinstance(data, list):
                return [str(x) for x in data if isinstance(x, str) and x.strip()]
    except Exception:
        pass
    return []


def _atomic_write_text(dest: Path, content: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.chmod(tmp, 0o644)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def _sync_access_whitelist(cidrs: list[str] | None = None) -> list[str]:
    """Write live Nginx, Samba & NFS IP whitelist include files from Web settings."""
    active = _get_allowed_cidrs() if cidrs is None else list(cidrs)
    if active:
        nginx_lines = ["# Managed by PxeHub Web settings", "allow 127.0.0.1;", "allow ::1;"]
        nginx_lines.extend(f"allow {c};" for c in active)
        nginx_lines.append("deny all;")
        nginx_conf = "\n".join(nginx_lines) + "\n"
        smb_conf = (
            "# Managed by PxeHub Web settings\n"
            f"  hosts allow = 127.0.0.1 ::1 {' '.join(active)}\n"
            "  hosts deny = 0.0.0.0/0\n"
        )
        nfs_clients = ", ".join(["127.0.0.1", "::1", *active])
    else:
        nginx_conf = "# Managed by PxeHub Web settings (no IP restriction)\n"
        smb_conf = "# Managed by PxeHub Web settings (no IP restriction)\n"
        nfs_clients = "*"
    nfs_conf = f"# Managed by PxeHub Web settings\nCLIENT {{\n  Clients = {nfs_clients};\n  Access_Type = RO;\n}}\n"
    _atomic_write_text(ACCESS_DIR / "nginx-allow.conf", nginx_conf)
    _atomic_write_text(ACCESS_DIR / "smb-allow.conf", smb_conf)
    _atomic_write_text(ACCESS_DIR / "nfs-allow.conf", nfs_conf)
    return active


def _cleanup_stale_chunk_uploads(max_age_seconds: int = CHUNK_MAX_AGE_SECONDS) -> int:
    """Remove abandoned chunked upload temp files older than max_age_seconds."""
    now = time.time()
    removed = 0
    dirs = [IMAGES]
    if POOLS.is_dir():
        for pool_dir in POOLS.iterdir():
            img_dir = pool_dir / "images"
            if img_dir.is_dir():
                dirs.append(img_dir)
    for img_dir in dirs:
        if not img_dir.is_dir():
            continue
        for item in list(img_dir.glob(".chunk-*")):
            if not item.is_file():
                continue
            try:
                if now - item.stat().st_mtime >= max_age_seconds:
                    item.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass
    return removed


def _maybe_purge_logs() -> None:
    if time.time() - _last_purge_at >= 3600:
        try:
            _purge_expired_logs()
            _cleanup_stale_chunk_uploads()
            store.backup_db()
        except Exception:
            pass


def _append_task_log(db, task_id: int, level: str, source: str, message: str, now: int | None = None) -> None:
    clean_level = level if level in ("info", "warn", "error") else "info"
    clean_source = (source or "system").strip()[:32] or "system"
    clean_msg = (message or "").strip()[:2000]
    if not clean_msg:
        return
    ts = now if now is not None else int(time.time())
    count = db.execute("SELECT COUNT(*) FROM pxe_task_logs WHERE task_id=?", (task_id,)).fetchone()[0]
    if count >= 300:
        return
    db.execute(
        "INSERT INTO pxe_task_logs(task_id,level,source,message,created_at) VALUES (?,?,?,?,?)",
        (task_id, clean_level, clean_source, clean_msg, ts),
    )


def _auth(request: Request, csrf: str | None = None) -> str:
    token = store.session(request.cookies.get("session"))
    if not token:
        raise HTTPException(401, "请先登录")
    if csrf is not None and not secrets.compare_digest(csrf, token):
        raise HTTPException(403, "表单已过期")
    return token


def _public(request: Request) -> str:
    base = os.environ.get("PXE_PUBLIC_URL", "").rstrip("/")
    if not base.startswith("http://") and not base.startswith("https://"):
        raise HTTPException(503, "请设置 PXE_PUBLIC_URL 为客户端可访问的管理地址")
    return base


def _files(request: Request) -> str:
    base = os.environ.get("PXE_FILES_URL", "").rstrip("/")
    if not base.startswith("http://") and not base.startswith("https://"):
        raise HTTPException(503, "请设置 PXE_FILES_URL 为客户端可访问的文件地址")
    return base


def _signature(profile_id: int, mac: str, expires: int) -> str:
    data = f"{profile_id}:{mac.lower()}:{expires}".encode()
    return hmac.new(store.KEY.read_bytes(), data, hashlib.sha256).hexdigest()


def _check_ticket(profile_id: int, mac: str, expires: int, token: str) -> None:
    if not MAC_RE.fullmatch(mac) or expires < time.time() or expires > time.time() + 7200:
        raise HTTPException(403, "启动链接已过期")
    if not hmac.compare_digest(_signature(profile_id, mac, expires), token):
        raise HTTPException(403, "启动链接无效")


def _report_signature(task_id: int, expires: int) -> str:
    data = f"report:{task_id}:{expires}".encode()
    return hmac.new(store.KEY.read_bytes(), data, hashlib.sha256).hexdigest()


def _win_deploy_signature(task_id: int, expires: int) -> str:
    data = f"windeploy:{task_id}:{expires}".encode()
    return hmac.new(store.KEY.read_bytes(), data, hashlib.sha256).hexdigest()


def _check_win_deploy(task_id: int, expires: int, token: str) -> None:
    now = int(time.time())
    if expires < now or expires > now + WIN_DEPLOY_TTL + 60:
        raise HTTPException(403, "部署链接已过期")
    if not hmac.compare_digest(_win_deploy_signature(task_id, expires), token):
        raise HTTPException(403, "部署链接无效")


def _grub_pbkdf2_hash(password: str) -> str:
    salt = secrets.token_bytes(64)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, 10000)
    return f"grub.pbkdf2.sha512.10000.{salt.hex()}.{dk.hex()}"


def _boot_auth_state() -> tuple[bool, str | None]:
    with store.connect() as db:
        row = db.execute("SELECT password_hash,enabled FROM pxe_auth WHERE id=1").fetchone()
    if not row:
        return False, None
    pw = row["password_hash"] or None
    return bool(row["enabled"]) and bool(pw), pw


def _boot_grub_hash() -> str | None:
    with store.connect() as db:
        row = db.execute("SELECT grub_hash FROM pxe_auth WHERE id=1").fetchone()
    if not row or not row["grub_hash"]:
        return None
    return str(row["grub_hash"])


def _boot_password_hash() -> str | None:
    _, pw = _boot_auth_state()
    return pw


def _boot_ticket(mac: str, expires: int) -> str:
    password_hash = _boot_password_hash()
    if not password_hash:
        raise HTTPException(503, "请先在 Web 概览页设置 PXE 启动密码")
    payload = f"pxe-menu:{mac.lower()}:{expires}:{password_hash}".encode()
    return hmac.new(store.KEY.read_bytes(), payload, hashlib.sha256).hexdigest()


def _check_boot_ticket(mac: str, expires: int, ticket: str) -> None:
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    enabled, _ = _boot_auth_state()
    if not enabled:
        return
    now = int(time.time())
    if expires < now or expires > now + 900:
        raise HTTPException(403, "PXE 会话已过期，请重新输入密码")
    if not hmac.compare_digest(_boot_ticket(mac, expires), ticket):
        raise HTTPException(403, "PXE 会话无效，请重新输入密码")


def _smb_host() -> str:
    host = os.environ.get("PXE_SMB_HOST", "").strip()
    if host:
        return host
    return urlparse(os.environ.get("PXE_PUBLIC_URL", "")).hostname or ""


def _inspect_wim_indexes(wim_file: Path) -> list[dict]:
    """Read edition index & display name list from a WIM or ESD file via wimlib-imagex."""
    if not wim_file.is_file():
        return []
    res = subprocess.run(["wimlib-imagex", "info", str(wim_file)], capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        return []
    items = []
    cur: dict | None = None
    for line in res.stdout.splitlines():
        if line.startswith("Index:"):
            if cur is not None:
                items.append(cur)
            try:
                cur = {"index": int(line.split(":", 1)[1].strip()), "name": ""}
            except ValueError:
                cur = None
        elif cur is not None and line.startswith("Display Name:"):
            val = line.split(":", 1)[1].strip()
            if val:
                cur["name"] = val
        elif cur is not None and line.startswith("Name:") and not cur["name"]:
            val = line.split(":", 1)[1].strip()
            if val:
                cur["name"] = val
    if cur is not None:
        items.append(cur)
    return items


def _image_rows() -> list[dict]:
    with store.connect() as db:
        pool_names = {0: "默认本地存储", **{int(r["id"]): r["name"] for r in db.execute("SELECT id,name FROM pxe_storage_pools")}}
        rows = [dict(x) for x in db.execute(
            "SELECT id,name,kind,COALESCE(boot_mode,'') AS boot_mode,path,sha256,size,kernel_path,initrd_path,boot_dir,wim_path,wim_indexes,COALESCE(storage_pool_id,0) AS storage_pool_id,created_at FROM pxe_images ORDER BY id DESC")]
    to_inspect: list[tuple[dict, Path]] = []
    for row in rows:
        row["storage_pool_name"] = pool_names.get(int(row["storage_pool_id"]), "默认本地存储")
        row["host_path"] = "/opt/ppp/generator/data/platform/" + row["path"]
        if row["wim_indexes"] is None and row["wim_path"]:
            to_inspect.append((row, DATA / row["wim_path"]))
        elif isinstance(row["wim_indexes"], str):
            try:
                row["wim_indexes"] = json.loads(row["wim_indexes"])
            except ValueError:
                row["wim_indexes"] = []
        else:
            row["wim_indexes"] = []
    if to_inspect:
        updates = []
        for row, wim_file in to_inspect:
            detected = _inspect_wim_indexes(wim_file)
            row["wim_indexes"] = detected
            updates.append((json.dumps(detected), row["id"]))
        with store.connect() as db:
            db.executemany("UPDATE pxe_images SET wim_indexes=? WHERE id=?", updates)
    return rows


def _profile_rows() -> list[dict]:
    with store.connect() as db:
        return [dict(x) for x in db.execute("""SELECT p.id,p.name,COALESCE(p.kind,'ubuntu') AS kind,
            p.image_id,p.winpe_image_id,p.version_id,p.enabled,p.firmware,
            COALESCE(p.wim_index,1) AS wim_index,COALESCE(p.disk_number,0) AS disk_number,
            COALESCE(p.windows_gb,0) AS windows_gb,
            i.name AS image_name,i.kind AS image_kind,COALESCE(i.boot_mode,'') AS image_boot_mode,
            w.name AS winpe_name
            FROM pxe_profiles p
            JOIN pxe_images i ON i.id=p.image_id
            LEFT JOIN pxe_images w ON w.id=p.winpe_image_id
            ORDER BY p.id DESC""")]


def _driver_rows() -> list[dict]:
    with store.connect() as db:
        return [dict(x) for x in db.execute(
            """SELECT id,name,scope,target_os,model_match,sha256,size,full_path,winpe_path,
               inf_total,storage_count,network_count,graphics_count,other_count,enabled,created_at
               FROM pxe_drivers ORDER BY id DESC""")]


def _ipxe_label(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._() +\-]", " ", value.encode("ascii", "ignore").decode()).strip()


def _pxe_state() -> dict:
    desired = CONTROL.exists() and CONTROL.read_text().strip() == "enabled"
    try:
        state, timestamp = STATUS.read_text().split()
        active = state == "running" and time.time() - int(timestamp) < 10
    except (OSError, ValueError):
        active = False
    return {"pxe_enabled": desired, "pxe_active": active}


@router.get("/api/platform/bootstrap")
def bootstrap(request: Request):
    csrf = _auth(request)
    with store.connect() as db:
        versions = [dict(x) for x in db.execute("""SELECT v.id,v.plan_id,p.name AS plan_name,v.created_at,
            json_extract(v.data,'$.system') AS system,
            json_extract(v.data,'$.ubuntu_version') AS ubuntu_version
            FROM versions v JOIN plans p ON p.id=v.plan_id
            WHERE json_extract(p.data,'$.system') IN ('ubuntu','centos','debian','kali','arch')
            ORDER BY v.id DESC LIMIT 200""")]
        win_versions = [dict(x) for x in db.execute("""SELECT v.id,v.plan_id,p.name AS plan_name,v.created_at,
            json_extract(v.data,'$.system') AS system,
            json_extract(v.data,'$.firmware') AS firmware,
            json_extract(v.data,'$.image_index') AS image_index,
            json_extract(v.data,'$.disk') AS disk,
            json_extract(v.data,'$.windows_gb') AS windows_gb
            FROM versions v JOIN plans p ON p.id=v.plan_id
            WHERE json_extract(p.data,'$.system') IN ('windows10','windows11','windows_server')
            ORDER BY v.id DESC LIMIT 100""")]
    pw_enabled, pw_hash = _boot_auth_state()
    grub_hash = _boot_grub_hash()
    return {"csrf": csrf, "images": _image_rows(), "profiles": _profile_rows(),
            "drivers": _driver_rows(), "storage_pools": _storage_rows(),
            "versions": versions, "windows_versions": win_versions,
            "public_url": os.environ.get("PXE_PUBLIC_URL", ""),
            "smb_host": _smb_host(),
            "log_retention_days": _get_retention_days(),
            "allowed_cidrs": _get_allowed_cidrs(),
            "pxe_password_set": bool(pw_hash), "pxe_password_enabled": pw_enabled,
            "pxe_grub_auth_ready": bool(grub_hash), **_pxe_state()}


@router.get("/api/platform/metrics")
def metrics(request: Request):
    _auth(request)
    memory = psutil.virtual_memory()
    disk = shutil.disk_usage("/data")
    net = Path("/host-net/statistics")
    def counter(name: str) -> int:
        try:
            return int((net / name).read_text())
        except (OSError, ValueError):
            return 0
    return {"cpu_percent": psutil.cpu_percent(interval=0.1), "cpu_count": psutil.cpu_count(),
            "memory_used": memory.used, "memory_total": memory.total,
            "disk_used": disk.used, "disk_total": disk.total,
            "network_interface": os.environ.get("PXE_INTERFACE") or "lo",
            "rx_bytes": counter("rx_bytes"), "tx_bytes": counter("tx_bytes"),
            "sampled_at": time.time()}


class PxeSwitch(BaseModel):
    enabled: bool


class PxePassword(BaseModel):
    password: str = Field(min_length=10, max_length=128)


class AccessWhitelistInput(BaseModel):
    cidrs: list[str] | str = Field(default_factory=list)


@router.get("/api/platform/access-whitelist")
def get_access_whitelist(request: Request):
    _auth(request)
    return {"cidrs": _get_allowed_cidrs()}


@router.post("/api/platform/access-whitelist")
def set_access_whitelist(request: Request, payload: AccessWhitelistInput, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    cidrs = _parse_allowed_cidrs(payload.cidrs)
    with store.connect() as db:
        db.execute(
            "INSERT INTO pxe_settings(key,value) VALUES ('allowed_cidrs',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(cidrs),),
        )
    _sync_access_whitelist(cidrs)
    store.audit("access_whitelist_update", ",".join(cidrs) or "open")
    return {"cidrs": cidrs}


@router.post("/api/platform/boot-password")
def set_boot_password(request: Request, payload: PxePassword, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if any(c in payload.password for c in "\r\n\x00"):
        raise HTTPException(422, "密码不能包含换行或空字符")
    password_hash = store.ph.hash(payload.password)
    grub_hash = _grub_pbkdf2_hash(payload.password)
    with store.connect() as db:
        db.execute("INSERT OR REPLACE INTO pxe_auth(id,password_hash,enabled,grub_hash) VALUES (1,?,1,?)",
                   (password_hash, grub_hash))
        db.execute("DELETE FROM pxe_login_attempts")
    store.audit("pxe_password_change", "admin")
    return {"configured": True, "enabled": True, "grub_auth_ready": True}


@router.post("/api/platform/boot-password/switch")
def set_boot_password_enabled(request: Request, payload: PxeSwitch, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    with store.connect() as db:
        row = db.execute("SELECT password_hash FROM pxe_auth WHERE id=1").fetchone()
        if payload.enabled and (not row or not row["password_hash"]):
            raise HTTPException(422, "请先设置至少 10 位的 PXE 启动密码再开启开关")
        if row:
            db.execute("UPDATE pxe_auth SET enabled=? WHERE id=1", (int(payload.enabled),))
    store.audit("pxe_password_switch", f"enabled={payload.enabled}")
    return {"enabled": payload.enabled}


@router.post("/api/platform/pxe")
def set_pxe(request: Request, payload: PxeSwitch, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if payload.enabled and (not os.environ.get("PXE_INTERFACE") or not os.environ.get("PXE_SUBNET")):
        raise HTTPException(409, "请先在服务器配置 PXE_INTERFACE 和 PXE_SUBNET")
    temp = DATA / f".pxe-control-{secrets.token_hex(8)}"
    try:
        temp.write_text("enabled\n" if payload.enabled else "disabled\n")
        temp.replace(CONTROL)
    finally:
        temp.unlink(missing_ok=True)
    store.audit("pxe_switch", f"enabled={payload.enabled}")
    return _pxe_state()


@router.post("/api/platform/images")
async def import_image(request: Request, image: UploadFile = File(...), x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    async def chunks():
        while chunk := await image.read(4 * 1024 * 1024):
            yield chunk
    return await _ingest_image(image.filename or "", chunks())


@router.put("/api/platform/images/raw")
async def import_image_raw(request: Request, x_file_name: str = Header(default=""),
                           x_storage_pool: str = Header(default=""),
                           x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    content_len = int(request.headers["content-length"]) if request.headers.get("content-length", "").isdigit() else 0
    if content_len > MAX_IMAGE_BYTES:
        raise HTTPException(413, "镜像超过 20 GiB 上限")
    pool_id = int(x_storage_pool) if x_storage_pool.isdigit() else None
    active_pool = _default_pool_id() if pool_id is None else pool_id
    if content_len > 0:
        _check_upload_disk_space(active_pool, Path(unquote(x_file_name)).suffix.lower(), content_len)
    return await _ingest_image(unquote(x_file_name), request.stream(), pool_id=pool_id)


class ChunkUploadInit(BaseModel):
    filename: str
    total_size: int
    last_modified: int = 0
    pool_id: int | None = None


def _check_upload_disk_space(active_pool: int, ext: str, total_size: int, already_written: int = 0) -> None:
    if total_size <= 0:
        return
    base_dir, _ = _pool_dirs(active_pool)
    base_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(base_dir).free
    required_total = total_size * 2 if ext == ".iso" else total_size
    required_free = max(0, required_total - max(0, already_written))
    if free < required_free:
        need_gib = required_total / (1024 ** 3)
        avail_gib = (free + max(0, already_written)) / (1024 ** 3)
        if ext == ".iso":
            raise HTTPException(
                422,
                f"目标存储池剩余空间不足：上传并解压该 ISO 需至少 2 倍体积（约 {need_gib:.1f} GiB），当前可用约 {avail_gib:.1f} GiB，请清理空间或切换/扩容存储池后再上传",
            )
        raise HTTPException(
            422,
            f"目标存储池剩余空间不足：该镜像需要约 {need_gib:.1f} GiB，当前仅剩约 {avail_gib:.1f} GiB",
        )


def _chunk_upload_paths(active_pool: int, upload_id: str, ext: str) -> tuple[Path, Path]:
    base_dir, _ = _pool_dirs(active_pool)
    img_dir = base_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    return img_dir / f".chunk-{upload_id}.upload{ext}", img_dir / f".chunk-{upload_id}.meta.json"


@router.post("/api/platform/images/uploads/init")
def init_chunk_upload(request: Request, payload: ChunkUploadInit, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    original = Path(payload.filename).name
    ext = Path(original).suffix.lower()
    if ext not in (".iso", ".wim", ".esd") or not re.fullmatch(r"[A-Za-z0-9.() _+\-]{4,180}", original):
        msg = "请选择名称规范的 ISO / WIM / ESD 文件（英文、数字、点、括号、空格、下划线、加号或连字符）"
        store.audit("pxe_import_image_failed", f"name={original} error={msg}")
        raise HTTPException(422, msg)
    if payload.total_size < 10 * 1024 * 1024:
        raise HTTPException(422, "镜像文件过小")
    if payload.total_size > MAX_IMAGE_BYTES:
        raise HTTPException(413, "镜像超过 20 GiB 上限")
    active_pool = _default_pool_id() if payload.pool_id is None else payload.pool_id
    upload_id = hashlib.sha256(f"{active_pool}:{original}:{payload.total_size}:{payload.last_modified}".encode()).hexdigest()[:24]
    part_path, meta_path = _chunk_upload_paths(active_pool, upload_id, ext)
    offset = 0
    if part_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text())
            if meta.get("filename") == original and meta.get("total_size") == payload.total_size:
                offset = part_path.stat().st_size
                if offset > payload.total_size:
                    part_path.unlink(missing_ok=True)
                    offset = 0
        except Exception:
            part_path.unlink(missing_ok=True)
            offset = 0
    else:
        part_path.unlink(missing_ok=True)
    _check_upload_disk_space(active_pool, ext, payload.total_size, already_written=offset)
    meta_path.write_text(json.dumps({
        "filename": original, "ext": ext, "total_size": payload.total_size,
        "pool_id": active_pool, "updated_at": int(time.time()),
    }))
    return {"upload_id": upload_id, "offset": offset, "chunk_size": CHUNK_UPLOAD_SIZE, "pool_id": active_pool}


@router.put("/api/platform/images/uploads/{upload_id}")
async def append_chunk_upload(request: Request, upload_id: str, x_upload_offset: str = Header(default="0"),
                              x_storage_pool: str = Header(default=""), x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if not re.fullmatch(r"[0-9a-f]{24}", upload_id):
        raise HTTPException(400, "无效的上传会话")
    active_pool = int(x_storage_pool) if x_storage_pool.isdigit() else _default_pool_id()
    base_dir, _ = _pool_dirs(active_pool)
    meta_path = base_dir / "images" / f".chunk-{upload_id}.meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "上传会话不存在或已过期")
    meta = json.loads(meta_path.read_text())
    part_path = base_dir / "images" / f".chunk-{upload_id}.upload{meta['ext']}"
    expected_offset = int(x_upload_offset) if x_upload_offset.isdigit() else -1
    current_size = part_path.stat().st_size if part_path.is_file() else 0
    if expected_offset != current_size:
        raise HTTPException(409, f"分片偏移不一致（服务器 {current_size}，客户端 {expected_offset}）")
    written = 0
    with part_path.open("ab") as output:
        async for block in request.stream():
            written += len(block)
            if current_size + written > meta["total_size"] or current_size + written > MAX_IMAGE_BYTES:
                raise HTTPException(413, "上传数据超过声明大小或 20 GiB 上限")
            await asyncio.to_thread(output.write, block)
    return {"upload_id": upload_id, "offset": current_size + written}


@router.post("/api/platform/images/uploads/{upload_id}/complete")
async def complete_chunk_upload(request: Request, upload_id: str, x_storage_pool: str = Header(default=""),
                                x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if not re.fullmatch(r"[0-9a-f]{24}", upload_id):
        raise HTTPException(400, "无效的上传会话")
    active_pool = int(x_storage_pool) if x_storage_pool.isdigit() else _default_pool_id()
    base_dir, _ = _pool_dirs(active_pool)
    meta_path = base_dir / "images" / f".chunk-{upload_id}.meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "上传会话不存在或已过期")
    meta = json.loads(meta_path.read_text())
    part_path = base_dir / "images" / f".chunk-{upload_id}.upload{meta['ext']}"
    if not part_path.is_file() or part_path.stat().st_size != meta["total_size"]:
        raise HTTPException(409, "文件尚未上传完整，请继续续传")
    meta_path.unlink(missing_ok=True)
    return await _ingest_staged_file(meta["filename"], part_path, active_pool)


def _link_or_copy(src: Path, dst: Path) -> None:
    if dst.is_file():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _extract_winpe(iso: Path, target: Path, sha: str) -> str | None:
    """Copy WinPE boot files (and full ISO tree when install.wim/esd is present) out of a WinPE or Windows ISO."""
    def _list_iso(extra: list[str]) -> tuple[int, dict[str, str]]:
        res = subprocess.run(["7z", "l", "-slt", "-ba", *extra, str(iso)], capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            return res.returncode, {}
        items: dict[str, str] = {}
        for line in res.stdout.splitlines():
            if line.startswith("Path = "):
                actual = line[7:].strip()
                items.setdefault(actual.replace("\\", "/").lstrip("/").lower(), actual)
        return 0, items

    def _match_winpe(items: dict[str, str]) -> dict[str, str]:
        return {name: items[inner] for name, inner in WINPE_FILES.items() if inner in items}

    def _has_winpe(matched: dict[str, str]) -> bool:
        return "boot.wim" in matched and "boot.sdi" in matched and bool({"bcd-bios", "bcd-efi"} & matched.keys())

    extra_args: list[str] = []
    rc, paths = _list_iso(extra_args)
    found = _match_winpe(paths) if rc == 0 else {}
    if not _has_winpe(found):
        udf_rc, udf_paths = _list_iso(["-tudf"])
        udf_found = _match_winpe(udf_paths) if udf_rc == 0 else {}
        if _has_winpe(udf_found):
            extra_args, rc, paths, found = ["-tudf"], udf_rc, udf_paths, udf_found
    if rc != 0:
        raise HTTPException(422, "无法读取 ISO 目录，请确认文件完整")
    if not _has_winpe(found):
        raise HTTPException(422, "ISO 不是 Ubuntu Server live ISO，也缺少 WinPE 所需的 "
                                 "sources/boot.wim、boot/boot.sdi 和 BCD")
    install_inner = None
    install_out = None
    for inner, out_name in (("sources/install.wim", "install.wim"), ("sources/install.esd", "install.esd")):
        if inner in paths:
            install_inner = paths[inner]
            install_out = out_name
            break
    target.mkdir(exist_ok=True)
    if install_inner and install_out:
        # Original Windows ISO: extract full ISO tree once for SMB graphical setup, then hardlink boot/WIM files (zero duplication).
        iso_root = target / "iso"
        if not (iso_root / "setup.exe").is_file() and not any(iso_root.glob("[sS]etup.exe")):
            iso_root.mkdir(exist_ok=True)
            res = subprocess.run(["7z", "x", "-y", *extra_args, f"-o{iso_root}", str(iso)],
                                 capture_output=True, text=True, timeout=1800)
            if res.returncode != 0:
                raise HTTPException(422, "解压 Windows 原版 ISO 失败")
        extracted_map = {p.relative_to(iso_root).as_posix().lower(): p for p in iso_root.rglob("*") if p.is_file()}
        for name, inner in WINPE_FILES.items():
            if inner in extracted_map:
                _link_or_copy(extracted_map[inner], target / name)
        wim_src = extracted_map.get(install_inner.replace("\\", "/").lstrip("/").lower())
        if not wim_src:
            raise HTTPException(422, f"无法定位 {install_inner}")
        _link_or_copy(wim_src, target / install_out)
        return f"winpe/{sha}/{install_out}"
    for name, actual in found.items():
        dest = target / name
        if dest.is_file():
            continue
        with tempfile.TemporaryDirectory(dir=target) as scratch:
            result = subprocess.run(["7z", "e", "-y", *extra_args, f"-o{scratch}", str(iso), actual],
                                    capture_output=True, text=True, timeout=1800)
            extracted = [p for p in Path(scratch).iterdir() if p.is_file()]
            if result.returncode != 0 or len(extracted) != 1:
                raise HTTPException(422, f"无法从 ISO 提取 {actual}")
            extracted[0].replace(dest)
    return None


def _mok_dir() -> Path:
    return DATA.parent / "mok"


def _mok_key_path() -> Path:
    return _mok_dir() / "ppp-mok.key"


def _mok_cert_path() -> Path:
    return _mok_dir() / "ppp-mok.crt"


def _mok_der_path() -> Path:
    return _mok_dir() / "ppp-mok.der"


def _mok_public_dir() -> Path:
    return DATA / "mok"


def _rebuild_mok_initrd(base_initrd: Path, der_bytes: bytes, dest: Path) -> None:
    """Replace /ppp-mok.der inside a gzipped SVR4 newc cpio initrd without external tools."""
    raw = gzip.decompress(base_initrd.read_bytes())
    out = bytearray()
    pos = 0
    replaced = False
    while pos + 110 <= len(raw) and raw[pos:pos + 6] == b"070701":
        namesize = int(raw[pos + 94:pos + 102], 16)
        filesize = int(raw[pos + 54:pos + 62], 16)
        name_bytes = raw[pos + 110:pos + 110 + namesize]
        name = name_bytes.rstrip(b"\x00").decode("utf-8", errors="ignore")
        name_end = (pos + 110 + namesize + 3) & ~3
        data_end = (name_end + filesize + 3) & ~3
        if name.lstrip("./") == "ppp-mok.der":
            header = bytearray(raw[pos:pos + 110])
            header[54:62] = f"{len(der_bytes):08x}".encode("ascii")
            out.extend(header)
            out.extend(raw[pos + 110:name_end])
            out.extend(der_bytes)
            pad = (-len(der_bytes)) & 3
            if pad:
                out.extend(b"\x00" * pad)
            replaced = True
        else:
            out.extend(raw[pos:data_end])
        pos = data_end
        if name == "TRAILER!!!":
            break
    if not replaced:
        raise ValueError("base mok-enroll.initrd 缺少 ppp-mok.der")
    rem = len(out) % 512
    if rem:
        out.extend(b"\x00" * (512 - rem))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(gzip.compress(bytes(out), compresslevel=6))
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def _ensure_mok_assets(bootfiles_src: Path | None = None) -> None:
    """Auto-generate per-host MOK key/cert on first startup and publish signed UEFI boot assets."""
    src_dir = bootfiles_src or BOOTFILES_SRC
    mok_dir = _mok_dir()
    mok_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(mok_dir, 0o700)
    except OSError:
        pass
    key = _mok_key_path()
    cert = _mok_cert_path()
    der = _mok_der_path()
    if not (key.is_file() and cert.is_file()):
        tmp_key = mok_dir / f".ppp-mok.{secrets.token_hex(4)}.key"
        tmp_cert = mok_dir / f".ppp-mok.{secrets.token_hex(4)}.crt"
        try:
            subprocess.run(
                [
                    "openssl", "req", "-new", "-x509", "-newkey", "rsa:2048",
                    "-nodes", "-days", "3650", "-subj", "/CN=PxeHub MOK/",
                    "-keyout", str(tmp_key), "-out", str(tmp_cert),
                ],
                check=True, capture_output=True, text=True, timeout=60,
            )
            os.chmod(tmp_key, 0o600)
            tmp_key.replace(key)
            tmp_cert.replace(cert)
            der.unlink(missing_ok=True)
        finally:
            tmp_key.unlink(missing_ok=True)
            tmp_cert.unlink(missing_ok=True)
    else:
        try:
            os.chmod(key, 0o600)
        except OSError:
            pass
    if not der.is_file() or der.stat().st_mtime < cert.stat().st_mtime:
        tmp_der = mok_dir / f".ppp-mok.{secrets.token_hex(4)}.der"
        try:
            subprocess.run(
                ["openssl", "x509", "-in", str(cert), "-outform", "DER", "-out", str(tmp_der)],
                check=True, capture_output=True, text=True, timeout=30,
            )
            tmp_der.replace(der)
        finally:
            tmp_der.unlink(missing_ok=True)

    cert_sha = hashlib.sha256(cert.read_bytes()).hexdigest()
    pub = _mok_public_dir()
    pub.mkdir(parents=True, exist_ok=True)
    stamp = pub / ".cert.sha256"
    signed_ipxe = pub / "ipxe-signed.efi"
    enroll_initrd = pub / "mok-enroll.initrd"
    if (
        stamp.is_file()
        and stamp.read_text().strip() == cert_sha
        and (pub / "ppp-mok.crt").is_file()
        and (pub / "ppp-mok.der").is_file()
        and (not (src_dir / "ipxe.efi").is_file() or signed_ipxe.is_file())
        and (not (src_dir / "mok-enroll.initrd").is_file() or enroll_initrd.is_file())
    ):
        return
    shutil.copy2(cert, pub / "ppp-mok.crt")
    shutil.copy2(der, pub / "ppp-mok.der")
    if (src_dir / "ipxe.efi").is_file() and shutil.which("sbsign"):
        tmp_efi = pub / f".ipxe-signed.{secrets.token_hex(4)}.efi"
        try:
            res = subprocess.run(
                ["sbsign", "--key", str(key), "--cert", str(cert), "--output", str(tmp_efi), str(src_dir / "ipxe.efi")],
                capture_output=True, text=True, timeout=60,
            )
            if res.returncode == 0 and tmp_efi.is_file():
                tmp_efi.replace(signed_ipxe)
        finally:
            tmp_efi.unlink(missing_ok=True)
    if (src_dir / "mok-enroll.initrd").is_file():
        _rebuild_mok_initrd(src_dir / "mok-enroll.initrd", der.read_bytes(), enroll_initrd)
    stamp.write_text(cert_sha + "\n")


def _sign_kernel_mok(vmlinuz: Path) -> bool:
    """Sign non-Ubuntu Linux kernel with PxeHub MOK key for UEFI Secure Boot."""
    mok_key, mok_cert = _mok_key_path(), _mok_cert_path()
    if not (mok_key.is_file() and mok_cert.is_file()) and BOOTFILES_SRC.is_dir():
        _ensure_mok_assets()
    if not (vmlinuz.is_file() and mok_key.is_file() and mok_cert.is_file() and shutil.which("sbsign")):
        return False
    signed = vmlinuz.with_name(f".{vmlinuz.name}.{secrets.token_hex(4)}.signed")
    try:
        res = subprocess.run(
            ["sbsign", "--key", str(mok_key), "--cert", str(mok_cert), "--output", str(signed), str(vmlinuz)],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and signed.is_file():
            signed.replace(vmlinuz)
            return True
    finally:
        signed.unlink(missing_ok=True)
    return False


def _inspect_iso_paths(iso: Path) -> tuple[list[str], dict[str, str]]:
    """Return (extra_7z_args, {lowercase_posix_path: actual_path}) for an ISO image."""
    for extra in ([], ["-tudf"]):
        res = subprocess.run(["7z", "l", "-slt", "-ba", *extra, str(iso)], capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            continue
        items: dict[str, str] = {}
        for line in res.stdout.splitlines():
            if line.startswith("Path = "):
                actual = line[7:].strip()
                items.setdefault(actual.replace("\\", "/").lstrip("/").lower(), actual)
        if items:
            return extra, items
    return [], {}


def _extract_full_iso(iso: Path, iso_root: Path, extra_args: list[str] | None = None) -> dict[str, Path]:
    iso_root.mkdir(parents=True, exist_ok=True)
    if iso.is_file():
        need = iso.stat().st_size
        free = shutil.disk_usage(iso_root.parent).free
        if free < need:
            raise HTTPException(
                422,
                f"存储池剩余空间不足：解压需约 {need / (1024**3):.1f} GiB，当前仅剩 {free / (1024**3):.1f} GiB（请清理空间、扩容或改用 boot.iso）",
            )
    res = subprocess.run(["7z", "x", "-y", *(extra_args or []), f"-o{iso_root}", str(iso)],
                         capture_output=True, text=True, timeout=1800)
    if res.returncode != 0:
        detail = next((ln.strip() for ln in reversed((res.stderr or res.stdout or "").splitlines()) if ln.strip()), "")
        suffix = f"（{detail[:160]}）" if detail else ""
        raise HTTPException(422, f"解压 ISO 目录失败，请确认镜像完整且存储池空间充足{suffix}")
    return {p.relative_to(iso_root).as_posix().lower(): p for p in iso_root.rglob("*") if p.is_file()}


def _detect_debian_kali_codename(iso: Path, paths: dict[str, str], original: str) -> tuple[str, str]:
    info_text = original
    disk_info = paths.get(".disk/info")
    if disk_info:
        with tempfile.TemporaryDirectory() as scratch:
            res = subprocess.run(["7z", "e", "-y", f"-o{scratch}", str(iso), disk_info],
                                 capture_output=True, text=True, timeout=60)
            info_file = Path(scratch) / "info"
            if res.returncode == 0 and info_file.is_file():
                info_text = info_file.read_text(errors="ignore")
    low = (info_text + " " + original).lower()
    if "kali" in low:
        return "kali", "kali-rolling"
    for name in ("trixie", "bookworm", "bullseye", "forky", "sid"):
        if name in low:
            return "debian", name
    if re.search(r"\b13(?:\.\d+)?\b", low):
        return "debian", "trixie"
    if re.search(r"\b12(?:\.\d+)?\b", low):
        return "debian", "bookworm"
    if re.search(r"\b11(?:\.\d+)?\b", low):
        return "debian", "bullseye"
    return "debian", "bookworm"


def _fetch_debian_kali_netboot(kind: str, codename: str, target: Path) -> None:
    """Download official Debian/Kali netboot kernel & initrd.gz (supports HTTP preseed & apt repo)."""
    import urllib.request
    if kind == "kali":
        bases = [
            "https://mirrors.tuna.tsinghua.edu.cn/kali/dists/kali-rolling/main/installer-amd64/current/images/netboot/debian-installer/amd64",
            "https://http.kali.org/kali/dists/kali-rolling/main/installer-amd64/current/images/netboot/debian-installer/amd64",
        ]
    else:
        bases = [
            f"https://mirrors.tuna.tsinghua.edu.cn/debian/dists/{codename}/main/installer-amd64/current/images/netboot/debian-installer/amd64",
            f"https://deb.debian.org/debian/dists/{codename}/main/installer-amd64/current/images/netboot/debian-installer/amd64",
        ]
    last_err = ""
    for base_url in bases:
        try:
            for remote_name, local_name in (("linux", "vmlinuz"), ("initrd.gz", "initrd")):
                dest = target / local_name
                if dest.is_file() and dest.stat().st_size > 1024 * 1024:
                    continue
                req = urllib.request.Request(f"{base_url}/{remote_name}", headers={"User-Agent": "PxeHub/0.0.2"})
                with urllib.request.urlopen(req, timeout=180) as resp, dest.open("wb") as out:
                    shutil.copyfileobj(resp, out, 1024 * 1024)
            return
        except Exception as exc:
            last_err = str(exc)
            for name in ("vmlinuz", "initrd"):
                (target / name).unlink(missing_ok=True)
    raise HTTPException(422, f"下载 {kind} ({codename}) netboot 引导文件失败，请检查服务器外网连通性：{last_err[:120]}")


async def _extract_ubuntu(final: Path, sha: str, linux_dir: Path | None = None, rel_prefix: str = "") -> tuple[str, str]:
    target = (linux_dir or LINUX) / sha
    target.mkdir(parents=True, exist_ok=True)
    for source, name in (("/casper/vmlinuz", "vmlinuz"), ("/casper/initrd", "initrd")):
        dest = target / name
        if not dest.exists():
            result = await asyncio.to_thread(subprocess.run,
                ["xorriso", "-osirrox", "on", "-indev", str(final), "-extract", source, str(dest)],
                capture_output=True, text=True, timeout=180)
            if result.returncode != 0 or not dest.is_file():
                shutil.rmtree(target, ignore_errors=True)
                raise HTTPException(422, f"ISO 缺少 {source}，请确认是 Ubuntu Server 原版镜像")
    source_list = target / "install-sources.yaml"
    if not source_list.exists():
        result = await asyncio.to_thread(subprocess.run,
            ["xorriso", "-osirrox", "on", "-indev", str(final), "-extract",
             "/casper/install-sources.yaml", str(source_list)],
            capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            source_list.unlink(missing_ok=True)
    return f"{rel_prefix}linux/{sha}/vmlinuz", f"{rel_prefix}linux/{sha}/initrd"


async def _finalize_staged_image(original: str, ext: str, staged: Path, active_pool: int,
                                 sha: str, size: int, header: bytes) -> dict:
    """Validate, deduplicate, extract boot assets, and record an uploaded image file."""
    base_dir, rel_prefix = _pool_dirs(active_pool)
    img_dir, linux_dir, winpe_dir = base_dir / "images", base_dir / "linux", base_dir / "winpe"
    for d in (img_dir, linux_dir, winpe_dir):
        d.mkdir(parents=True, exist_ok=True)
    final = None
    try:
        if size < 10 * 1024 * 1024:
            raise HTTPException(422, "镜像文件过小")
        if ext in (".wim", ".esd") and header not in WIM_MAGIC:
            raise HTTPException(422, "文件头不是有效的 WIM/ESD 镜像")
        with store.connect() as db:
            existing = db.execute("SELECT id,kind,path,storage_pool_id FROM pxe_images WHERE sha256=?", (sha,)).fetchone()
        if existing:
            return {"id": existing["id"], "sha256": sha, "kind": existing["kind"], "size": size,
                    "storage_pool_id": existing["storage_pool_id"], "deduplicated": True,
                    "host_path": f"/opt/ppp/generator/data/platform/{existing['path']}"}
        kernel = initrd = boot_dir = wim_path = boot_mode = None
        if ext in (".wim", ".esd"):
            final = img_dir / f"{sha}{ext}"
            if final.exists():
                staged.unlink(missing_ok=True)
            else:
                staged.replace(final)
            rel_img_path = f"{rel_prefix}images/{sha}{ext}"
            kind = "wim"
            wim_path = rel_img_path
        else:
            extra_args, paths = await asyncio.to_thread(_inspect_iso_paths, staged)
            has_ubuntu = ("casper/vmlinuz" in paths and "casper/initrd" in paths) or bool(UBUNTU_ISO_RE.search(original))
            has_winpe = ("sources/boot.wim" in paths and "boot/boot.sdi" in paths and bool({"boot/bcd", "efi/microsoft/boot/bcd"} & paths.keys()))
            has_anaconda = "images/pxeboot/vmlinuz" in paths and "images/pxeboot/initrd.img" in paths
            has_arch = "arch/boot/x86_64/vmlinuz-linux" in paths and "arch/boot/x86_64/initramfs-linux.img" in paths
            live_vmlinuz = next((k for k in sorted(paths) if re.fullmatch(r"live/vmlinuz.*", k) and not k.endswith(".old")), None)
            live_initrd = next((k for k in sorted(paths) if re.fullmatch(r"live/initrd(?:\.img|\.lz)?.*", k) and not k.endswith(".old")), None)
            has_live = bool("live/filesystem.squashfs" in paths and live_vmlinuz and live_initrd)
            has_deb_net = "install.amd/vmlinuz" in paths and ("install.amd/initrd.gz" in paths or "install.amd/gtk/initrd.gz" in paths)
            low_name = original.lower()

            if has_ubuntu:
                final = img_dir / f"{sha}{ext}"
                if final.exists():
                    staged.unlink(missing_ok=True)
                else:
                    staged.replace(final)
                rel_img_path = f"{rel_prefix}images/{sha}{ext}"
                kind = "ubuntu"
                boot_mode = "ubuntu"
                kernel, initrd = await _extract_ubuntu(final, sha, linux_dir=linux_dir, rel_prefix=rel_prefix)
            elif has_winpe:
                # Windows ISO / WinPE ISO: extract boot files & ISO tree directly from staged,
                # then let finally remove staged so we never store a redundant second copy of the .iso.
                try:
                    extracted_wim = await asyncio.to_thread(_extract_winpe, staged, winpe_dir / sha, sha)
                    wim_path = f"{rel_prefix}{extracted_wim}" if extracted_wim else None
                except Exception:
                    shutil.rmtree(winpe_dir / sha, ignore_errors=True)
                    raise
                kind = "windows_iso" if wim_path else "winpe"
                boot_dir = f"{rel_prefix}winpe/{sha}"
                rel_img_path = boot_dir
            elif has_anaconda or has_arch or has_live:
                target = linux_dir / sha
                iso_root = target / "iso"
                try:
                    extracted = await asyncio.to_thread(_extract_full_iso, staged, iso_root, extra_args)
                    if has_anaconda:
                        k_rel, i_rel = "images/pxeboot/vmlinuz", "images/pxeboot/initrd.img"
                        kind = "uos" if ("uos" in low_name or "uniontech" in low_name) else "centos"
                        boot_mode = "anaconda"
                    elif has_arch:
                        k_rel, i_rel = "arch/boot/x86_64/vmlinuz-linux", "arch/boot/x86_64/initramfs-linux.img"
                        kind = "arch"
                        boot_mode = "arch"
                    else:
                        k_rel, i_rel = live_vmlinuz, live_initrd
                        kind = (
                            "uos" if ("uos" in low_name or "uniontech" in low_name)
                            else "deepin" if "deepin" in low_name
                            else "kali" if "kali" in low_name
                            else "debian"
                        )
                        boot_mode = "live_nfs"
                    _link_or_copy(extracted[k_rel], target / "vmlinuz")
                    _link_or_copy(extracted[i_rel], target / "initrd")
                    await asyncio.to_thread(_sign_kernel_mok, target / "vmlinuz")
                except Exception:
                    shutil.rmtree(target, ignore_errors=True)
                    raise
                kernel = f"{rel_prefix}linux/{sha}/vmlinuz"
                initrd = f"{rel_prefix}linux/{sha}/initrd"
                rel_img_path = f"{rel_prefix}linux/{sha}/iso"
            elif has_deb_net:
                target = linux_dir / sha
                target.mkdir(parents=True, exist_ok=True)
                try:
                    kind, codename = await asyncio.to_thread(_detect_debian_kali_codename, staged, paths, original)
                    boot_mode = "netboot"
                    await asyncio.to_thread(_fetch_debian_kali_netboot, kind, codename, target)
                    await asyncio.to_thread(_sign_kernel_mok, target / "vmlinuz")
                except Exception:
                    shutil.rmtree(target, ignore_errors=True)
                    raise
                kernel = f"{rel_prefix}linux/{sha}/vmlinuz"
                initrd = f"{rel_prefix}linux/{sha}/initrd"
                rel_img_path = f"{rel_prefix}linux/{sha}"
            else:
                raise HTTPException(422, "无法识别该 ISO：支持 Ubuntu、CentOS 9+、Debian、Kali、Arch、Deepin、统信 UOS、Windows 与 WinPE ISO")
        wim_indexes = None
        if wim_path:
            wim_indexes = json.dumps(await asyncio.to_thread(_inspect_wim_indexes, DATA / wim_path))
        deduplicated = False
        with store.connect() as db:
            existing = db.execute("SELECT id,kind,path,storage_pool_id FROM pxe_images WHERE sha256=?", (sha,)).fetchone()
            if existing:
                image_id = existing["id"]
                kind = existing["kind"]
                rel_img_path = existing["path"]
                active_pool = existing["storage_pool_id"]
                deduplicated = True
            else:
                cur = db.execute("""INSERT INTO pxe_images(name,kind,boot_mode,path,sha256,size,kernel_path,initrd_path,boot_dir,wim_path,wim_indexes,storage_pool_id,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (original, kind, boot_mode, rel_img_path, sha, size, kernel, initrd,
                                                          boot_dir, wim_path, wim_indexes, active_pool, int(time.time())))
                image_id = cur.lastrowid
        final = None
        _sync_wim_share()
        if not deduplicated:
            store.audit("pxe_import_image", f"image={image_id} kind={kind} pool={active_pool} sha256={sha}")
        return {"id": image_id, "sha256": sha, "kind": kind, "size": size, "storage_pool_id": active_pool,
                "deduplicated": deduplicated, "host_path": f"/opt/ppp/generator/data/platform/{rel_img_path}"}
    except Exception as exc:
        err_msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
        store.audit("pxe_import_image_failed", f"name={original} pool={active_pool} error={err_msg}")
        print(f"[image-ingest-failed] name={original} pool={active_pool} error={err_msg}", flush=True)
        raise
    finally:
        staged.unlink(missing_ok=True)
        if final is not None:
            with store.connect() as db:
                owned = db.execute("SELECT 1 FROM pxe_images WHERE path=?", (f"{rel_prefix}images/{final.name}",)).fetchone()
            if not owned:
                final.unlink(missing_ok=True)


async def _ingest_image(filename: str, chunks, pool_id: int | None = None) -> dict:
    original = Path(filename).name
    ext = Path(original).suffix.lower()
    if ext not in (".iso", ".wim", ".esd") or not re.fullmatch(r"[A-Za-z0-9.() _+\-]{4,180}", original):
        msg = "请选择名称规范的 ISO / WIM / ESD 文件（英文、数字、点、括号、空格、下划线、加号或连字符）"
        store.audit("pxe_import_image_failed", f"name={original} error={msg}")
        raise HTTPException(422, msg)
    active_pool = _default_pool_id() if pool_id is None else pool_id
    base_dir, _ = _pool_dirs(active_pool)
    img_dir = base_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    temp = img_dir / f".{secrets.token_hex(12)}.upload{ext}"
    digest = hashlib.sha256()
    size = 0
    header = bytearray()
    try:
        with temp.open("xb") as output:
            pending = bytearray()
            async for chunk in chunks:
                if len(header) < 8:
                    header.extend(chunk[:8 - len(header)])
                size += len(chunk)
                if size > MAX_IMAGE_BYTES:
                    raise HTTPException(413, "镜像超过 20 GiB 上限")
                pending.extend(chunk)
                if len(pending) >= 4 * 1024 * 1024:
                    block = bytes(pending)
                    pending.clear()
                    digest.update(block)
                    await asyncio.to_thread(output.write, block)
            if pending:
                block = bytes(pending)
                digest.update(block)
                await asyncio.to_thread(output.write, block)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        err_msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
        store.audit("pxe_import_image_failed", f"name={original} pool={active_pool} error={err_msg}")
        raise
    return await _finalize_staged_image(original, ext, temp, active_pool, digest.hexdigest(), size, bytes(header))


async def _ingest_staged_file(filename: str, staged: Path, active_pool: int) -> dict:
    """Finalize an already-uploaded temporary file (used by chunked resumable upload)."""
    original = Path(filename).name
    ext = Path(original).suffix.lower()
    def _hash_and_header() -> tuple[str, int, bytes]:
        h = hashlib.sha256()
        hdr = b""
        total = 0
        with staged.open("rb") as f:
            while buf := f.read(4 * 1024 * 1024):
                if not hdr:
                    hdr = buf[:8]
                total += len(buf)
                h.update(buf)
        return h.hexdigest(), total, hdr

    try:
        sha, size, header = await asyncio.to_thread(_hash_and_header)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    return await _finalize_staged_image(original, ext, staged, active_pool, sha, size, header)


@router.delete("/api/platform/images/{image_id}")
def delete_image(request: Request, image_id: int, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    moved = []
    with store.connect() as db:
        row = db.execute("SELECT id,name,sha256,path,kernel_path,boot_dir FROM pxe_images WHERE id=?", (image_id,)).fetchone()
        if not row:
            raise HTTPException(404, "镜像不存在")
        used = db.execute("SELECT COUNT(*) FROM pxe_profiles WHERE image_id=? OR winpe_image_id=?",
                          (image_id, image_id)).fetchone()[0]
        if used:
            raise HTTPException(409, f"镜像仍被 {used} 个启动配置引用，请先处理关联")
        shared = db.execute("SELECT COUNT(*) FROM pxe_images WHERE sha256=? AND id<>?", (row["sha256"], image_id)).fetchone()[0]
        try:
            if not shared:
                candidates = []
                if row["path"]:
                    candidates.append(DATA / row["path"])
                if row["kernel_path"]:
                    candidates.append((DATA / row["kernel_path"]).parent)
                if row["boot_dir"]:
                    candidates.append(DATA / row["boot_dir"])
                for legacy in (IMAGES / f"{row['sha256']}.iso", IMAGES / f"{row['sha256']}.wim",
                               IMAGES / f"{row['sha256']}.esd", LINUX / row["sha256"], WINPE / row["sha256"]):
                    if legacy not in candidates:
                        candidates.append(legacy)
                for source in candidates:
                    if source.exists():
                        trash = source.with_name(f".deleting-{image_id}-{secrets.token_hex(8)}")
                        source.replace(trash)
                        moved.append((source, trash))
            db.execute("DELETE FROM pxe_images WHERE id=?", (image_id,))
        except Exception:
            for source, trash in reversed(moved):
                trash.replace(source)
            raise
    for _, trash in moved:
        if trash.is_dir():
            shutil.rmtree(trash)
        else:
            trash.unlink()
    _sync_wim_share()
    store.audit("pxe_delete_image", f"image={image_id} sha256={row['sha256']}")
    return {"id": image_id, "deleted": True}


def _parse_inf_class(path: Path) -> str:
    """Inspect a Windows .inf [Version] section and classify into storage/network/graphics/other."""
    raw = path.read_bytes()[:65536]
    text = ""
    if raw.startswith(b"\xff\xfe"):
        text = raw.decode("utf-16-le", errors="ignore")
    elif raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16-be", errors="ignore")
    elif raw.count(b"\x00") > len(raw) // 6:
        text = raw.decode("utf-16-le", errors="ignore")
    else:
        text = raw.decode("utf-8", errors="ignore")
    in_version = False
    drv_class = ""
    drv_guid = ""
    for line in text.splitlines():
        clean = line.split(";", 1)[0].strip()
        if not clean:
            continue
        if clean.startswith("[") and clean.endswith("]"):
            in_version = clean[1:-1].strip().lower() == "version"
            continue
        if in_version and "=" in clean:
            k, v = [part.strip().strip('"').lower() for part in clean.split("=", 1)]
            if k == "class":
                drv_class = v
            elif k == "classguid":
                drv_guid = v
    if drv_class in _INF_STORAGE_CLASSES or drv_guid in _INF_STORAGE_GUIDS:
        return "storage"
    if drv_class in _INF_NET_CLASSES or drv_guid in _INF_NET_GUIDS:
        return "network"
    if drv_class in _INF_DISPLAY_CLASSES or drv_guid in _INF_DISPLAY_GUIDS:
        return "graphics"
    return "other"


def _capture_wim(source_dir: Path, out_wim: Path) -> None:
    """Pack a directory tree into a standard WIM archive extractable by WinPE's built-in dism.exe."""
    out_wim.unlink(missing_ok=True)
    result = subprocess.run(
        ["wimlib-imagex", "capture", str(source_dir), str(out_wim), "drivers", "--compress=LZX", "--quiet"],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0 or not out_wim.is_file():
        raise HTTPException(500, "打包 WIM 驱动镜像失败：" + (result.stderr.strip() or "unknown error"))


def _process_driver_archive(archive: Path, target_dir: Path) -> dict:
    """Extract driver archive, classify .inf files, build full.wim and WinPE-only winpe.wim."""
    with tempfile.TemporaryDirectory() as scratch:
        extract_root = Path(scratch) / "extracted"
        extract_root.mkdir()
        result = subprocess.run(["7z", "x", "-y", f"-o{extract_root}", str(archive)],
                                capture_output=True, text=True, timeout=300)
        if result.returncode != 0:
            raise HTTPException(422, "无法解压驱动压缩包，请确认是有效的 .zip 或 .7z 文件")
        counts = {"storage": 0, "network": 0, "graphics": 0, "other": 0}
        inf_classes: dict[Path, str] = {}
        all_files: list[Path] = []
        for path in sorted(extract_root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel_parts = path.relative_to(extract_root).parts
            if any(part == "__MACOSX" or part.startswith("._") for part in rel_parts):
                continue
            if path.suffix.lower() == ".pdb":
                continue
            all_files.append(path)
            if path.suffix.lower() == ".inf":
                cat = _parse_inf_class(path)
                inf_classes[path] = cat
                counts[cat] += 1
        inf_total = sum(counts.values())
        if inf_total == 0:
            raise HTTPException(422, "压缩包内未找到任何 .inf 驱动文件")
        target_dir.mkdir(parents=True, exist_ok=True)
        full_stage = Path(scratch) / "full_stage"
        full_stage.mkdir()
        for path in all_files:
            dest = full_stage / path.relative_to(extract_root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
        full_wim = target_dir / "full.wim"
        _capture_wim(full_stage, full_wim)
        # Build WinPE WIM containing storage & network .inf files plus companion non-.inf files in their directories.
        winpe_dirs = {p.parent for p, cat in inf_classes.items() if cat in ("storage", "network")}
        winpe_wim = target_dir / "winpe.wim"
        has_winpe = False
        if winpe_dirs:
            winpe_stage = Path(scratch) / "winpe_stage"
            winpe_stage.mkdir()
            for path in all_files:
                if path.parent not in winpe_dirs:
                    continue
                if path.suffix.lower() == ".inf" and inf_classes.get(path) not in ("storage", "network"):
                    continue
                dest = winpe_stage / path.relative_to(extract_root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
                has_winpe = True
            if has_winpe:
                _capture_wim(winpe_stage, winpe_wim)
                if winpe_wim.stat().st_size > MAX_WINPE_DRIVER_BYTES:
                    winpe_wim.unlink(missing_ok=True)
                    has_winpe = False
        return {
            "full_size": full_wim.stat().st_size,
            "has_winpe": has_winpe,
            "inf_total": inf_total,
            **counts,
        }


async def _ingest_driver(filename: str, chunks, *, name: str = "", scope: str = "both",
                         target_os: str = "all", model_match: str = "") -> dict:
    original = Path(filename).name
    ext = Path(original).suffix.lower()
    if ext not in (".zip", ".7z") or not re.fullmatch(r"[A-Za-z0-9.() _+\-]{4,180}", original):
        raise HTTPException(422, "请上传名称规范的 .zip 或 .7z 驱动压缩包")
    if scope not in ("both", "winpe", "target"):
        raise HTTPException(422, "驱动作用阶段无效")
    if target_os not in ("all", "windows10", "windows11", "windows_server"):
        raise HTTPException(422, "适用系统无效")
    clean_name = (name.strip() or Path(original).stem)[:100]
    clean_model = model_match.strip()[:200]
    temp = DRIVERS / f".{secrets.token_hex(12)}.upload"
    digest = hashlib.sha256()
    size = 0
    try:
        with temp.open("xb") as output:
            pending = bytearray()
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_DRIVER_BYTES:
                    raise HTTPException(413, "驱动包超过 2 GiB 上限")
                pending.extend(chunk)
                if len(pending) >= 4 * 1024 * 1024:
                    block = bytes(pending)
                    pending.clear()
                    digest.update(block)
                    await asyncio.to_thread(output.write, block)
            if pending:
                block = bytes(pending)
                digest.update(block)
                await asyncio.to_thread(output.write, block)
        if size < 100:
            raise HTTPException(422, "驱动压缩包为空或过小")
        sha = digest.hexdigest()
        target_dir = DRIVERS / sha
        stats = await asyncio.to_thread(_process_driver_archive, temp, target_dir)
        full_rel = f"drivers/{sha}/full.wim"
        winpe_rel = f"drivers/{sha}/winpe.wim" if stats["has_winpe"] else None
        with store.connect() as db:
            cur = db.execute("""INSERT INTO pxe_drivers(
                name,scope,target_os,model_match,sha256,size,full_path,winpe_path,
                inf_total,storage_count,network_count,graphics_count,other_count,enabled,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                (clean_name, scope, target_os, clean_model, sha, stats["full_size"], full_rel, winpe_rel,
                 stats["inf_total"], stats["storage"], stats["network"], stats["graphics"], stats["other"],
                 int(time.time())))
            driver_id = cur.lastrowid
        store.audit("pxe_import_driver", f"driver={driver_id} inf={stats['inf_total']} sha256={sha}")
        return {"id": driver_id, "name": clean_name, "sha256": sha, **stats}
    finally:
        temp.unlink(missing_ok=True)


@router.put("/api/platform/drivers/raw")
async def import_driver_raw(request: Request, x_file_name: str = Header(default=""),
                            x_driver_name: str = Header(default=""),
                            x_driver_scope: str = Header(default="both"),
                            x_driver_os: str = Header(default="all"),
                            x_driver_model: str = Header(default=""),
                            x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > MAX_DRIVER_BYTES:
        raise HTTPException(413, "驱动包超过 2 GiB 上限")
    return await _ingest_driver(
        unquote(x_file_name), request.stream(),
        name=unquote(x_driver_name), scope=x_driver_scope or "both",
        target_os=x_driver_os or "all", model_match=unquote(x_driver_model),
    )


class DriverUpdate(BaseModel):
    enabled: bool | None = None
    scope: str | None = None
    target_os: str | None = None
    model_match: str | None = None


@router.patch("/api/platform/drivers/{driver_id}")
def update_driver(request: Request, driver_id: int, payload: DriverUpdate,
                  x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    with store.connect() as db:
        row = db.execute("SELECT id,enabled,scope,target_os,model_match FROM pxe_drivers WHERE id=?",
                         (driver_id,)).fetchone()
        if not row:
            raise HTTPException(404, "驱动包不存在")
        enabled = row["enabled"] if payload.enabled is None else int(payload.enabled)
        scope = row["scope"] if payload.scope is None else payload.scope
        target_os = row["target_os"] if payload.target_os is None else payload.target_os
        model_match = row["model_match"] if payload.model_match is None else payload.model_match.strip()[:200]
        if scope not in ("both", "winpe", "target") or target_os not in ("all", "windows10", "windows11", "windows_server"):
            raise HTTPException(422, "驱动参数无效")
        db.execute("UPDATE pxe_drivers SET enabled=?,scope=?,target_os=?,model_match=? WHERE id=?",
                   (enabled, scope, target_os, model_match, driver_id))
    store.audit("pxe_update_driver", f"driver={driver_id} enabled={enabled}")
    return {"id": driver_id, "enabled": bool(enabled)}


@router.delete("/api/platform/drivers/{driver_id}")
def delete_driver(request: Request, driver_id: int, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    trash = None
    with store.connect() as db:
        row = db.execute("SELECT id,sha256 FROM pxe_drivers WHERE id=?", (driver_id,)).fetchone()
        if not row:
            raise HTTPException(404, "驱动包不存在")
        shared = db.execute("SELECT COUNT(*) FROM pxe_drivers WHERE sha256=? AND id<>?",
                            (row["sha256"], driver_id)).fetchone()[0]
        source = DRIVERS / row["sha256"]
        try:
            if not shared and source.exists():
                trash = source.with_name(f".deleting-drv-{driver_id}-{secrets.token_hex(8)}")
                source.replace(trash)
            db.execute("DELETE FROM pxe_drivers WHERE id=?", (driver_id,))
        except Exception:
            if trash and trash.exists():
                trash.replace(source)
            raise
    if trash and trash.exists():
        shutil.rmtree(trash, ignore_errors=True)
    if DRIVER_CACHE.is_dir():
        shutil.rmtree(DRIVER_CACHE, ignore_errors=True)
        DRIVER_CACHE.mkdir(parents=True, exist_ok=True)
    store.audit("pxe_delete_driver", f"driver={driver_id} sha256={row['sha256']}")
    return {"id": driver_id, "deleted": True}


def _match_drivers(target_os: str, client_model: str, stage: str) -> list[dict]:
    """Return enabled driver packs matching target OS, SMBIOS model keywords, and stage (winpe|target)."""
    allowed_scopes = ("both", stage)
    model_lower = (client_model or "").lower()
    matched = []
    for row in _driver_rows():
        if not row["enabled"] or row["scope"] not in allowed_scopes:
            continue
        if stage == "winpe" and not row["winpe_path"]:
            continue
        if row["target_os"] != "all" and target_os != "all" and row["target_os"] != target_os:
            continue
        keywords = [kw.strip().lower() for kw in row["model_match"].split(",") if kw.strip()]
        if keywords and not any(kw in model_lower for kw in keywords):
            continue
        matched.append(row)
    return matched


class ProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: str = "ubuntu"
    image_id: int
    version_id: int | None = None
    winpe_image_id: int | None = None
    firmware: str = "uefi"
    wim_index: int = Field(default=1, ge=1, le=99)
    disk_number: int = Field(default=0, ge=0, le=99)
    windows_gb: int = Field(default=0, ge=0, le=2048)


class ProfileState(BaseModel):
    enabled: bool


@router.post("/api/platform/profiles")
def create_profile(request: Request, payload: ProfileInput, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    if any(c in payload.name for c in "\r\n;\\$#"):
        raise HTTPException(422, "启动项名称不能包含换行或 iPXE 特殊字符")
    if payload.kind == "windows":
        return _create_windows_profile(payload)
    if not payload.version_id:
        raise HTTPException(422, "请选择 Linux 自动安装方案版本")
    with store.connect() as db:
        image = db.execute("SELECT kind,COALESCE(boot_mode,'') AS boot_mode,name,sha256,kernel_path FROM pxe_images WHERE id=?", (payload.image_id,)).fetchone()
        version = db.execute("SELECT data,output,sha256 FROM versions WHERE id=?", (payload.version_id,)).fetchone()
        if not image or image["kind"] not in LINUX_KINDS or not version:
            raise HTTPException(422, "请选择已导入的 Linux 镜像和有效方案版本")
        plan = store.open_plan(version["data"])
        target_sys = plan.get("system")
        if target_sys not in AUTO_LINUX_KINDS:
            raise HTTPException(422, "方案版本不是受支持的 Linux 自动安装系统")
        img_mode = image["boot_mode"] or ("ubuntu" if image["kind"] == "ubuntu" else "")
        compatible = (
            (target_sys == "ubuntu" and image["kind"] == "ubuntu")
            or (target_sys == "centos" and img_mode == "anaconda")
            or (target_sys in ("debian", "kali") and image["kind"] == target_sys and img_mode == "netboot")
            or (target_sys == "arch" and image["kind"] == "arch" and img_mode == "arch")
        )
        if not compatible:
            raise HTTPException(422, f"所选方案（{target_sys}）与镜像（{image['kind']} / {img_mode or 'legacy'}）不匹配")
        errors = renderers.validate(plan)
        if errors:
            raise HTTPException(422, "该历史版本未通过当前校验：" + "；".join(errors[:3]))
        if not version["output"]:
            raise HTTPException(422, "方案版本缺少生成文件，请重新保存方案")
        if target_sys == "ubuntu":
            if plan.get("ubuntu_version") and plan["ubuntu_version"] not in image["name"]:
                raise HTTPException(422, "方案所选 Ubuntu 版本与 ISO 文件名不一致")
            if plan.get("ubuntu_source") == "minimal":
                source_list = (
                    (DATA / image["kernel_path"]).parent / "install-sources.yaml"
                    if image["kernel_path"]
                    else LINUX / image["sha256"] / "install-sources.yaml"
                )
                try:
                    source_data = yaml.safe_load(source_list.read_text())
                except (OSError, yaml.YAMLError):
                    raise HTTPException(422, "无法核对该 ISO 的精简安装源")
                def source_ids(value):
                    if isinstance(value, dict):
                        yield value.get("id")
                        for child in value.values():
                            yield from source_ids(child)
                    elif isinstance(value, list):
                        for child in value:
                            yield from source_ids(child)
                if "ubuntu-server-minimal" not in set(source_ids(source_data)):
                    raise HTTPException(422, "该 ISO 未声明 ubuntu-server-minimal 安装源")
        cur = db.execute("""INSERT INTO pxe_profiles(name,kind,image_id,version_id,created_at,output,sha256,firmware)
            VALUES (?,?,?,?,?,?,?,?)""", (payload.name.strip(), target_sys, payload.image_id, payload.version_id,
                int(time.time()), store.seal_blob(bytes(version["output"])), version["sha256"], plan.get("firmware", "uefi")))
        profile_id = cur.lastrowid
    store.audit("pxe_create_profile", f"profile={profile_id} kind={target_sys}")
    return {"id": profile_id}


def _create_windows_profile(payload: ProfileInput) -> dict:
    with store.connect() as db:
        image = db.execute("SELECT id,kind,name,wim_path,boot_dir FROM pxe_images WHERE id=?",
                           (payload.image_id,)).fetchone()
        if not image or not image["wim_path"]:
            raise HTTPException(422, "请选择已导入的 WIM/ESD 镜像或原版 Windows ISO")
        winpe_id = payload.winpe_image_id or (image["id"] if image["boot_dir"] else None)
        if not winpe_id:
            raise HTTPException(422, "部署独立 WIM/ESD 镜像时，请选择用于启动的 WinPE 或 Windows ISO")
        winpe = db.execute("SELECT id,boot_dir FROM pxe_images WHERE id=?", (winpe_id,)).fetchone()
        if not winpe or not winpe["boot_dir"]:
            raise HTTPException(422, "所选 WinPE 镜像无效或缺少引导文件")
        firmware = payload.firmware
        version_id = 0
        output = None
        sha256 = None
        plan_data = None
        wim_index = payload.wim_index
        disk_number = payload.disk_number
        windows_gb = payload.windows_gb
        if payload.version_id:
            version = db.execute("SELECT data,output,sha256 FROM versions WHERE id=?", (payload.version_id,)).fetchone()
            if not version:
                raise HTTPException(422, "所选 Windows 方案版本不存在")
            plan = store.open_plan(version["data"])
            if plan.get("system") not in ("windows10", "windows11", "windows_server"):
                raise HTTPException(422, "所选方案版本不是 Windows 方案")
            if plan.get("disk_mode") != "wipe":
                raise HTTPException(422, "Windows 全自动部署仅支持指定磁盘清盘方案；人工选盘请直接使用原版交互安装")
            errors = renderers.validate(plan)
            if errors:
                raise HTTPException(422, "该 Windows 方案版本未通过当前校验：" + "；".join(errors[:3]))
            firmware = plan.get("firmware", "uefi")
            version_id = payload.version_id
            output = store.seal_blob(bytes(version["output"])) if version["output"] else None
            sha256 = version["sha256"]
            plan_data = version["data"]
        if firmware not in ("uefi", "bios"):
            raise HTTPException(422, "固件模式必须为 uefi 或 bios")
        cur = db.execute("""INSERT INTO pxe_profiles(
            name,kind,image_id,winpe_image_id,version_id,created_at,output,sha256,firmware,
            wim_index,disk_number,windows_gb,plan_data)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (payload.name.strip(), "windows", payload.image_id, winpe_id, version_id, int(time.time()),
             output, sha256, firmware, wim_index, disk_number, windows_gb, plan_data))
        profile_id = cur.lastrowid
    store.audit("pxe_create_profile", f"profile={profile_id} kind=windows version={version_id}")
    return {"id": profile_id}


@router.patch("/api/platform/profiles/{profile_id}")
def set_profile_state(request: Request, profile_id: int, payload: ProfileState,
                      x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    with store.connect() as db:
        row = db.execute("SELECT id FROM pxe_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "启动配置不存在")
        db.execute("UPDATE pxe_profiles SET enabled=? WHERE id=?", (int(payload.enabled), profile_id))
    store.audit("pxe_profile_state", f"profile={profile_id} enabled={payload.enabled}")
    return {"id": profile_id, "enabled": payload.enabled}


@router.delete("/api/platform/profiles/{profile_id}")
def delete_profile(request: Request, profile_id: int, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    with store.connect() as db:
        row = db.execute("SELECT id FROM pxe_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "启动配置不存在")
        db.execute("DELETE FROM pxe_profiles WHERE id=?", (profile_id,))
    store.audit("pxe_delete_profile", f"profile={profile_id}")
    return {"id": profile_id, "deleted": True}


@router.get("/boot/start.ipxe", response_class=PlainTextResponse)
def start_menu(request: Request, mac: str = "00:00:00:00:00:00"):
    base = _public(request)
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    pw_enabled, _ = _boot_auth_state()
    if not pw_enabled:
        pending = _pop_pending_uefi_target(mac)
        if pending:
            return (
                "#!ipxe\n"
                f"echo Directly booting selected Windows target ({pending})...\n"
                f"chain {base}/boot/entry/{pending}.ipxe?mac={quote(mac)}&expires=0&ticket="
                "&mfr=${manufacturer:uristring}&prod=${product:uristring} || "
                f"chain {base}/boot/start.ipxe?mac={quote(mac)} || exit\n"
            )
    if pw_enabled:
        auth_base = base.replace("://", "://${username:uristring}:${password:uristring}@", 1)
        install_item = "item install Enter deployment menu (password)"
        auth_block = [
            ":auth", "set username admin", "login || goto start",
            f"chain {auth_base}/boot/auth.ipxe?mac={quote(mac)}&platform=${{platform}} || goto start",
            "goto start",
        ]
    else:
        install_item = "item install Enter deployment menu"
        auth_block = [
            ":auth",
            f"chain {base}/boot/menu.ipxe?mac={quote(mac)}&platform=${{platform}} || goto start",
            "goto start",
        ]
    return "\n".join([
        "#!ipxe", "menu Pxe Server", install_item,
        "item disk Boot local hard disk", "item cd Boot local CD/DVD",
        "choose --default disk --timeout 10000 selected || goto disk",
        "iseq ${selected} install && goto auth ||",
        "iseq ${selected} cd && goto cd ||", "goto disk",
        *auth_block,
        ":cd", "iseq ${platform} efi && exit ||",
        "sanboot --no-describe --drive 0xe0 || exit",
        ":disk", "iseq ${platform} efi && sanboot --drive 0 ||",
        "sanboot --no-describe --drive 0x80 || exit",
        ":start", f"chain {base}/boot/start.ipxe?mac={quote(mac)} || exit"
    ]) + "\n"


@router.get("/boot/auth.ipxe", response_class=PlainTextResponse)
def boot_auth(request: Request, mac: str, authorization: str = Header(default=""), platform: str = ""):
    base = _public(request)
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    if not authorization:
        return PlainTextResponse("", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Pxe Server"'})
    address = (request.client.host if request.client else "unknown") + ":" + mac.lower()
    now = int(time.time())
    with store.connect() as db:
        db.execute("DELETE FROM pxe_login_attempts WHERE created_at<?", (now - 900,))
        attempts = db.execute("SELECT COUNT(*) FROM pxe_login_attempts WHERE address=?", (address,)).fetchone()[0]
    username, password = "", ""
    if authorization.startswith("Basic "):
        try:
            username, password = base64.b64decode(authorization[6:], validate=True).decode("utf-8").split(":", 1)
        except (ValueError, UnicodeDecodeError, binascii.Error):
            pass
    password_hash = _boot_password_hash()
    valid = False
    if password_hash and attempts < 5 and username == "admin":
        try:
            valid = store.ph.verify(password_hash, password)
        except Exception:
            pass
    if not valid:
        with store.connect() as db:
            db.execute("INSERT INTO pxe_login_attempts(address,created_at) VALUES (?,?)", (address, now))
        message = "Too many attempts; wait 15 minutes" if attempts >= 5 else "Invalid PXE password"
        store.audit("pxe_login_failed", address)
        return "#!ipxe\nclear password\nclear username\necho " + message + "\nsleep 3\n" + \
            f"chain {base}/boot/start.ipxe?mac={quote(mac)} || exit\n"
    with store.connect() as db:
        db.execute("DELETE FROM pxe_login_attempts WHERE address=?", (address,))
    expires = now + 600
    ticket = _boot_ticket(mac, expires)
    store.audit("pxe_login", address)
    pending = _pop_pending_uefi_target(mac)
    if pending:
        return (
            "#!ipxe\nclear password\nclear username\n"
            f"chain {base}/boot/entry/{pending}.ipxe?mac={quote(mac)}&expires={expires}&ticket={ticket}"
            "&mfr=${manufacturer:uristring}&prod=${product:uristring} || exit\n"
        )
    return ("#!ipxe\nclear password\nclear username\n" +
            f"chain {base}/boot/menu.ipxe?mac={quote(mac)}&expires={expires}&ticket={ticket}&platform={quote(platform)} || exit\n")


def _load_menu_config() -> dict:
    try:
        with store.connect() as db:
            row = db.execute("SELECT value FROM pxe_settings WHERE key='pxe_menu_config'").fetchone()
        if row:
            data = json.loads(row["value"])
            return {
                "order": [str(x) for x in data.get("order", []) if isinstance(x, str)],
                "hidden": [str(x) for x in data.get("hidden", []) if isinstance(x, str)],
            }
    except Exception:
        pass
    return {"order": [], "hidden": []}


def _linux_iso_tag(row: dict) -> str:
    kind = row["kind"]
    mode = row.get("boot_mode") or ""
    if kind == "ubuntu":
        return "[Original ISO]"
    if mode == "anaconda":
        return "[UOS Server ISO]" if kind == "uos" else "[CentOS ISO]"
    if mode == "arch":
        return "[Arch ISO]"
    if mode == "live_nfs":
        return f"[{kind.upper()} NFS]" if kind == "uos" else f"[{kind.capitalize()} NFS]"
    if mode == "netboot":
        return f"[{kind.capitalize()} Netboot]"
    return "[Linux ISO]"


def _linux_nfs_export_path(rel_path: str) -> str:
    if rel_path.startswith("pools/"):
        return "/export/pools/" + rel_path[len("pools/"):]
    if rel_path.startswith("linux/"):
        return "/export/linux/" + rel_path[len("linux/"):]
    return "/export/" + rel_path.lstrip("/")


def _linux_original_args(row: dict, files: str, mac: str = "") -> str:
    mode = row.get("boot_mode") or ("ubuntu" if row["kind"] == "ubuntu" else "")
    if mode == "anaconda":
        return f"ip=dhcp inst.repo={files}/files/{row['path']}"
    if mode == "arch":
        bootif = f" BOOTIF=01-{mac.lower().replace(':', '-')}" if mac else ""
        return f"ip=dhcp net.ifnames=0{bootif} archisobasedir=arch archiso_http_srv={files}/files/{row['path']}/"
    if mode == "live_nfs":
        host = _smb_host()
        nfs_dir = _linux_nfs_export_path(row["path"])
        extra = " union=overlay locales=zh_CN.UTF-8" if row.get("kind") in ("deepin", "uos") else ""
        return f"boot=live components quiet{extra} ip=dhcp netboot=nfs nfsroot={host}:{nfs_dir} nfsopts=nfsvers=3,soft,timeo=100,retrans=3"
    if mode == "netboot":
        return "interface=auto ip=dhcp ---"
    return f"ip=dhcp url={files}/files/{row['path']} cloud-config-url=/dev/null"


def _linux_auto_args(kind: str, row: dict, base: str, files: str, profile_id: int,
                     mac: str, expires: int, token: str, *, for_grub: bool = False) -> str:
    mac_l = mac.lower()
    if kind == "centos":
        return f"ip=dhcp inst.repo={files}/files/{row['path']} inst.ks={base}/boot/ks/{profile_id}/{mac_l}/{expires}/{token}/ks.cfg"
    if kind in ("debian", "kali"):
        return f"auto=true priority=critical interface=auto netcfg/dhcp_timeout=60 url={base}/boot/preseed/{profile_id}/{mac_l}/{expires}/{token}/preseed.cfg ---"
    if kind == "arch":
        bootif = f" BOOTIF=01-{mac_l.replace(':', '-')}" if mac_l else ""
        return f"ip=dhcp net.ifnames=0{bootif} archisobasedir=arch archiso_http_srv={files}/files/{row['path']}/ script={base}/boot/arch/{profile_id}/{mac_l}/{expires}/{token}/install.sh"
    seed = f"{base}/boot/seed/{profile_id}/{mac_l}/{expires}/{token}/"
    ds_arg = f'"ds=nocloud-net;s={seed}"' if for_grub else f"ds=nocloud-net;s={seed}"
    return f"ip=dhcp url={files}/files/{row['path']} autoinstall {ds_arg} cloud-config-url=/dev/null"


def _collect_menu_entries(fw_filter: str = "", *, include_hidden: bool = False, include_mok: bool = True) -> list[dict]:
    """Collect all active PXE menu entries, applying saved order and visibility."""
    raw: list[dict] = []
    images = _image_rows()
    profiles = _profile_rows()
    for row in images:
        if row["kind"] in LINUX_KINDS and row["kernel_path"] and row["initrd_path"]:
            raw.append({
                "key": f"i{row['id']}",
                "kind": "ubuntu_iso" if row["kind"] == "ubuntu" else "linux_iso",
                "ref_id": row["id"],
                "label": _ipxe_label(row["name"]) or f"ISO {row['id']}",
                "grub_label": _grub_label(row["name"]) or f"ISO {row['id']}",
                "tag": _linux_iso_tag(row), "firmware": "both", "row": row,
            })
    for row in profiles:
        if row["enabled"] and row["kind"] in AUTO_LINUX_KINDS and row["image_kind"] in LINUX_KINDS:
            fw = row["firmware"] or "uefi"
            tag = "[Auto]" if row["kind"] == "ubuntu" else f"[{row['kind'].capitalize()} Auto]"
            raw.append({
                "key": f"p{row['id']}",
                "kind": "ubuntu_auto" if row["kind"] == "ubuntu" else "linux_auto",
                "ref_id": row["id"],
                "label": _ipxe_label(row["name"] if row["kind"] != "ubuntu" else row["image_name"]) or f"Linux {row['id']}",
                "grub_label": _grub_label(row["name"] or row["image_name"]) or f"Linux {row['id']}",
                "tag": tag, "firmware": fw, "row": row,
            })
    for row in images:
        if row["kind"] in ("winpe", "windows_iso") and row["boot_dir"]:
            tag = "[Windows Original]" if row["kind"] == "windows_iso" else "[WinPE]"
            raw.append({
                "key": f"i{row['id']}", "kind": row["kind"], "ref_id": row["id"],
                "label": _ipxe_label(row["name"]) or f"WinPE {row['id']}",
                "grub_label": _grub_label(row["name"]) or f"WinPE {row['id']}",
                "tag": tag, "firmware": "both", "row": row,
            })
    for row in profiles:
        if row["enabled"] and row["kind"] == "windows":
            fw = row["firmware"] or "uefi"
            tag = "[Windows Auto]" if row["version_id"] else "[Windows WIM]"
            raw.append({
                "key": f"p{row['id']}", "kind": "windows_auto" if row["version_id"] else "windows_wim",
                "ref_id": row["id"],
                "label": _ipxe_label(row["name"]) or _ipxe_label(row["image_name"]) or f"Windows {row['id']}",
                "grub_label": _grub_label(row["name"] or row["image_name"]) or f"Windows {row['id']}",
                "tag": tag, "firmware": fw, "row": row,
            })
    if include_mok:
        raw.append({
            "key": "mok", "kind": "system_mok", "ref_id": 0,
            "label": "Enroll PxeHub Secure Boot MOK Key (One-time for Windows & Non-Ubuntu Linux)",
            "grub_label": "Enroll PxeHub Secure Boot MOK Key (One-time for Windows & Non-Ubuntu Linux)",
            "tag": "[Secure Boot]", "firmware": "uefi", "row": None,
        })
    cfg = _load_menu_config()
    order_map = {k: idx for idx, k in enumerate(cfg["order"])}
    hidden_set = set(cfg["hidden"])
    ordered = sorted(
        enumerate(raw),
        key=lambda pair: (0, order_map[pair[1]["key"]]) if pair[1]["key"] in order_map else (1, pair[0]),
    )
    result = []
    for _, item in ordered:
        is_hidden = item["key"] in hidden_set
        if not include_hidden and is_hidden:
            continue
        if fw_filter and item["firmware"] != "both" and item["firmware"] != fw_filter:
            continue
        item["hidden"] = is_hidden
        result.append(item)
    return result


class PxeMenuConfigInput(BaseModel):
    order: list[str] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)


@router.get("/api/platform/pxe-menu")
def get_pxe_menu_config(request: Request):
    _auth(request)
    items = _collect_menu_entries(include_hidden=True, include_mok=True)
    return [
        {k: item[k] for k in ("key", "kind", "label", "tag", "firmware", "hidden")}
        for item in items
    ]


@router.put("/api/platform/pxe-menu")
def save_pxe_menu_config(request: Request, payload: PxeMenuConfigInput, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    clean_order = []
    seen = set()
    for k in payload.order:
        s = str(k).strip()
        if s and s not in seen and re.fullmatch(r"(i\d+|p\d+|mok)", s):
            seen.add(s)
            clean_order.append(s)
    clean_hidden = sorted({str(k).strip() for k in payload.hidden if re.fullmatch(r"(i\d+|p\d+|mok)", str(k).strip())})
    val = json.dumps({"order": clean_order, "hidden": clean_hidden})
    with store.connect() as db:
        db.execute(
            "INSERT INTO pxe_settings(key,value) VALUES ('pxe_menu_config',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (val,),
        )
    store.audit("pxe_menu_update", f"order={len(clean_order)} hidden={len(clean_hidden)}")
    items = _collect_menu_entries(include_hidden=True, include_mok=True)
    return [{k: item[k] for k in ("key", "kind", "label", "tag", "firmware", "hidden")} for item in items]


@router.post("/api/platform/pxe-menu/reset")
def reset_pxe_menu_config(request: Request, x_csrf_token: str = Header(default="")):
    _auth(request, x_csrf_token)
    with store.connect() as db:
        db.execute("DELETE FROM pxe_settings WHERE key='pxe_menu_config'")
    store.audit("pxe_menu_reset", "default")
    items = _collect_menu_entries(include_hidden=True, include_mok=True)
    return [{k: item[k] for k in ("key", "kind", "label", "tag", "firmware", "hidden")} for item in items]


@router.get("/boot/menu.ipxe", response_class=PlainTextResponse)
def menu(request: Request, mac: str = "00:00:00:00:00:00", expires: int = 0, ticket: str = "", platform: str = ""):
    base = _public(request)
    _check_boot_ticket(mac, expires, ticket)
    fw_filter = "uefi" if platform == "efi" else ("bios" if platform == "pcbios" else "")
    lines = ["#!ipxe", "menu PxeHub Boot Menu"]
    entries = _collect_menu_entries(fw_filter=fw_filter, include_hidden=False, include_mok=False)
    for item in entries:
        lines.append(f"item {item['key']} {item['label']} {item['tag']}")
    if not entries:
        lines.append("item --gap -- No visible boot entries")
    lines += ["item back Back to local boot menu", "choose selected || goto back",
              "iseq ${selected} back && goto back ||",
              "echo Booting ${selected}",
              f"chain {base}/boot/entry/${{selected}}.ipxe?mac={quote(mac)}&expires={expires}&ticket={ticket}"
              "&mfr=${manufacturer:uristring}&prod=${product:uristring} || goto back",
              ":back", f"chain {base}/boot/start.ipxe?mac={quote(mac)} || exit"]
    return "\n".join(lines) + "\n"


@router.get("/boot/entry/i{image_id}.ipxe", response_class=PlainTextResponse)
def image_script(request: Request, image_id: int, mac: str, expires: int = 0, ticket: str = "",
                 mfr: str = "", prod: str = ""):
    files = _files(request)
    _check_boot_ticket(mac, expires, ticket)
    with store.connect() as db:
        row = db.execute("""SELECT kind,COALESCE(boot_mode,'') AS boot_mode,path,kernel_path,initrd_path,boot_dir FROM pxe_images
            WHERE id=?""", (image_id,)).fetchone()
    if row and row["kind"] in ("winpe", "windows_iso") and row["boot_dir"]:
        client_model = " ".join(part.strip() for part in (mfr, prod) if part.strip())[:160]
        extra = []
        has_drv = bool(_match_drivers("all", client_model, "winpe"))
        if row["kind"] == "windows_iso":
            base = _public(request)
            extra = [
                ("winpeshl.ini", f"{base}/boot/win/pe-winpeshl.ini"),
                ("load-drv.cmd", f"{base}/boot/win/orig-setup/{image_id}.cmd?mac={quote(mac)}&expires={expires}&ticket={ticket}"),
            ]
            if has_drv:
                extra.extend([
                    ("drv.xml", f"{base}/boot/win/drv.xml"),
                    ("winpe-drv.pak", f"{base}/boot/win/pe-drv.pak?mac={quote(mac)}&expires={expires}&ticket={ticket}"
                                      f"&mfr={quote(mfr)}&prod={quote(prod)}"),
                ])
        elif has_drv:
            base = _public(request)
            extra = [
                ("winpeshl.ini", f"{base}/boot/win/pe-winpeshl.ini"),
                ("load-drv.cmd", f"{base}/boot/win/load-drv.cmd"),
                ("winpe-drv.pak", f"{base}/boot/win/pe-drv.pak?mac={quote(mac)}&expires={expires}&ticket={ticket}"
                                  f"&mfr={quote(mfr)}&prod={quote(prod)}"),
            ]
        return _winpe_script(files, row["boot_dir"], extra_initrds=extra)
    if not row or row["kind"] not in LINUX_KINDS or not row["kernel_path"] or not row["initrd_path"]:
        raise HTTPException(404, "ISO 不存在或引导文件未提取")
    args = _linux_original_args(dict(row), files, mac=mac)
    return ("#!ipxe\n" +
            f"kernel {files}/files/{row['kernel_path']} initrd=initrd {args}\n" +
            f"initrd --name initrd {files}/files/{row['initrd_path']}\nboot || shell\n")


@router.get("/boot/entry/p{profile_id}.ipxe", response_class=PlainTextResponse)
def auto_entry(request: Request, profile_id: int, mac: str, expires: int = 0, ticket: str = "",
               mfr: str = "", prod: str = ""):
    return profile_script(request, profile_id, mac, expires, ticket, mfr=mfr, prod=prod)


def _winpe_script(files: str, boot_dir: str, extra_initrds: list[tuple[str, str]] | None = None,
                  expected_platform: str | None = None) -> str:
    folder = DATA / boot_dir
    available = {name for name in WINPE_FILES if (folder / name).is_file()}
    if not {"boot.wim", "boot.sdi"} <= available or not ({"bcd-bios", "bcd-efi"} & available):
        raise HTTPException(404, "WinPE 引导文件缺失，请重新导入 ISO")
    bios_bcd = "bcd-bios" if "bcd-bios" in available else "bcd-efi"
    efi_bcd = "bcd-efi" if "bcd-efi" in available else "bcd-bios"
    url = f"{files}/files/{boot_dir}"
    # wimboot is a single BIOS/UEFI binary; only the BCD differs between firmware types.
    # Pass BOTH "--name X" (for UEFI image->name) and trailing "X" (so iPXE BIOS wraps each file in CPIO).
    lines = ["#!ipxe"]
    if expected_platform:
        lines.append(f"iseq ${{platform}} {expected_platform} || goto wrong_firmware")
    lines.extend([
        f"kernel {files}/bootfiles/wimboot || goto failed",
        "iseq ${platform} efi && goto efi_bcd ||",
        f"initrd --name BCD {url}/{bios_bcd} BCD || goto failed",
        "goto common",
        ":efi_bcd",
        f"initrd --name BCD {url}/{efi_bcd} BCD || goto failed",
        ":common",
        f"initrd --name boot.sdi {url}/boot.sdi boot.sdi || goto failed",
    ])
    for name, initrd_url in extra_initrds or ():
        lines.append(f"initrd --name {name} {initrd_url} {name} || goto failed")
    lines.extend([
        f"initrd --name boot.wim {url}/boot.wim boot.wim || goto failed",
        "boot || goto failed",
    ])
    if expected_platform:
        lines.extend([":wrong_firmware", "echo Boot mode does not match this profile", "shell"])
    lines.extend([":failed", "echo WinPE boot failed", "shell"])
    return "\n".join(lines) + "\n"


@router.get("/boot/profile/p{profile_id}.ipxe", response_class=PlainTextResponse)
def profile_script(request: Request, profile_id: int, mac: str, expires: int = 0, ticket: str = "",
                   mfr: str = "", prod: str = ""):
    base, files = _public(request), _files(request)
    _check_boot_ticket(mac, expires, ticket)
    client_model = " ".join(part.strip() for part in (mfr, prod) if part.strip())[:160]
    with store.connect() as db:
        row = db.execute("""SELECT p.enabled,COALESCE(p.kind,'ubuntu') AS kind,p.firmware,
            p.winpe_image_id,p.plan_data,i.kind AS image_kind,i.path,i.kernel_path,i.initrd_path,i.wim_path,
            w.boot_dir AS winpe_boot_dir
            FROM pxe_profiles p
            JOIN pxe_images i ON i.id=p.image_id
            LEFT JOIN pxe_images w ON w.id=p.winpe_image_id
            WHERE p.id=?""", (profile_id,)).fetchone()
        if not row or not row["enabled"]:
            raise HTTPException(404, "启动配置不存在")
        if row["kind"] == "windows":
            if not row["wim_path"] or not row["winpe_boot_dir"]:
                raise HTTPException(404, "Windows 启动配置缺少 WIM 或 WinPE 引导文件")
        elif row["kind"] not in AUTO_LINUX_KINDS or row["image_kind"] not in LINUX_KINDS:
            raise HTTPException(404, "启动配置不存在")
        now = int(time.time())
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (profile_id, mac.lower(), "menu_selected", now))
        task_id = db.execute("""INSERT INTO pxe_tasks(profile_id,client_mac,client_ip,client_model,status,started_at,updated_at)
            VALUES (?,?,?,?,?,?,?)""", (profile_id, mac.lower(), request.client.host if request and request.client else None,
                                        client_model or None, "boot_requested", now, now)).lastrowid
        _append_task_log(db, task_id, "info", "pxe", f"客户端 {mac.lower()} 选择部署配置 #{profile_id}", now)
    expected_platform = "efi" if row["firmware"] == "uefi" else "pcbios"
    if row["kind"] == "windows":
        win_exp = int(time.time()) + WIN_DEPLOY_TTL
        win_tok = _win_deploy_signature(task_id, win_exp)
        plan = store.open_plan(row["plan_data"]) if row["plan_data"] else None
        target_os = plan.get("system", "all") if plan else "all"
        extra = [
            ("winpeshl.ini", f"{base}/boot/win/winpeshl.ini"),
            ("pppfetch.exe", f"{base}/boot/win/pppfetch.exe"),
            ("deploy.cmd", f"{base}/boot/win/{task_id}/{win_exp}/{win_tok}/deploy.cmd"),
        ]
        winpe_packs = _match_drivers(target_os, client_model, "winpe")
        if plan and plan.get("windows_driver_ids"):
            wanted = set(plan["windows_driver_ids"])
            winpe_packs = [p for p in winpe_packs if p["id"] in wanted]
        if winpe_packs:
            # Must NOT end with ".wim", otherwise wimboot treats it as the boot WIM instead of injecting it.
            extra.append(("winpe-drv.pak", f"{base}/boot/win/{task_id}/{win_exp}/{win_tok}/winpe-drv.pak"))
        return _winpe_script(files, row["winpe_boot_dir"], extra_initrds=extra, expected_platform=expected_platform)
    expires = int(time.time()) + 3600
    token = _signature(profile_id, mac, expires)
    args = _linux_auto_args(row["kind"], dict(row), base, files, profile_id, mac, expires, token, for_grub=False)
    return ("#!ipxe\n" +
            f"iseq ${{platform}} {expected_platform} || goto wrong_firmware\n" +
            f"kernel {files}/files/{row['kernel_path']} initrd=initrd {args}\n" +
            f"initrd --name initrd {files}/files/{row['initrd_path']}\nboot || goto boot_failed\n" +
            ":wrong_firmware\necho Boot mode does not match this profile\nshell\n" +
            ":boot_failed\necho Boot failed\nshell\n")


def _load_linux_config_and_mark_fetched(profile_id: int, mac: str, expires: int, token: str,
                                        expected_kinds: tuple[str, ...]) -> tuple[bytes, int | None, str]:
    _check_ticket(profile_id, mac, expires, token)
    with store.connect() as db:
        row = db.execute("SELECT output,enabled,COALESCE(kind,'ubuntu') AS kind FROM pxe_profiles WHERE id=?",
                         (profile_id,)).fetchone()
        if not row or not row["enabled"] or row["kind"] not in expected_kinds:
            raise HTTPException(404)
        now = int(time.time())
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (profile_id, mac.lower(), "config_fetched", now))
        task = db.execute("SELECT id,status FROM pxe_tasks WHERE profile_id=? AND client_mac=? ORDER BY id DESC LIMIT 1",
                          (profile_id, mac.lower())).fetchone()
        if task and task["status"] == "boot_requested":
            db.execute("UPDATE pxe_tasks SET status='config_fetched',updated_at=? WHERE id=?", (now, task["id"]))
    if not row["output"]:
        raise HTTPException(409, "方案缺少已保存的输出")
    return store.open_blob(row["output"]), (task["id"] if task else None), row["kind"]


@router.get("/boot/ks/{profile_id}/{mac}/{expires}/{token}/ks.cfg", response_class=PlainTextResponse)
def serve_kickstart(profile_id: int, mac: str, expires: int, token: str):
    data, task_id, _ = _load_linux_config_and_mark_fetched(profile_id, mac, expires, token, ("centos",))
    text = data.decode("utf-8")
    with store.connect() as db:
        p_row = db.execute("""SELECT i.path AS image_path, v.data AS plan_data
            FROM pxe_profiles p
            JOIN pxe_images i ON i.id=p.image_id
            LEFT JOIN versions v ON v.id=p.version_id
            WHERE p.id=?""", (profile_id,)).fetchone()
    if p_row and p_row["image_path"]:
        iso_dir = DATA / p_row["image_path"]
        has_local_repo = (
            (iso_dir / "repodata" / "repomd.xml").is_file()
            or (iso_dir / "BaseOS" / "repodata" / "repomd.xml").is_file()
        )
        if not has_local_repo and p_row["plan_data"]:
            plan = store.open_plan(p_row["plan_data"])
            base_mirror = renderers._linux_mirror_url(plan).rstrip("/")
            repo_lines = (
                f"url --url={base_mirror}/BaseOS/x86_64/os/\n"
                f"repo --name=AppStream --baseurl={base_mirror}/AppStream/x86_64/os/"
            )
            text = text.replace("# PXEHUB_NET_REPO", repo_lines)
    if task_id:
        rep_exp = int(time.time()) + REPORT_TTL
        url = f"{_public(None)}/boot/report/{task_id}/{rep_exp}/{_report_signature(task_id, rep_exp)}"
        text = (text
                .replace("# PXEHUB_PRE_CALLBACK", _report_command(f"{url}/installing"))
                .replace("# PXEHUB_ERROR_CALLBACK", _report_command(f"{url}/failed"))
                .replace("# PXEHUB_POST_CALLBACK", _report_command(f"{url}/installed"))
                .replace("# PXEHUB_FIRST_BOOT_CALLBACK", _report_command(f"{url}/first_boot")))
    return PlainTextResponse(text, headers={"Cache-Control": "no-store"})


@router.get("/boot/preseed/{profile_id}/{mac}/{expires}/{token}/preseed.cfg", response_class=PlainTextResponse)
def serve_preseed(profile_id: int, mac: str, expires: int, token: str):
    data, task_id, _ = _load_linux_config_and_mark_fetched(profile_id, mac, expires, token, ("debian", "kali"))
    text = data.decode("utf-8")
    if task_id:
        rep_exp = int(time.time()) + REPORT_TTL
        url = f"{_public(None)}/boot/report/{task_id}/{rep_exp}/{_report_signature(task_id, rep_exp)}"
        early = f"d-i preseed/early_command string wget -q -T 10 -O /dev/null --post-data= '{url}/installing' || true"
        text = (text
                .replace("# PXEHUB_EARLY_CMD", early)
                .replace("# PXEHUB_LATE_CMD", f"; wget -q -T 10 -O /dev/null --post-data= '{url}/installed' || true"))
    return PlainTextResponse(text, headers={"Cache-Control": "no-store"})


@router.get("/boot/arch/{profile_id}/{mac}/{expires}/{token}/install.sh", response_class=PlainTextResponse)
def serve_arch_script(profile_id: int, mac: str, expires: int, token: str):
    data, task_id, _ = _load_linux_config_and_mark_fetched(profile_id, mac, expires, token, ("arch",))
    text = data.decode("utf-8")
    if task_id:
        rep_exp = int(time.time()) + REPORT_TTL
        url = f"{_public(None)}/boot/report/{task_id}/{rep_exp}/{_report_signature(task_id, rep_exp)}"
        text = text.replace("__PXE_REPORT_BASE__", url)
    else:
        text = text.replace("__PXE_REPORT_BASE__", "")
    return PlainTextResponse(text, headers={"Cache-Control": "no-store"})


@router.get("/boot/seed/{profile_id}/{mac}/{expires}/{token}/user-data", response_class=PlainTextResponse)
def user_data(profile_id: int, mac: str, expires: int, token: str):
    _check_ticket(profile_id, mac, expires, token)
    with store.connect() as db:
        row = db.execute("SELECT output,enabled FROM pxe_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row or not row["enabled"]:
            raise HTTPException(404)
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (profile_id, mac.lower(), "config_fetched", int(time.time())))
        task = db.execute("SELECT id,status FROM pxe_tasks WHERE profile_id=? AND client_mac=? ORDER BY id DESC LIMIT 1",
                          (profile_id, mac.lower())).fetchone()
        if task and task["status"] == "boot_requested":
            db.execute("UPDATE pxe_tasks SET status='config_fetched',updated_at=? WHERE id=?",
                       (int(time.time()), task["id"]))
    if not row["output"]:
        raise HTTPException(409, "方案缺少已保存的输出")
    data = store.open_blob(row["output"])
    if not data.startswith(b"#cloud-config\n"):
        raise HTTPException(409, "方案不是 cloud-init 文件")
    if task:
        data = _with_reporting(data, _public(None), task["id"])
    return PlainTextResponse(data, headers={"Cache-Control": "no-store"})


def _report_command(url: str) -> str:
    # curl/wget exist in the live installer; python3 is always present wherever cloud-init runs.
    py = f"import urllib.request as u;u.urlopen(u.Request('{url}',data=b'',method='POST'),timeout=10)"
    return (f"curl -fsS -m 10 -X POST '{url}' >/dev/null 2>&1 || "
            f"wget -q -T 10 -O /dev/null --post-data= '{url}' >/dev/null 2>&1 || "
            f"python3 -c \"{py}\" >/dev/null 2>&1 || true")


def _with_reporting(data: bytes, base: str, task_id: int) -> bytes:
    """Append installer progress callbacks to a stored autoinstall snapshot at serve time."""
    try:
        doc = yaml.safe_load(data.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        return data
    auto = doc.get("autoinstall") if isinstance(doc, dict) else None
    if not isinstance(auto, dict):
        return data
    expires = int(time.time()) + REPORT_TTL
    url = f"{base}/boot/report/{task_id}/{expires}/{_report_signature(task_id, expires)}"
    for key, stage in (("early-commands", "installing"), ("late-commands", "installed"),
                       ("error-commands", "failed")):
        commands = auto.get(key) if isinstance(auto.get(key), list) else []
        auto[key] = commands + [_report_command(f"{url}/{stage}")]
    user_data = auto.get("user-data") if isinstance(auto.get("user-data"), dict) else {}
    runcmd = user_data.get("runcmd") if isinstance(user_data.get("runcmd"), list) else []
    user_data["runcmd"] = runcmd + [_report_command(f"{url}/first_boot")]
    auto["user-data"] = user_data
    return ("#cloud-config\n" + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)).encode("utf-8")


STATUS_RANK = {"boot_requested": 0, "config_fetched": 1, "installing": 2, "installed": 3, "failed": 3, "first_boot": 4}


@router.post("/boot/report/{task_id}/{expires}/{token}/{stage}")
def install_report(task_id: int, expires: int, token: str, stage: str, msg: str = ""):
    if stage not in REPORT_STAGES:
        raise HTTPException(404)
    now = int(time.time())
    if expires < now or expires > now + REPORT_TTL + 60:
        raise HTTPException(403, "回调链接已过期")
    if not hmac.compare_digest(_report_signature(task_id, expires), token):
        raise HTTPException(403, "回调链接无效")
    clean_msg = msg.strip()[:500]
    with store.connect() as db:
        task = db.execute("SELECT profile_id,client_mac,status FROM pxe_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404)
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (task["profile_id"], task["client_mac"], stage, now))
        if STATUS_RANK[stage] >= STATUS_RANK.get(task["status"], 0):
            if stage == "failed":
                db.execute("UPDATE pxe_tasks SET status=?,last_error=?,updated_at=? WHERE id=?",
                           (stage, clean_msg or "客户端上报安装失败", now, task_id))
            else:
                db.execute("UPDATE pxe_tasks SET status=?,updated_at=? WHERE id=?", (stage, now, task_id))
        level = "error" if stage == "failed" else "info"
        _append_task_log(db, task_id, level, "installer", clean_msg or f"状态更新：{stage}", now)
    return {"task_id": task_id, "stage": stage}


@router.post("/boot/log/{task_id}/{expires}/{token}")
async def ingest_task_log(request: Request, task_id: int, expires: int, token: str,
                          level: str = "info", source: str = "client", msg: str = ""):
    now = int(time.time())
    if expires < now or expires > now + REPORT_TTL + 60:
        raise HTTPException(403, "日志回调链接已过期")
    if not hmac.compare_digest(_report_signature(task_id, expires), token):
        raise HTTPException(403, "日志回调链接无效")
    body = await request.body()
    if len(body) > 16384:
        body = body[:16384]
    text = msg.strip()
    if body:
        try:
            parsed = json.loads(body.decode("utf-8", errors="replace"))
            if isinstance(parsed, dict):
                level = str(parsed.get("level") or level)
                source = str(parsed.get("source") or source)
                text = str(parsed.get("message") or parsed.get("msg") or text).strip()
            else:
                text = body.decode("utf-8", errors="replace").strip()
        except Exception:
            text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return {"ok": True, "task_id": task_id}
    with store.connect() as db:
        exists = db.execute("SELECT 1 FROM pxe_tasks WHERE id=?", (task_id,)).fetchone()
        if not exists:
            raise HTTPException(404)
        _append_task_log(db, task_id, level, source, text, now)
        if level == "error":
            db.execute("UPDATE pxe_tasks SET last_error=?,updated_at=? WHERE id=?", (text[:500], now, task_id))
    return {"ok": True, "task_id": task_id}


@router.get("/boot/seed/{profile_id}/{mac}/{expires}/{token}/meta-data", response_class=PlainTextResponse)
def meta_data(profile_id: int, mac: str, expires: int, token: str):
    _check_ticket(profile_id, mac, expires, token)
    return PlainTextResponse(f"instance-id: ppp-{profile_id}-{mac.replace(':', '')}\n", headers={"Cache-Control": "no-store"})


@router.get("/boot/seed/{profile_id}/{mac}/{expires}/{token}/vendor-data", response_class=PlainTextResponse)
def vendor_data(profile_id: int, mac: str, expires: int, token: str):
    _check_ticket(profile_id, mac, expires, token)
    return PlainTextResponse("#cloud-config\n{}\n", headers={"Cache-Control": "no-store"})


@router.get("/boot/seed/{profile_id}/{mac}/{expires}/{token}/network-config", response_class=PlainTextResponse)
def network_config(profile_id: int, mac: str, expires: int, token: str):
    _check_ticket(profile_id, mac, expires, token)
    # Keep live installer on DHCP (ip=dhcp); target static network is applied by autoinstall.network.
    return PlainTextResponse("", headers={"Cache-Control": "no-store"})


@router.get("/api/platform/events")
def events(request: Request):
    _auth(request)
    with store.connect() as db:
        rows = db.execute("""SELECT e.id,e.client_mac,e.stage,e.created_at,p.name AS profile_name
            FROM pxe_boot_events e LEFT JOIN pxe_profiles p ON p.id=e.profile_id ORDER BY e.id DESC LIMIT 100""").fetchall()
    return [dict(x) for x in rows]


@router.get("/boot/win/winpeshl.ini", response_class=PlainTextResponse)
def winpe_shell_ini():
    content = (
        "[LaunchApps]\r\n"
        "%SYSTEMDRIVE%\\Windows\\System32\\wpeinit.exe\r\n"
        '%SYSTEMDRIVE%\\Windows\\System32\\cmd.exe, "/k X:\\Windows\\System32\\deploy.cmd"\r\n'
    )
    return PlainTextResponse(content, headers={"Cache-Control": "no-store"})


@router.get("/boot/win/pe-winpeshl.ini", response_class=PlainTextResponse)
def winpe_manual_shell_ini():
    # Run load-drv.cmd BEFORE wpeinit.exe so drvload registers NIC drivers before Windows initializes SMB/DHCP.
    content = (
        "[LaunchApps]\r\n"
        '%SYSTEMDRIVE%\\Windows\\System32\\cmd.exe, "/c X:\\Windows\\System32\\load-drv.cmd"\r\n'
    )
    return PlainTextResponse(content, headers={"Cache-Control": "no-store"})


@router.get("/boot/win/load-drv.cmd", response_class=PlainTextResponse)
def winpe_manual_load_drv():
    lines = [
        "@echo off",
        "echo === PPP WinPE Driver Loader ===",
        "if exist X:\\Windows\\System32\\winpe-drv.pak (",
        "  if not exist X:\\drivers mkdir X:\\drivers",
        "  copy /y X:\\Windows\\System32\\winpe-drv.pak X:\\winpe-drv.wim >nul",
        "  dism /Apply-Image /ImageFile:X:\\winpe-drv.wim /Index:1 /ApplyDir:X:\\drivers",
        "  del /f /q X:\\winpe-drv.wim >nul 2>&1",
        '  for /r X:\\drivers %%f in (*.inf) do (',
        '    echo   drvload %%~nxf',
        '    drvload "%%f"',
        "  )",
        ")",
        "wpeinit.exe",
        "if exist X:\\setup.exe (start /wait X:\\setup.exe) else (cmd.exe)",
    ]
    return PlainTextResponse("\r\n".join(lines) + "\r\n", headers={"Cache-Control": "no-store"})


def _cached_merged_winpe_wim(packs: list[dict]) -> Path:
    DRIVER_CACHE.mkdir(parents=True, exist_ok=True)
    sig_parts = sorted(f"{p['id']}:{p['sha256']}" for p in packs)
    cache_key = hashlib.sha256("|".join(sig_parts).encode()).hexdigest()[:24]
    cached = DRIVER_CACHE / f"winpe-{cache_key}.wim"
    if cached.is_file():
        return cached
    with tempfile.TemporaryDirectory(dir=DRIVER_CACHE) as scratch:
        stage = Path(scratch) / "stage"
        stage.mkdir()
        for pack in packs:
            src = DATA / pack["winpe_path"]
            if not src.is_file():
                continue
            # Namespace each pack so multiple packs with identical filenames never collide.
            _extract_driver_pack_to(src, stage / f"pack-{pack['id']}")
        tmp_wim = DRIVER_CACHE / f".winpe-{cache_key}-{secrets.token_hex(4)}.wim"
        try:
            _capture_wim(stage, tmp_wim)
            tmp_wim.replace(cached)
        finally:
            tmp_wim.unlink(missing_ok=True)
    return cached


@router.get("/boot/win/drv.xml")
def winpe_driver_unattend_xml():
    # Windows Server Setup requires a ProductKey block whenever /unattend is supplied;
    # WillShowUI=Always preserves full interactive edition/disk selection while injecting X:\drivers.
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>\r\n'
        '<unattend xmlns="urn:schemas-microsoft-com:unattend" '
        'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">\r\n'
        '  <settings pass="windowsPE">\r\n'
        '    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" '
        'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">\r\n'
        '      <UserData>\r\n'
        '        <AcceptEula>true</AcceptEula>\r\n'
        '        <ProductKey>\r\n'
        '          <Key>00000-00000-00000-00000-00000</Key>\r\n'
        '          <WillShowUI>Always</WillShowUI>\r\n'
        '        </ProductKey>\r\n'
        '      </UserData>\r\n'
        '    </component>\r\n'
        '    <component name="Microsoft-Windows-PnpCustomizationsWinPE" processorArchitecture="amd64" '
        'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">\r\n'
        '      <DriverPaths>\r\n'
        '        <PathAndCredentials wcm:action="add" wcm:keyValue="1">\r\n'
        '          <Path>X:\\drivers</Path>\r\n'
        '        </PathAndCredentials>\r\n'
        '      </DriverPaths>\r\n'
        '    </component>\r\n'
        '  </settings>\r\n'
        '</unattend>\r\n'
    )
    return PlainTextResponse(xml, media_type="application/xml; charset=utf-8",
                             headers={"Cache-Control": "no-store"})


@router.get("/boot/win/orig-setup/{image_id}.cmd", response_class=PlainTextResponse)
def winpe_original_setup_cmd(image_id: int, mac: str, expires: int = 0, ticket: str = ""):
    _check_boot_ticket(mac, expires, ticket)
    with store.connect() as db:
        row = db.execute("SELECT sha256,kind,boot_dir FROM pxe_images WHERE id=?", (image_id,)).fetchone()
    if not row or row["kind"] != "windows_iso":
        raise HTTPException(404, "原版 Windows ISO 不存在")
    smb_host = _smb_host()
    if not smb_host:
        raise HTTPException(503, "请设置 PXE_PUBLIC_URL 或 PXE_SMB_HOST")
    smb_user = os.environ.get("PXE_SMB_USER", "pxe")
    smb_pass = os.environ.get("PXE_SMB_PASSWORD", "")
    boot_dir = (row["boot_dir"] or f"winpe/{row['sha256']}").strip("/")
    if boot_dir.startswith("pools/"):
        smb_share = "pools"
        iso_rel = boot_dir[len("pools/"):].replace("/", "\\") + "\\iso"
    else:
        smb_share = "winpe"
        iso_rel = f"{row['sha256']}\\iso"
    # Use sources\setup.exe directly in WinPE (universal across Win10/11 24H2/Server 2019/2022/2025).
    setup_rel = f"{iso_rel}\\sources\\setup.exe"
    # Keep batch logic flat (no goto inside for-blocks, no delayed expansion, no inline XML escaping).
    lines = [
        "@echo off",
        "echo === PPP Windows Original Interactive Setup ===",
        "if not exist X:\\Windows\\System32\\winpe-drv.pak goto :init_net",
        "echo [1/3] Loading WinPE drivers...",
        "if not exist X:\\drivers mkdir X:\\drivers",
        "copy /y X:\\Windows\\System32\\winpe-drv.pak X:\\winpe-drv.wim >nul",
        "dism /Apply-Image /ImageFile:X:\\winpe-drv.wim /Index:1 /ApplyDir:X:\\drivers",
        "del /f /q X:\\winpe-drv.wim >nul 2>&1",
        'for /r X:\\drivers %%f in (*.inf) do drvload "%%f"',
        ":init_net",
        "echo Initializing network and SMB client...",
        "wpeinit.exe",
        "net start lanmanworkstation >nul 2>&1",
        "ping -n 3 127.0.0.1 >nul",
        f"echo [2/3] Mounting \\\\{smb_host}\\{smb_share} ...",
        "set RETRY=0",
        ":try_mount",
        f"ping -n 1 -w 1000 {smb_host} >nul 2>&1 || ipconfig /renew >nul 2>&1",
        f'net use Z: \\\\{smb_host}\\{smb_share} "{smb_pass}" /user:{smb_user} /persistent:no && goto :mounted',
        "set /a RETRY+=1",
        "if %RETRY% GEQ 20 goto :mount_fail",
        "ping -n 3 127.0.0.1 >nul",
        "goto :try_mount",
        ":mount_fail",
        "ipconfig",
        f"echo ERROR: Failed to mount \\\\{smb_host}\\{smb_share} (check TCP 445 and network drivers).",
        "cmd.exe",
        "exit /b 1",
        ":mounted",
        f"echo [3/3] Launching Z:\\{setup_rel} ...",
        f'if exist X:\\Windows\\System32\\drv.xml (start /wait "" "Z:\\{setup_rel}" /unattend:X:\\Windows\\System32\\drv.xml) else (start /wait "" "Z:\\{setup_rel}")',
        "ping -n 3 127.0.0.1 >nul",
        ":wait_setup",
        "tasklist 2>nul | find /i \"setup\" >nul && (ping -n 3 127.0.0.1 >nul & goto :wait_setup)",
        "echo Setup exited. Dropping to command prompt (close window or type exit to reboot)...",
        "cmd.exe",
    ]
    return PlainTextResponse("\r\n".join(lines) + "\r\n", headers={"Cache-Control": "no-store"})


@router.get("/boot/win/pe-drv.pak")
def winpe_manual_drivers(mac: str, expires: int = 0, ticket: str = "", mfr: str = "", prod: str = ""):
    _check_boot_ticket(mac, expires, ticket)
    client_model = " ".join(part.strip() for part in (mfr, prod) if part.strip())[:160]
    packs = _match_drivers("all", client_model, "winpe")
    if not packs:
        raise HTTPException(404, "没有匹配的 WinPE 驱动包")
    return FileResponse(_cached_merged_winpe_wim(packs), media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})


@router.get("/boot/win/pppfetch.exe")
def winpe_fetch_exe():
    binary = Path(__file__).parent / "data" / "pppfetch.exe"
    if not binary.is_file():
        raise HTTPException(404, "pppfetch.exe 缺失")
    return Response(binary.read_bytes(), media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store"})


def _extract_driver_pack_to(src: Path, dest_dir: Path) -> None:
    """Extract either a .wim or legacy .zip driver pack into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".wim":
        res = subprocess.run(["wimlib-imagex", "apply", str(src), "1", str(dest_dir), "--quiet"],
                             capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise HTTPException(500, "解压驱动 WIM 失败")
    else:
        with zipfile.ZipFile(src, "r") as zf:
            zf.extractall(dest_dir)


def _load_win_task(task_id: int) -> dict:
    with store.connect() as db:
        row = db.execute("""SELECT t.id AS task_id,t.profile_id,t.client_mac,t.status,t.computer_name,t.client_model,
            p.enabled,p.firmware,p.version_id,COALESCE(p.wim_index,1) AS wim_index,
            COALESCE(p.disk_number,0) AS disk_number,COALESCE(p.windows_gb,0) AS windows_gb,
            p.plan_data,i.wim_path
            FROM pxe_tasks t
            JOIN pxe_profiles p ON p.id=t.profile_id
            JOIN pxe_images i ON i.id=p.image_id
            WHERE t.id=? AND COALESCE(p.kind,'ubuntu')='windows'""", (task_id,)).fetchone()
    if not row or not row["enabled"] or not row["wim_path"]:
        raise HTTPException(404, "Windows 部署任务或配置不存在")
    return dict(row)


@router.get("/boot/win/{task_id}/{expires}/{token}/winpe-drv.pak")
def win_deploy_winpe_drivers(task_id: int, expires: int, token: str):
    _check_win_deploy(task_id, expires, token)
    info = _load_win_task(task_id)
    plan = store.open_plan(info["plan_data"]) if info["plan_data"] else None
    target_os = plan.get("system", "all") if plan else "all"
    packs = _match_drivers(target_os, info["client_model"] or "", "winpe")
    if plan and plan.get("windows_driver_ids"):
        wanted = set(plan["windows_driver_ids"])
        packs = [p for p in packs if p["id"] in wanted]
    if not packs:
        raise HTTPException(404, "没有匹配的 WinPE 驱动包")
    return FileResponse(_cached_merged_winpe_wim(packs), media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})


@router.get("/boot/win/{task_id}/{expires}/{token}/drv/{driver_id}.wim")
def win_deploy_target_driver(task_id: int, expires: int, token: str, driver_id: int):
    _check_win_deploy(task_id, expires, token)
    _load_win_task(task_id)
    with store.connect() as db:
        row = db.execute("SELECT full_path,sha256 FROM pxe_drivers WHERE id=? AND enabled=1", (driver_id,)).fetchone()
    if not row:
        raise HTTPException(404, "驱动包不存在")
    src = DATA / row["full_path"]
    if not src.is_file():
        raise HTTPException(404, "驱动文件缺失")
    if src.suffix.lower() == ".wim":
        return FileResponse(src, media_type="application/octet-stream",
                            headers={"Cache-Control": "no-store"})
    # Seamless fallback for legacy .zip driver packs already stored in DB (cached on disk).
    DRIVER_CACHE.mkdir(parents=True, exist_ok=True)
    cached = DRIVER_CACHE / f"target-{driver_id}-{row['sha256'][:16]}.wim"
    if not cached.is_file():
        with tempfile.TemporaryDirectory(dir=DRIVER_CACHE) as scratch:
            stage = Path(scratch) / "stage"
            _extract_driver_pack_to(src, stage)
            tmp_wim = DRIVER_CACHE / f".target-{driver_id}-{secrets.token_hex(4)}.wim"
            try:
                _capture_wim(stage, tmp_wim)
                tmp_wim.replace(cached)
            finally:
                tmp_wim.unlink(missing_ok=True)
    return FileResponse(cached, media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})


@router.get("/boot/win/{task_id}/{expires}/{token}/deploy.cmd", response_class=PlainTextResponse)
def win_deploy_script(request: Request, task_id: int, expires: int, token: str):
    _check_win_deploy(task_id, expires, token)
    base, files = _public(request), _files(request)
    info = _load_win_task(task_id)
    now = int(time.time())
    with store.connect() as db:
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (info["profile_id"], info["client_mac"], "config_fetched", now))
        if info["status"] == "boot_requested":
            db.execute("UPDATE pxe_tasks SET status='config_fetched',updated_at=? WHERE id=?", (now, task_id))
        _append_task_log(db, task_id, "info", "winpe", "WinPE 已获取部署脚本 deploy.cmd", now)
    plan = store.open_plan(info["plan_data"]) if info["plan_data"] else None
    if plan and plan.get("disk_mode") == "interactive":
        raise HTTPException(409, "该历史方案为人工选盘模式，已禁止自动清盘执行")
    firmware = info["firmware"] or "uefi"
    disk_num = info["disk_number"]
    win_gb = info["windows_gb"]
    efi_mb = renderers.size(plan, "efi_mb", 260) if plan else 260
    msr_mb = renderers.size(plan, "msr_mb", 16) if plan else 16
    rec_mb = renderers.size(plan, "recovery_mb", 0) if plan else 0
    sys_mb = renderers.size(plan, "system_mb", 550) if plan else 550
    wim_ext = Path(info["wim_path"]).suffix.lower() or ".wim"
    wim_url = f"{files}/files/{info['wim_path']}"
    stage_dir = r"D:\_ppp" if win_gb > 0 else r"W:\_ppp"
    wim_local = f"{stage_dir}\\install{wim_ext}"
    rep_exp = now + REPORT_TTL
    rep_sig = _report_signature(task_id, rep_exp)
    rep_base = f"{base}/boot/report/{task_id}/{rep_exp}/{rep_sig}"
    log_base = f"{base}/boot/log/{task_id}/{rep_exp}/{rep_sig}"
    win_base = f"{base}/boot/win/{task_id}/{expires}/{token}"

    dp_lines = ["select disk !TARGET_DISK!", "clean"]
    if firmware == "uefi":
        dp_lines += [
            "convert gpt",
            f"create partition efi size={efi_mb}",
            'format quick fs=fat32 label="System"',
            "assign letter=S",
            f"create partition msr size={msr_mb}",
        ]
        if rec_mb > 0:
            dp_lines += [
                f"create partition primary size={rec_mb}",
                'format quick fs=ntfs label="Recovery"',
                'set id="de94bba4-06d1-4d40-a16a-bfd50179d6ac"',
                "gpt attributes=0x8000000000000001",
            ]
    else:
        dp_lines += [
            "convert mbr",
            f"create partition primary size={sys_mb}",
            'format quick fs=ntfs label="System"',
            "active",
            "assign letter=S",
        ]
    if win_gb > 0:
        dp_lines += [
            f"create partition primary size={win_gb * 1024}",
            'format quick fs=ntfs label="Windows"',
            "assign letter=W",
            "create partition primary",
            'format quick fs=ntfs label="Data"',
            "assign letter=D",
        ]
    else:
        dp_lines += [
            "create partition primary",
            'format quick fs=ntfs label="Windows"',
            "assign letter=W",
        ]
    dp_lines.append("exit")

    if plan and plan.get("windows_image_mode") == "name" and plan.get("windows_image_name"):
        safe_img = plan["windows_image_name"].replace('"', "")
        apply_selector = f'/Name:"{safe_img}"'
    else:
        apply_selector = f"/Index:{info['wim_index']}"
    bcd_mode = "UEFI" if firmware == "uefi" else "BIOS"
    target_os = plan.get("system", "all") if plan else "all"
    target_drivers = _match_drivers(target_os, info["client_model"] or "", "target")
    if plan and plan.get("windows_driver_ids"):
        wanted = set(plan["windows_driver_ids"])
        target_drivers = [p for p in target_drivers if p["id"] in wanted]

    lines = [
        "@echo off",
        "setlocal enabledelayedexpansion",
        "echo === PPP Windows WIM Deployment ===",
        "if exist X:\\Windows\\System32\\winpe-drv.pak (",
        "  echo [0/6] Loading WinPE drivers...",
        "  if not exist X:\\drivers mkdir X:\\drivers",
        "  copy /y X:\\Windows\\System32\\winpe-drv.pak X:\\winpe-drv.wim >nul",
        "  dism /Apply-Image /ImageFile:X:\\winpe-drv.wim /Index:1 /ApplyDir:X:\\drivers || goto :fail",
        "  del /f /q X:\\winpe-drv.wim >nul 2>&1",
        '  for /r X:\\drivers %%f in (*.inf) do (',
        '    echo   drvload %%~nxf',
        '    drvload "%%f"',
        "  )",
        "  wpeutil InitializeNetwork",
        "  ping -n 3 127.0.0.1 >nul",
        "  ipconfig /renew >nul 2>&1",
        ")",
        "echo Waiting for network...",
        "set NET_OK=0",
        "for /L %%i in (1,1,15) do (",
        f'  pppfetch.exe post "{rep_base}/installing" >nul 2>&1 && (set NET_OK=1 & goto :net_ready)',
        "  ping -n 3 127.0.0.1 >nul",
        ")",
        ":net_ready",
        "if !NET_OK!==0 echo Warning: could not reach callback server, continuing...",
        "set STEP=diskpart",
        f"set TARGET_DISK={disk_num}",
        "(",
        "  echo select disk !TARGET_DISK!",
        "  echo detail disk",
        "  echo exit",
        ") > X:\\diskcheck.txt",
        "diskpart /s X:\\diskcheck.txt > X:\\diskinfo.txt 2>&1",
        'findstr /i /r /c:": *USB$" X:\\diskinfo.txt >nul',
        "if not errorlevel 1 goto :usb_abort",
        f"echo [1/6] Partitioning disk !TARGET_DISK! ({bcd_mode})...",
        "(",
        *[f"  echo {line}" for line in dp_lines],
        ") > X:\\diskpart.txt",
        "diskpart /s X:\\diskpart.txt || goto :fail",
        f'pppfetch.exe post "{log_base}?level=info&source=winpe&msg=diskpart_ok" >nul 2>&1',
        "set STEP=download_wim",
        f"echo [2/6] Downloading image to {wim_local}...",
        f'if not exist "{stage_dir}" mkdir "{stage_dir}"',
        f'call :fetch_retry "{wim_url}" "{wim_local}" || goto :fail',
        f'pppfetch.exe post "{log_base}?level=info&source=winpe&msg=wim_downloaded" >nul 2>&1',
        "set STEP=apply_wim",
        f"echo [3/6] Applying image ({apply_selector}) to W:\\ ...",
        f'dism /Apply-Image /ImageFile:"{wim_local}" {apply_selector} /ApplyDir:W:\\ || goto :fail',
        f'rmdir /s /q "{stage_dir}" >nul 2>&1',
        f'pppfetch.exe post "{log_base}?level=info&source=winpe&msg=wim_applied" >nul 2>&1',
    ]
    if target_drivers:
        lines.append("set STEP=inject_drivers")
        lines.append(f"echo [4/6] Injecting {len(target_drivers)} target driver pack(s)...")
        for drv in target_drivers:
            drv_dir = f"W:\\_ppp_drv\\pack-{drv['id']}"
            drv_wim = f"{drv_dir}.wim"
            drv_url = f"{win_base}/drv/{drv['id']}.wim"
            lines += [
                f'if not exist "{drv_dir}" mkdir "{drv_dir}"',
                f'call :fetch_retry "{drv_url}" "{drv_wim}" || goto :fail',
                f'dism /Apply-Image /ImageFile:"{drv_wim}" /Index:1 /ApplyDir:"{drv_dir}" || goto :fail',
                f'dism /Image:W:\\ /Add-Driver /Driver:"{drv_dir}" /Recurse || echo Warning: some drivers in pack-{drv["id"]} were skipped',
            ]
        lines.append('rmdir /s /q "W:\\_ppp_drv" >nul 2>&1')
        lines.append(f'pppfetch.exe post "{log_base}?level=info&source=winpe&msg=drivers_injected" >nul 2>&1')
    else:
        lines.append("echo [4/6] No target driver packs matched.")
    lines += [
        "set STEP=bcdboot",
        f"echo [5/6] Writing {bcd_mode} boot files...",
        f"bcdboot W:\\Windows /s S: /f {bcd_mode} || goto :fail",
        f'pppfetch.exe post "{log_base}?level=info&source=winpe&msg=bcdboot_ok" >nul 2>&1',
    ]
    if plan:
        lines += [
            "set STEP=download_unattend",
            "echo [6/6] Downloading Unattend.xml...",
            'if not exist "W:\\Windows\\Panther" mkdir "W:\\Windows\\Panther"',
            f'call :fetch_retry "{win_base}/unattend.xml" "W:\\Windows\\Panther\\Unattend.xml" || goto :fail',
        ]
        if renderers.render_windows_post_ps(plan):
            lines += [
                'if not exist "W:\\Windows\\Setup\\Scripts" mkdir "W:\\Windows\\Setup\\Scripts"',
                f'call :fetch_retry "{win_base}/post-install.ps1" "W:\\Windows\\Setup\\Scripts\\post-install.ps1" || goto :fail',
            ]
    else:
        lines.append("echo [6/6] Preserving existing WIM unattend/sysprep configuration.")
    lines += [
        f'pppfetch.exe post "{rep_base}/installed?msg=deploy_completed" >nul 2>&1',
        "echo Deployment complete! Rebooting in 5 seconds...",
        "ping -n 6 127.0.0.1 >nul",
        "wpeutil reboot",
        "exit /b 0",
        ":fetch_retry",
        "for /L %%r in (1,1,3) do (",
        '  pppfetch.exe get "%~1" "%~2" && exit /b 0',
        '  echo Download failed - attempt %%r/3, retrying in 5s...',
        f'  pppfetch.exe post "{log_base}?level=warn&source=winpe&msg=download_retry_%%r" >nul 2>&1',
        "  ping -n 6 127.0.0.1 >nul",
        ")",
        "exit /b 1",
        ":usb_abort",
        'echo ERROR: Target disk !TARGET_DISK! is a USB drive. Aborting to prevent accidental wipe.',
        f'pppfetch.exe post "{rep_base}/failed?msg=refused_usb_disk_!TARGET_DISK!" >nul 2>&1',
        "exit /b 1",
        ":fail",
        f'pppfetch.exe post "{rep_base}/failed?msg=winpe_failed_!STEP!" >nul 2>&1',
        "echo.",
        "echo ERROR: Windows WIM deployment failed at step !STEP!. Check messages above.",
        "exit /b 1",
    ]
    return PlainTextResponse("\r\n".join(lines) + "\r\n", headers={"Cache-Control": "no-store"})


@router.get("/boot/win/{task_id}/{expires}/{token}/unattend.xml")
def win_deploy_unattend(request: Request, task_id: int, expires: int, token: str):
    _check_win_deploy(task_id, expires, token)
    base = _public(request)
    info = _load_win_task(task_id)
    if not info["plan_data"]:
        raise HTTPException(404, "该部署配置未绑定无人值守方案")
    plan = store.open_plan(info["plan_data"])
    cname_mode = plan.get("computer_name_mode")
    if cname_mode == "pure_random":
        hostname = info["computer_name"] or renderers.pure_random_computer_name()
        plan["hostname"] = hostname
    elif cname_mode == "random":
        hostname = info["computer_name"] or renderers.random_computer_name(plan.get("computer_name_prefix", ""))
        plan["hostname"] = hostname
    elif cname_mode == "time":
        hostname = info["computer_name"] or renderers.time_computer_name(plan.get("computer_name_prefix", ""))
        plan["hostname"] = hostname
    else:
        hostname = plan.get("hostname", "")
    if hostname and hostname != info["computer_name"]:
        with store.connect() as db:
            db.execute("UPDATE pxe_tasks SET computer_name=?,updated_at=? WHERE id=?",
                       (hostname, int(time.time()), task_id))
    rep_exp = int(time.time()) + REPORT_TTL
    rep_url = f"{base}/boot/report/{task_id}/{rep_exp}/{_report_signature(task_id, rep_exp)}/first_boot"
    cb_cmd = f'cmd /c curl.exe -fsS -m 10 -X POST "{rep_url}" >nul 2>&1 || exit /b 0'
    xml_bytes = renderers.render_windows(plan, for_wim=True, first_boot_callback=cb_cmd)
    return PlainTextResponse(xml_bytes, media_type="application/xml; charset=utf-8",
                             headers={"Cache-Control": "no-store"})


@router.get("/boot/win/{task_id}/{expires}/{token}/post-install.ps1")
def win_deploy_post_ps(task_id: int, expires: int, token: str, request: Request = None):
    _check_win_deploy(task_id, expires, token)
    info = _load_win_task(task_id)
    if not info["plan_data"]:
        raise HTTPException(404)
    plan = store.open_plan(info["plan_data"])
    base = _public(request)
    rep_exp = int(time.time()) + REPORT_TTL
    log_url = f"{base}/boot/log/{task_id}/{rep_exp}/{_report_signature(task_id, rep_exp)}"
    script = renderers.render_windows_post_ps(plan, log_url=log_url, cleanup_unattend=True)
    if not script:
        raise HTTPException(404)
    content = (script.replace("\r\n", "\n").replace("\n", "\r\n") + "\r\n").encode("utf-8-sig")
    return PlainTextResponse(content, media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store"})


def _grub_http_host(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{host}:{port}"


def _grub_label(value: str) -> str:
    return _ipxe_label(value).replace('"', "").replace("'", "")


def _mok_boot_urls(files_hp: str) -> tuple[str, str]:
    pub = _mok_public_dir()
    ipxe_url = (
        f"(http,{files_hp})/files/mok/ipxe-signed.efi"
        if (pub / "ipxe-signed.efi").is_file()
        else f"(http,{files_hp})/bootfiles/ipxe-signed.efi"
    )
    initrd_url = (
        f"(http,{files_hp})/files/mok/mok-enroll.initrd"
        if (pub / "mok-enroll.initrd").is_file()
        else f"(http,{files_hp})/bootfiles/mok-enroll.initrd"
    )
    return ipxe_url, initrd_url


def _grub_linux_boot_lines(files_hp: str, kernel_path: str, initrd_path: str, args: str,
                           label: str, *, require_mok: bool) -> list[str]:
    if not require_mok:
        return [
            f'echo "Loading {label}..."',
            f"linux (http,{files_hp})/files/{kernel_path} {args}",
            'echo "Loading initrd..."',
            f"initrd (http,{files_hp})/files/{initrd_path}",
            "boot",
        ]
    _, enroll_initrd_url = _mok_boot_urls(files_hp)
    return [
        f'echo "Loading MOK-signed {label} (UEFI Secure Boot)..."',
        f"if linux (http,{files_hp})/files/{kernel_path} {args}; then",
        '  echo "Loading initrd..."',
        f"  initrd (http,{files_hp})/files/{initrd_path}",
        "  boot",
        "else",
        '  echo "PxeHub Secure Boot MOK key is not enrolled on this machine yet."',
        '  echo "Launching one-time MOK key enrollment helper (password: 12345678)..."',
        f"  linux (http,{files_hp})/bootfiles/mok-vmlinuz console=tty0 quiet",
        f"  initrd {enroll_initrd_url}",
        "  boot",
        "fi",
    ]


@router.get("/boot/grub/{mac}/menu.cfg", response_class=PlainTextResponse)
def grub_menu(request: Request, mac: str):
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    files = _files(request)
    files_hp = _grub_http_host(files)
    pw_enabled, _ = _boot_auth_state()
    grub_hash = _boot_grub_hash() if pw_enabled else None
    lines = [
        "set timeout=15",
        "set default=0",
    ]
    if pw_enabled and grub_hash:
        lines += [
            'set superusers="admin"',
            f"password_pbkdf2 admin {grub_hash}",
            'menuentry "Boot local hard disk" --unrestricted {',
            "  exit",
            "}",
        ]
    elif pw_enabled:
        lines += [
            'menuentry "Boot local hard disk" {',
            "  exit",
            "}",
            'menuentry "PXE Password Enabled - Please Re-save Password in Web UI" {',
            '  echo "UEFI GRUB auth hash missing. Please re-save PXE boot password in PxeHub Web UI."',
            "  sleep 5",
            "}",
        ]
        return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": "no-store", "Connection": "close"})
    else:
        lines += [
            'menuentry "Boot local hard disk" {',
            "  exit",
            "}",
        ]
    for item in _collect_menu_entries(fw_filter="uefi", include_hidden=False, include_mok=True):
        kind = item["kind"]
        row = item["row"]
        label = item["grub_label"]
        if kind in ("ubuntu_iso", "linux_iso"):
            args = _linux_original_args(row, files, mac=mac)
            boot_lines = _grub_linux_boot_lines(
                files_hp, row["kernel_path"], row["initrd_path"], args, label,
                require_mok=(row["kind"] != "ubuntu"),
            )
            lines.append(f'menuentry "{label} {item["tag"]}" {{')
            lines.extend("  " + ln for ln in boot_lines)
            lines.append("}")
        elif kind in ("ubuntu_auto", "linux_auto"):
            lines += [
                f'menuentry "{label} {item["tag"]}" {{',
                f'  configfile (http,{files_hp})/boot/grub/{mac.lower()}/linux/{row["id"]}.cfg',
                "}",
            ]
        elif kind in ("winpe", "windows_iso"):
            lines += [
                f'menuentry "{label} {item["tag"]}" {{',
                f'  configfile (http,{files_hp})/boot/grub/{mac.lower()}/win-image/{row["id"]}.cfg',
                "}",
            ]
        elif kind in ("windows_auto", "windows_wim"):
            lines += [
                f'menuentry "{label} {item["tag"]}" {{',
                f'  configfile (http,{files_hp})/boot/grub/{mac.lower()}/win-profile/{row["id"]}.cfg',
                "}",
            ]
        elif kind == "system_mok":
            _, enroll_initrd_url = _mok_boot_urls(files_hp)
            lines += [
                f'menuentry "{label}" {{',
                '  echo "Loading PxeHub Secure Boot MOK Enrollment Helper..."',
                f"  linux (http,{files_hp})/bootfiles/mok-vmlinuz console=tty0 quiet",
                f"  initrd {enroll_initrd_url}",
                "}",
            ]
    return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": "no-store", "Connection": "close"})


@router.get("/boot/grub/{mac}/linux/{profile_id}.cfg", response_class=PlainTextResponse)
def grub_linux_profile(request: Request, mac: str, profile_id: int):
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    base, files = _public(request), _files(request)
    files_hp = _grub_http_host(files)
    with store.connect() as db:
        row = db.execute("""SELECT p.enabled,COALESCE(p.kind,'ubuntu') AS kind,p.firmware,
            i.kind AS image_kind,i.path,i.kernel_path,i.initrd_path
            FROM pxe_profiles p JOIN pxe_images i ON i.id=p.image_id WHERE p.id=?""", (profile_id,)).fetchone()
        if not row or not row["enabled"] or row["kind"] not in AUTO_LINUX_KINDS:
            raise HTTPException(404, "启动配置不存在")
        now = int(time.time())
        db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (?,?,?,?)",
                   (profile_id, mac.lower(), "menu_selected", now))
        db.execute("""INSERT INTO pxe_tasks(profile_id,client_mac,client_ip,status,started_at,updated_at)
            VALUES (?,?,?,?,?,?)""", (profile_id, mac.lower(), request.client.host if request and request.client else None,
                                   "boot_requested", now, now))
    expires = int(time.time()) + 3600
    token = _signature(profile_id, mac, expires)
    args = _linux_auto_args(row["kind"], dict(row), base, files, profile_id, mac, expires, token, for_grub=True)
    lines = _grub_linux_boot_lines(
        files_hp, row["kernel_path"], row["initrd_path"], args,
        f"{row['kind']} Autoinstall", require_mok=(row["kind"] != "ubuntu"),
    )
    return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": "no-store", "Connection": "close"})


@router.get("/boot/grub/{mac}/ubuntu/{profile_id}.cfg", response_class=PlainTextResponse)
def grub_ubuntu_profile(request: Request, mac: str, profile_id: int):
    return grub_linux_profile(request, mac, profile_id)


def _grub_ipxe_or_enroll_script(files_hp: str) -> PlainTextResponse:
    """Chainload MOK-signed iPXE (for HTTP wimboot under UEFI Secure Boot), or auto-launch one-time MOK enrollment."""
    ipxe_url, enroll_initrd_url = _mok_boot_urls(files_hp)
    return PlainTextResponse("\n".join([
        'echo "Loading MOK-signed iPXE for Windows UEFI Secure Boot..."',
        f"if chainloader {ipxe_url}; then",
        "  boot",
        "else",
        '  echo "PPP Secure Boot MOK key is not enrolled on this machine yet."',
        '  echo "Launching one-time MOK key enrollment helper (password: 12345678)..."',
        f"  linux (http,{files_hp})/bootfiles/mok-vmlinuz console=tty0 quiet",
        f"  initrd {enroll_initrd_url}",
        "  boot",
        "fi",
    ]) + "\n", headers={"Cache-Control": "no-store", "Connection": "close"})


@router.get("/boot/grub/{mac}/win-image/{image_id}.cfg", response_class=PlainTextResponse)
def grub_win_image(request: Request, mac: str, image_id: int):
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    files_hp = _grub_http_host(_files(request))
    with store.connect() as db:
        row = db.execute("SELECT id,kind,boot_dir FROM pxe_images WHERE id=?", (image_id,)).fetchone()
    if not row or row["kind"] not in ("winpe", "windows_iso") or not row["boot_dir"]:
        raise HTTPException(404, "Windows / WinPE 镜像不存在")
    _set_pending_uefi_target(mac, f"i{image_id}")
    return _grub_ipxe_or_enroll_script(files_hp)


@router.get("/boot/grub/{mac}/win-profile/{profile_id}.cfg", response_class=PlainTextResponse)
def grub_win_profile(request: Request, mac: str, profile_id: int):
    if not MAC_RE.fullmatch(mac):
        raise HTTPException(400, "MAC 格式无效")
    files_hp = _grub_http_host(_files(request))
    with store.connect() as db:
        row = db.execute("""SELECT p.enabled,COALESCE(p.kind,'ubuntu') AS kind,i.wim_path,w.boot_dir AS winpe_boot_dir
            FROM pxe_profiles p
            JOIN pxe_images i ON i.id=p.image_id
            LEFT JOIN pxe_images w ON w.id=p.winpe_image_id
            WHERE p.id=?""", (profile_id,)).fetchone()
        if not row or not row["enabled"] or row["kind"] != "windows" or not row["wim_path"] or not row["winpe_boot_dir"]:
            raise HTTPException(404, "Windows 启动配置不存在")
    _set_pending_uefi_target(mac, f"p{profile_id}")
    return _grub_ipxe_or_enroll_script(files_hp)


from . import platform_storage, platform_tasks
from .platform_storage import (
    StoragePoolCreate,
    create_storage,
    delete_storage,
    list_storage,
    remount_storage,
    set_default_storage,
)
from .platform_tasks import (
    audit_logs,
    purge_logs_now,
    set_log_retention,
    task_logs,
    tasks,
)

router.include_router(platform_tasks.router)
router.include_router(platform_storage.router)
