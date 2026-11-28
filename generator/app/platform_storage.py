"""Storage pool management endpoints for PxeHub."""
from __future__ import annotations

import time

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from . import store

router = APIRouter()


class StoragePoolCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: str
    target: str = Field(min_length=1, max_length=300)
    username: str = ""
    password: str = ""
    options: str = ""
    set_default: bool = False


@router.get("/api/platform/storage")
def list_storage(request: Request):
    from . import platform as p
    p._auth(request)
    return p._storage_rows()


@router.post("/api/platform/storage")
def create_storage(request: Request, payload: StoragePoolCreate, x_csrf_token: str = Header(default="")):
    from . import platform as p
    p._auth(request, x_csrf_token)
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(422, "请填写存储池名称")
    target = p._validate_storage_target(payload.kind, payload.target)
    pwd_enc = store.cipher().encrypt(payload.password.encode()).decode() if payload.password else ""
    now = int(time.time())
    with store.connect() as db:
        cur = db.execute(
            """INSERT INTO pxe_storage_pools(name,kind,target,username,password_enc,options,is_default,enabled,created_at)
               VALUES (?,?,?,?,?,?,0,1,?)""",
            (clean_name, payload.kind, target, payload.username.strip(), pwd_enc, payload.options.strip(), now),
        )
        pool_id = cur.lastrowid
        row = dict(db.execute("SELECT * FROM pxe_storage_pools WHERE id=?", (pool_id,)).fetchone())
    try:
        p._mount_pool(row)
    except Exception as exc:
        with store.connect() as db:
            db.execute("DELETE FROM pxe_storage_pools WHERE id=?", (pool_id,))
        err_msg = getattr(exc, "detail", str(exc))
        store.audit("storage_add_failed", f"kind={payload.kind} target={target} error={err_msg[:200]}")
        raise
    if payload.set_default:
        with store.connect() as db:
            db.execute("UPDATE pxe_storage_pools SET is_default=CASE WHEN id=? THEN 1 ELSE 0 END", (pool_id,))
    store.audit("storage_add", f"pool={pool_id} kind={payload.kind} target={target}")
    return {"id": pool_id, "mounted": True}


@router.post("/api/platform/storage/{pool_id}/default")
def set_default_storage(request: Request, pool_id: int, x_csrf_token: str = Header(default="")):
    from . import platform as p
    p._auth(request, x_csrf_token)
    with store.connect() as db:
        if pool_id != 0:
            row = db.execute("SELECT id FROM pxe_storage_pools WHERE id=? AND enabled=1", (pool_id,)).fetchone()
            if not row:
                raise HTTPException(404, "存储池不存在")
        db.execute("UPDATE pxe_storage_pools SET is_default=CASE WHEN id=? THEN 1 ELSE 0 END", (pool_id,))
    store.audit("storage_default", f"pool={pool_id}")
    return {"default_pool_id": pool_id}


@router.post("/api/platform/storage/{pool_id}/remount")
def remount_storage(request: Request, pool_id: int, x_csrf_token: str = Header(default="")):
    from . import platform as p
    p._auth(request, x_csrf_token)
    with store.connect() as db:
        row = db.execute("SELECT * FROM pxe_storage_pools WHERE id=?", (pool_id,)).fetchone()
    if not row:
        raise HTTPException(404, "存储池不存在")
    p._mount_pool(dict(row))
    p._sync_wim_share()
    store.audit("storage_remount", f"pool={pool_id}")
    return {"id": pool_id, "mounted": True}


@router.delete("/api/platform/storage/{pool_id}")
def delete_storage(request: Request, pool_id: int, x_csrf_token: str = Header(default="")):
    from . import platform as p
    p._auth(request, x_csrf_token)
    if pool_id == 0:
        raise HTTPException(400, "默认本地存储不可删除")
    with store.connect() as db:
        row = db.execute("SELECT id,target FROM pxe_storage_pools WHERE id=?", (pool_id,)).fetchone()
        if not row:
            raise HTTPException(404, "存储池不存在")
        used = db.execute("SELECT COUNT(*) FROM pxe_images WHERE storage_pool_id=?", (pool_id,)).fetchone()[0]
        if used:
            raise HTTPException(409, f"该存储池中仍有 {used} 个镜像，请先删除镜像再移除存储")
        db.execute("DELETE FROM pxe_storage_pools WHERE id=?", (pool_id,))
    p._unmount_pool(pool_id)
    p._sync_wim_share()
    store.audit("storage_delete", f"pool={pool_id} target={row['target']}")
    return {"id": pool_id, "deleted": True}
