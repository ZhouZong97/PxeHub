from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from passlib.hash import sha512_crypt

from . import platform, renderers, store, windows_catalog
from .version import APP_NAME, APP_VERSION

app = FastAPI(title=APP_NAME, version=APP_VERSION, docs_url=None, redoc_url=None)
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(platform.router)
if Path("app/platform_web/assets").exists():
    app.mount("/platform/assets", StaticFiles(directory="app/platform_web/assets"), name="platform-assets")


@app.middleware("http")
async def refresh_idle_cookie(request: Request, call_next):
    token = request.cookies.get("session")
    user_action = request.method not in ("GET", "HEAD", "OPTIONS") or request.headers.get("sec-fetch-dest") == "document"
    active = bool(token and store.session(token, touch=user_action))
    response = await call_next(request)
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    if active and not (request.method == "POST" and request.url.path in ("/logout", "/password")) and response.status_code != 401:
        response.set_cookie("session", token, httponly=True, samesite="strict", max_age=3600)
    return response


@app.exception_handler(HTTPException)
async def web_auth_error(request: Request, exc: HTTPException):
    if exc.status_code == 401 and request.url.path != "/session/touch":
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie("session")
        return response
    return await http_exception_handler(request, exc)


@app.on_event("startup")
def startup():
    store.init()
    platform.init()


@app.get("/platform", response_class=HTMLResponse)
def platform_page(request: Request):
    require(request)
    return FileResponse("app/platform_web/index.html", media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def health():
    return {"status": "ok", "app": APP_NAME, "version": APP_VERSION}


def current(request: Request):
    return store.session(request.cookies.get("session"))


def require(request: Request, csrf: str | None = None):
    expected = current(request)
    if not expected:
        raise HTTPException(401, "请先登录。")
    if csrf is not None and not secrets.compare_digest(expected, csrf):
        raise HTTPException(403, "表单已过期，请刷新页面。")
    return expected


def view(request, template, **kwargs):
    kwargs.setdefault("authenticated", request.url.path != "/login" and bool(current(request)))
    kwargs.setdefault("csrf", current(request))
    kwargs.setdefault("windows_catalog", windows_catalog.BY_SYSTEM)
    return templates.TemplateResponse(request, template, kwargs)


@app.get("/session/touch")
def touch_session(request: Request):
    if not store.session(request.cookies.get("session"), touch=True):
        raise HTTPException(401, "请先登录。")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    if not current(request):
        return RedirectResponse("/login", 303)
    return RedirectResponse("/platform#plans", 303)


@app.get("/drivers", response_class=HTMLResponse)
def drivers_page(request: Request):
    require(request)
    return RedirectResponse("/platform", 303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return view(request, "login.html", error="", has_initial_password=store.INITIAL.exists())


@app.post("/login")
def login(request: Request, password: str = Form(...)):
    address = request.client.host if request.client else "unknown"
    if store.login_limited(address):
        return view(request, "login.html", error="尝试次数过多，请 15 分钟后重试。", has_initial_password=store.INITIAL.exists())
    if not store.verify_password(password):
        store.login_failed(address)
        return view(request, "login.html", error="密码错误。", has_initial_password=store.INITIAL.exists())
    store.login_succeeded(address)
    token, _ = store.new_session()
    store.audit("login", address)
    response = RedirectResponse("/platform", 303)
    response.set_cookie("session", token, httponly=True, samesite="strict", max_age=3600)
    return response


@app.post("/logout")
def logout(request: Request, csrf: str = Form(...)):
    require(request, csrf)
    store.logout(request.cookies.get("session"))
    response = RedirectResponse("/login", 303)
    response.delete_cookie("session")
    return response


@app.get("/password", response_class=HTMLResponse)
def password_page(request: Request):
    require(request)
    return RedirectResponse("/platform#account", 303)


@app.post("/password")
def password_change(request: Request, old: str = Form(...), new: str = Form(...), csrf: str = Form(...)):
    require(request, csrf)
    if not store.verify_password(old):
        return view(request, "password.html", csrf=csrf, error="原密码错误。")
    try:
        store.change_password(new)
    except ValueError as e:
        return view(request, "password.html", csrf=csrf, error=str(e))
    response = RedirectResponse("/login", 303)
    store.audit("change_password", "admin")
    response.delete_cookie("session")
    return response


def blank():
    return {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "hostname": "", "username": "admin",
            "image_index": "1", "disk": "", "mirror": "tsinghua", "mirror_custom": "", "packages": [],
            "locale": "zh_CN.UTF-8", "keyboard": "us", "timezone": "Asia/Shanghai", "password_hash": "",
            "iso_name": "", "notes": "", "storage_layout": "direct", "efi_mb": "512", "msr_mb": "16",
            "recovery_mb": "0", "system_mb": "550", "windows_gb": "0", "root_gb": "0", "home_gb": "0", "swap_gb": "0", "windows_locale": "zh-CN",
            "windows_keyboard": "zh-CN", "windows_image_mode": "index", "windows_image_name": "",
            "windows_product_key": "", "windows_product_key_preset": "auto", "windows_edition": "", "windows_full_name": "", "windows_org": "", "windows_display_name": "",
            "windows_account_group": "Administrators", "windows_hide_online": True, "windows_hide_wifi": True,
            "windows_auto_logon": True, "windows_first_logon": "", "windows_post_ps": "", "windows_driver_path": "", "windows_driver_ids": [],
            "windows_network_mode": "dhcp", "windows_static_address": "", "windows_gateway": "", "windows_dns": "", "windows_disable_ipv6": False,
            "computer_name_mode": "manual",
            "computer_name_prefix": "PC-", "computer_serial": "", "join_domain": False,
            "domain_name": "", "domain_ou": "", "domain_user": "", "domain_password": "",
            "windows_start_layout": "default", "windows_taskbar_search": "default",
            "windows_taskbar_align": "default", "windows_remove_apps": [],
            "disk_match": "path", "ubuntu_source": "default", "ubuntu_shutdown": "reboot",
            "ubuntu_version": "26.04", "ubuntu_source_enabled": True,
            "ubuntu_security_mirror": False, "ubuntu_proposed": False,
            "ubuntu_network_mode": "dhcp", "ubuntu_network_interface": "ens18",
            "ubuntu_static_address": "", "ubuntu_gateway": "", "ubuntu_dns": "",
            "ubuntu_disable_ipv6": False,
            "ubuntu_ssh_install": True, "ubuntu_ssh_keys": "", "ubuntu_first_boot": ""}


@app.get("/plans/new", response_class=HTMLResponse)
def new_plan(request: Request):
    require(request)
    return RedirectResponse("/platform#plan-new", 303)


@app.get("/plans/{plan_id}", response_class=HTMLResponse)
def edit_plan(request: Request, plan_id: int):
    require(request)
    with store.connect() as db:
        row = db.execute("SELECT id FROM plans WHERE id=?", (plan_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return RedirectResponse(f"/platform#plan-{plan_id}", 303)


def parse_form(form, previous=None):
    p = dict(previous or blank())
    for key in ("system", "firmware", "disk_mode", "hostname", "username", "image_index", "disk", "mirror",
                "mirror_custom", "locale", "keyboard", "iso_name", "notes", "storage_layout", "efi_mb",
                "msr_mb", "recovery_mb", "system_mb", "windows_gb", "root_gb", "home_gb", "swap_gb", "windows_locale",
                "windows_keyboard", "windows_image_mode", "windows_image_name", "windows_product_key_preset", "windows_edition", "windows_full_name", "windows_org",
                "windows_display_name", "windows_account_group", "windows_first_logon", "windows_post_ps", "windows_driver_path",
                "windows_network_mode", "windows_static_address", "windows_gateway", "windows_dns",
                "computer_name_mode", "computer_name_prefix", "domain_name",
                "domain_ou", "domain_user", "windows_start_layout", "windows_taskbar_search",
                "windows_taskbar_align", "disk_match", "ubuntu_source", "ubuntu_shutdown", "ubuntu_version",
                "ubuntu_network_mode", "ubuntu_network_interface", "ubuntu_static_address",
                "ubuntu_gateway", "ubuntu_dns", "ubuntu_ssh_keys", "ubuntu_first_boot"):
        p[key] = str(form.get(key, "")).strip()
    for key in ("windows_hide_online", "windows_hide_wifi", "windows_auto_logon", "windows_disable_ipv6"):
        p[key] = form.get(key) == "on"
    p["join_domain"] = form.get("join_domain") == "on"
    p["ubuntu_ssh_install"] = form.get("ubuntu_ssh_install") == "on"
    for key in ("ubuntu_source_enabled", "ubuntu_security_mirror", "ubuntu_proposed", "ubuntu_disable_ipv6"):
        p[key] = form.get(key) == "on"
    p["windows_remove_apps"] = form.getlist("windows_remove_apps")
    raw_drv_ids = form.getlist("windows_driver_ids")
    p["windows_driver_ids"] = [int(x) for x in raw_drv_ids if str(x).isdigit() and int(x) >= 1]
    if p["system"] == "windows_server":
        p["windows_remove_apps"] = []
    if p["system"] != "ubuntu":
        if previous is None and p["username"] == "admin":
            p["username"] = "administrator"
        mode = p["computer_name_mode"]
        prefix = p["computer_name_prefix"]
        if mode == "time":
            p["hostname"] = renderers.time_computer_name(prefix)
        elif mode == "pure_random":
            p["hostname"] = renderers.pure_random_computer_name()
        elif mode == "random":
            p["hostname"] = renderers.random_computer_name(prefix)
    domain_password = str(form.get("domain_password", ""))
    if domain_password:
        p["domain_password"] = domain_password
    preset = p["windows_product_key_preset"]
    if preset in ("none", "auto"):
        p["windows_product_key"] = ""
    elif preset == "custom":
        product_key = str(form.get("windows_product_key", "")).strip()
        if product_key:
            p["windows_product_key"] = product_key
    if p["system"] == "ubuntu":
        p["efi_mb"] = str(form.get("ubuntu_efi_mb", p["efi_mb"])).strip()
    p["iso_name"] = p["iso_name"][:255]
    p["notes"] = p["notes"][:2000]
    p["timezone"] = str(form.get("windows_timezone" if p["system"] != "ubuntu" else "ubuntu_timezone", "")).strip()
    preset = [x for x in form.getlist("packages") if x in renderers.COMMON_PACKAGES]
    extra = [x.strip() for x in str(form.get("packages_custom", "")).replace("\n", ",").split(",") if x.strip()]
    p["packages"] = list(dict.fromkeys(preset + extra))
    if "openssh-server" in p["packages"]:
        p["ubuntu_ssh_install"] = True
        p["packages"].remove("openssh-server")
    secret = str(form.get("install_password", ""))
    if p["system"] == "ubuntu" and secret:
        p["password_hash"] = sha512_crypt.hash(secret)
    elif p["system"] != "ubuntu" and secret:
        p["windows_password"] = secret
    return p


@app.get("/api/plans")
def api_plans(request: Request):
    require(request)
    with store.connect() as db:
        rows = db.execute("""SELECT p.id,p.name,p.updated_at,
            (SELECT COUNT(*) FROM versions v WHERE v.plan_id=p.id) AS version_count
            FROM plans p ORDER BY p.updated_at DESC""").fetchall()
    return [dict(row) for row in rows]


@app.get("/api/plans/editor")
def api_plan_editor(request: Request, plan_id: int | None = None):
    require(request)
    name, plan, versions = "", blank(), []
    if plan_id is not None:
        with store.connect() as db:
            row = db.execute("SELECT name,data FROM plans WHERE id=?", (plan_id,)).fetchone()
            versions = [dict(v) for v in db.execute("""SELECT id,sha256,created_at,filename
                FROM versions WHERE plan_id=? ORDER BY id DESC""", (plan_id,))]
        if not row:
            raise HTTPException(404, "方案不存在")
        name = row["name"]
        plan = {**plan, **store.open_plan(row["data"])}
        if plan.get("windows_product_key_preset") not in ("none", "custom", "auto"):
            plan["windows_product_key_preset"] = "custom" if plan.get("windows_product_key") else "none"
    for field in ("windows_password", "windows_product_key", "domain_password", "password_hash"):
        plan[field] = ""
    with store.connect() as db:
        drivers = [dict(r) for r in db.execute("""SELECT id,name,scope,target_os,model_match,
            storage_count,network_count,graphics_count,other_count
            FROM pxe_drivers WHERE enabled=1 ORDER BY id DESC""")]
    return {"id": plan_id, "name": name, "plan": plan, "versions": versions,
            "windows_catalog": windows_catalog.BY_SYSTEM,
            "common_packages": renderers.COMMON_PACKAGES,
            "drivers": drivers,
            "rules": renderers.PLAN_RULES}


class FormMap(dict):
    def getlist(self, key):
        value = self.get(key, [])
        return value if isinstance(value, list) else [value]


@app.post("/api/plans")
async def api_save_plan(request: Request):
    require(request, request.headers.get("x-csrf-token", ""))
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(422, "表单格式错误")
    form = FormMap(payload)
    try:
        plan_id = int(form["plan_id"]) if form.get("plan_id") else None
    except (ValueError, TypeError):
        raise HTTPException(422, "方案编号无效")
    previous = None
    if plan_id:
        with store.connect() as db:
            row = db.execute("SELECT data FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise HTTPException(404, "方案不存在")
        previous = store.open_plan(row["data"])
    p = parse_form(form, previous)
    name = str(form.get("name", "")).strip()[:100]
    errors = renderers.validate(p)
    if p.get("windows_product_key_preset") not in ("none", "custom", "auto"):
        errors.append("产品密钥来源无效。")
    if p["system"] != "ubuntu" and p.get("windows_product_key_preset") == "custom" and not p.get("windows_product_key"):
        errors.append("手动填写密钥时必须提供产品密钥。")
    if not name:
        errors.append("方案名称不能为空。")
    if errors:
        raise HTTPException(422, "；".join(errors))
    try:
        filename, content, digest = renderers.output(p)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    now = int(time.time())
    stored = store.seal_plan(p)
    with store.connect() as db:
        if plan_id:
            db.execute("UPDATE plans SET name=?,data=?,updated_at=? WHERE id=?", (name, stored, now, plan_id))
        else:
            plan_id = db.execute("INSERT INTO plans(name,data,created_at,updated_at) VALUES (?,?,?,?)",
                                 (name, stored, now, now)).lastrowid
        version_id = db.execute("""INSERT INTO versions(plan_id,data,sha256,created_at,filename,output)
            VALUES (?,?,?,?,?,?)""", (plan_id, stored, digest, now, filename, store.seal_blob(content))).lastrowid
    store.audit("save_version", f"plan={plan_id} sha256={digest}")
    return {"id": plan_id, "version_id": version_id, "sha256": digest}


@app.get("/api/plans/{plan_id}/versions/{version_id}/preview")
def api_preview(request: Request, plan_id: int, version_id: int):
    require(request)
    p, filename, content, digest = get_version(plan_id, version_id)
    displayed = content.decode("utf-8")
    for value in (p.get("windows_password"), p.get("domain_password")):
        if value:
            displayed = displayed.replace(escape(value, quote=False), "********")
    for value in (p.get("password_hash"), p.get("windows_product_key", "").upper()):
        if value:
            displayed = displayed.replace(value, "********")
    return {"filename": filename, "content": displayed, "sha256": digest}


@app.delete("/api/plans/{plan_id}")
def api_delete_plan(request: Request, plan_id: int):
    require(request, request.headers.get("x-csrf-token", ""))
    with store.connect() as db:
        row = db.execute("SELECT name FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise HTTPException(404, "方案不存在")
        db.execute("DELETE FROM versions WHERE plan_id=?", (plan_id,))
        db.execute("DELETE FROM plans WHERE id=?", (plan_id,))
    store.audit("delete_plan", f"plan={plan_id}")
    return {"deleted": True}


@app.delete("/api/plans/{plan_id}/versions/{version_id}")
def api_delete_version(request: Request, plan_id: int, version_id: int):
    require(request, request.headers.get("x-csrf-token", ""))
    with store.connect() as db:
        row = db.execute("SELECT sha256 FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id)).fetchone()
        if not row:
            raise HTTPException(404, "版本不存在")
        latest = db.execute("SELECT id FROM versions WHERE plan_id=? ORDER BY id DESC LIMIT 1", (plan_id,)).fetchone()
        db.execute("DELETE FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id))
        if latest and latest["id"] == version_id:
            old = db.execute("SELECT data,created_at FROM versions WHERE plan_id=? ORDER BY id DESC LIMIT 1", (plan_id,)).fetchone()
            if old:
                db.execute("UPDATE plans SET data=?,updated_at=? WHERE id=?", (old["data"], old["created_at"], plan_id))
    store.audit("delete_version", f"plan={plan_id} version={version_id}")
    return {"deleted": True}


@app.post("/api/account/password")
async def api_change_password(request: Request):
    require(request, request.headers.get("x-csrf-token", ""))
    payload = await request.json()
    if not store.verify_password(str(payload.get("old", ""))):
        raise HTTPException(422, "原密码错误")
    try:
        store.change_password(str(payload.get("new", "")))
    except ValueError as e:
        raise HTTPException(422, str(e))
    store.audit("change_password", "admin")
    store.logout(request.cookies.get("session"))
    response = Response(status_code=204)
    response.delete_cookie("session")
    return response


@app.post("/plans/save")
async def save_plan(request: Request):
    form = await request.form()
    csrf = str(form.get("csrf", ""))
    require(request, csrf)
    plan_id = int(form["plan_id"]) if form.get("plan_id") else None
    previous = None
    if plan_id:
        with store.connect() as db:
            row = db.execute("SELECT data FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        previous = store.open_plan(row["data"])
    p = parse_form(form, previous)
    name = str(form.get("name", "")).strip()[:100]
    errors = renderers.validate(p)
    if p.get("windows_product_key_preset") not in ("none", "custom", "auto"):
        errors.append("产品密钥来源无效。")
    if p["system"] != "ubuntu" and p.get("windows_product_key_preset") == "custom" and not p.get("windows_product_key"):
        errors.append("选择手动填写时，请提供产品密钥；不使用密钥请选择“我没有密钥”。")
    if not name:
        errors.append("方案名称不能为空。")
    if errors:
        return view(request, "plan.html", csrf=csrf, plan={**p, "windows_password": "", "windows_product_key": "", "domain_password": ""}, name=name,
                    plan_id=plan_id, versions=[], error="；".join(errors), info="")
    filename, content, digest = renderers.output(p)
    now = int(time.time())
    stored = store.seal_plan(p)
    with store.connect() as db:
        if plan_id:
            db.execute("UPDATE plans SET name=?,data=?,updated_at=? WHERE id=?", (name, stored, now, plan_id))
        else:
            cur = db.execute("INSERT INTO plans(name,data,created_at,updated_at) VALUES (?,?,?,?)", (name, stored, now, now))
            plan_id = cur.lastrowid
        db.execute("INSERT INTO versions(plan_id,data,sha256,created_at,filename,output) VALUES (?,?,?,?,?,?)",
                   (plan_id, stored, digest, now, filename, store.seal_blob(content)))
    store.audit("save_version", f"plan={plan_id} sha256={digest}")
    return RedirectResponse(f"/plans/{plan_id}", 303)


def get_version(plan_id, version_id):
    with store.connect() as db:
        row = db.execute("SELECT data,sha256,filename,output FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id)).fetchone()
    if not row:
        raise HTTPException(404)
    p = store.open_plan(row["data"])
    if row["output"] is not None:
        return p, row["filename"], store.open_blob(row["output"]), row["sha256"]
    filename, content, digest = renderers.output(p)
    if digest != row["sha256"]:
        raise HTTPException(409, "该历史版本未保存原文件，当前渲染器无法准确复原，请使用当时下载的文件。")
    return p, filename, content, digest


@app.get("/plans/{plan_id}/versions/{version_id}/preview", response_class=HTMLResponse)
def preview(request: Request, plan_id: int, version_id: int):
    require(request)
    p, name, content, digest = get_version(plan_id, version_id)
    displayed = content.decode("utf-8")
    if p.get("windows_password"):
        displayed = displayed.replace(escape(p["windows_password"], quote=False), "********")
    if p.get("password_hash"):
        displayed = displayed.replace(p["password_hash"], "********")
    if p.get("windows_product_key"):
        displayed = displayed.replace(p["windows_product_key"].upper(), "********")
    if p.get("domain_password"):
        displayed = displayed.replace(escape(p["domain_password"], quote=False), "********")
    return view(request, "preview.html", plan_id=plan_id, version_id=version_id, filename=name, content=displayed,
                digest=digest, iso_name=p.get("iso_name", ""), notes=p.get("notes", ""),
                invalid_static_network=p.get("system") == "ubuntu" and p.get("ubuntu_network_mode") == "static"
                and "/" not in p.get("ubuntu_static_address", ""),
                is_manual=p.get("disk_mode") == "interactive",
                needs_key_choice=p.get("system") != "ubuntu" and p.get("windows_product_key_preset") == "none")


@app.get("/plans/{plan_id}/versions/{version_id}/download")
def download(request: Request, plan_id: int, version_id: int):
    require(request)
    p, filename, content, _ = get_version(plan_id, version_id)
    if p.get("system") == "ubuntu" and p.get("ubuntu_network_mode") == "static" and "/" not in p.get("ubuntu_static_address", ""):
        return RedirectResponse(f"/plans/{plan_id}/versions/{version_id}/preview", 303)
    media_type = "application/xml; charset=utf-8" if p["system"] != "ubuntu" else "text/yaml; charset=utf-8"
    store.audit("download", f"plan={plan_id} version={version_id} filename={filename}")
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"',
                                                        "Cache-Control": "no-store"})


def deletion_view(request: Request, *, title: str, detail: str, expected: str, action: str, back: str,
                  error: str = ""):
    return view(request, "confirm_delete.html", csrf=require(request), title=title, detail=detail,
                expected=expected, action=action, back=back, error=error)


@app.get("/plans/{plan_id}/delete", response_class=HTMLResponse)
def confirm_delete_plan(request: Request, plan_id: int):
    require(request)
    with store.connect() as db:
        row = db.execute("SELECT name FROM plans WHERE id=?", (plan_id,)).fetchone()
        count = db.execute("SELECT COUNT(*) FROM versions WHERE plan_id=?", (plan_id,)).fetchone()[0]
    if not row:
        raise HTTPException(404)
    return deletion_view(request, title="删除整个方案", detail=f"方案包含 {count} 个历史版本；删除后无法在平台中恢复。已绑定的 PXE 启动配置保留其文件快照。",
                         expected=row["name"], action=f"/plans/{plan_id}/delete", back=f"/plans/{plan_id}")


@app.post("/plans/{plan_id}/delete")
def delete_plan(request: Request, plan_id: int, csrf: str = Form(...), confirmation: str = Form(...)):
    require(request, csrf)
    with store.connect() as db:
        row = db.execute("SELECT name FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        if confirmation != row["name"]:
            return deletion_view(request, title="删除整个方案", detail="删除后无法在平台中恢复；已绑定的 PXE 启动配置保留其文件快照。",
                                 expected=row["name"], action=f"/plans/{plan_id}/delete", back=f"/plans/{plan_id}", error="输入的方案名称不一致。")
        db.execute("DELETE FROM versions WHERE plan_id=?", (plan_id,))
        db.execute("DELETE FROM plans WHERE id=?", (plan_id,))
    store.audit("delete_plan", f"plan={plan_id}")
    return RedirectResponse("/", 303)


@app.get("/plans/{plan_id}/versions/{version_id}/delete", response_class=HTMLResponse)
def confirm_delete_version(request: Request, plan_id: int, version_id: int):
    require(request)
    with store.connect() as db:
        row = db.execute("SELECT sha256 FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id)).fetchone()
    if not row:
        raise HTTPException(404)
    return deletion_view(request, title=f"删除版本 {version_id}",
                         detail=f"SHA-256：{row['sha256']}。删除后无法从方案下载该历史输出；若它是最后一个版本，方案参数仍作为草稿保留。已绑定的 PXE 启动配置保留其文件快照。",
                         expected=str(version_id), action=f"/plans/{plan_id}/versions/{version_id}/delete", back=f"/plans/{plan_id}")


@app.post("/plans/{plan_id}/versions/{version_id}/delete")
def delete_version(request: Request, plan_id: int, version_id: int, csrf: str = Form(...), confirmation: str = Form(...)):
    require(request, csrf)
    with store.connect() as db:
        row = db.execute("SELECT sha256 FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id)).fetchone()
        if not row:
            raise HTTPException(404)
        was_latest = db.execute("SELECT id FROM versions WHERE plan_id=? ORDER BY id DESC LIMIT 1", (plan_id,)).fetchone()[0] == version_id
        if confirmation != str(version_id):
            return deletion_view(request, title=f"删除版本 {version_id}", detail="删除后无法恢复这个历史输出。",
                                 expected=str(version_id), action=f"/plans/{plan_id}/versions/{version_id}/delete", back=f"/plans/{plan_id}", error="输入的版本号不一致。")
        db.execute("DELETE FROM versions WHERE plan_id=? AND id=?", (plan_id, version_id))
        if was_latest:
            latest = db.execute("SELECT data,created_at FROM versions WHERE plan_id=? ORDER BY id DESC LIMIT 1", (plan_id,)).fetchone()
            if latest:
                db.execute("UPDATE plans SET data=?,updated_at=? WHERE id=?", (latest["data"], latest["created_at"], plan_id))
    store.audit("delete_version", f"plan={plan_id} version={version_id} sha256={row['sha256']}")
    return RedirectResponse(f"/plans/{plan_id}", 303)
