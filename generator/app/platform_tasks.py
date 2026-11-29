"""Task, log, audit, and retention endpoints for PxeHub."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request

from . import store

router = APIRouter()


@router.get("/api/platform/tasks")
def tasks(request: Request):
    from . import platform as p
    p._auth(request)
    p._maybe_purge_logs()
    with store.connect() as db:
        rows = db.execute("""SELECT t.id,t.client_mac,t.client_ip,t.client_model,t.status,t.computer_name,
            COALESCE(t.retry_count,0) AS retry_count,COALESCE(t.last_error,'') AS last_error,
            t.started_at,t.updated_at,
            (SELECT COUNT(*) FROM pxe_task_logs l WHERE l.task_id=t.id) AS log_count,
            p.name AS profile_name,COALESCE(p.kind,'ubuntu') AS profile_kind,i.name AS image_name FROM pxe_tasks t
            LEFT JOIN pxe_profiles p ON p.id=t.profile_id LEFT JOIN pxe_images i ON i.id=p.image_id
            ORDER BY t.id DESC LIMIT 200""").fetchall()
    return [dict(x) for x in rows]


@router.get("/api/platform/tasks/{task_id}/logs")
def task_logs(request: Request, task_id: int):
    from . import platform as p
    p._auth(request)
    with store.connect() as db:
        task = db.execute("SELECT id,client_mac,status,computer_name,retry_count,last_error FROM pxe_tasks WHERE id=?",
                          (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "任务不存在")
        logs = [dict(x) for x in db.execute(
            "SELECT id,level,source,message,created_at FROM pxe_task_logs WHERE task_id=? ORDER BY id ASC",
            (task_id,),
        )]
    return {"task": dict(task), "logs": logs}


@router.get("/api/platform/audit")
def audit_logs(request: Request):
    from . import platform as p
    p._auth(request)
    p._maybe_purge_logs()
    with store.connect() as db:
        rows = db.execute("SELECT id,action,detail,created_at FROM audit ORDER BY id DESC LIMIT 200").fetchall()
    return [dict(x) for x in rows]


@router.post("/api/platform/log-retention")
async def set_log_retention(request: Request):
    from . import platform as p
    p._auth(request, request.headers.get("x-csrf-token", ""))
    body = await request.json()
    try:
        days = int(body.get("days", p.DEFAULT_LOG_RETENTION_DAYS))
    except (TypeError, ValueError):
        raise HTTPException(422, "日志保留天数须为整数")
    if not 1 <= days <= 365:
        raise HTTPException(422, "日志保留天数须在 1 到 365 天之间")
    with store.connect() as db:
        db.execute("INSERT INTO pxe_settings(key,value) VALUES ('log_retention_days',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(days),))
    purged = p._purge_expired_logs(days)
    store.audit("log_retention_update", f"days={days} purged={purged}")
    return {"days": days, "purged": purged}


@router.post("/api/platform/logs/purge")
def purge_logs_now(request: Request):
    from . import platform as p
    p._auth(request, request.headers.get("x-csrf-token", ""))
    days = p._get_retention_days()
    purged = p._purge_expired_logs(days)
    store.audit("logs_purged", f"days={days} purged={purged}")
    return {"days": days, "purged": purged}
