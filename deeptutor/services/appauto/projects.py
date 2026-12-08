"""脚本工程库。

每个被测系统一个工程；每次保存是一个不可变版本（文件清单 + tar.gz）。智能体在沙箱里生成或修改脚本后提交一个版本，
换会话、沙箱被回收、技能升级之后都能取回；以后的无模型回归也从这里取脚本。
内容没有变化时不产生新版本。登录态和访问令牌都可以调用。
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import re
import tarfile
import uuid
from typing import Optional
from urllib.parse import urlparse

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .core import Ctx, app, auth_any, db, fail, log, need_role, now, ok, page_args, row, rows, s
from .store import store

MAX_ARCHIVE = 50 * 1024 * 1024      # 压缩包上限
MAX_UNPACKED = 200 * 1024 * 1024    # 解包后上限
MAX_FILES = 5000
MAX_TEXT = 512 * 1024               # 在线查看 / 对比的单文件上限
KINDS = ("web-ui", "api", "perf", "mobile", "other")
_KEY_RE = re.compile(r"[\s/\\?#%&=+\"'<>]+")   # 名称里不适合出现在标识中的字符（中文等保留）


def project_key(base_url: str = "", name: str = "") -> str:
    """工程的稳定标识：有被测地址时取 协议://主机[:端口]/目录（去掉末尾的文件名、查询串），否则取名称。
    带上目录是因为同一个域名下常常挂着多个系统（/app1/、/app2/）；查找时再按前缀兜底，见 find_project。"""
    u = urlparse(base_url.strip()) if base_url else None
    if u and u.scheme in ("http", "https") and u.hostname:
        port = f":{u.port}" if u.port and (u.scheme, u.port) not in (("http", 80), ("https", 443)) else ""
        path = u.path or "/"
        path = path[: path.rfind("/")] if not path.endswith("/") else path.rstrip("/")
        path = re.sub(r"/{2,}", "/", path).rstrip("/")
        return f"{u.scheme}://{u.hostname.lower()}{port}{path}"[:300]
    key = _KEY_RE.sub("-", name.strip().lower()).strip("-")
    return key[:120]


def find_project(tenant_id, kind: str, key: str):
    """按标识找工程。地址类标识找不到完全一致的时，按路径前缀兜底：
    1) 已有工程的地址是所查地址的上级目录（取最长的一个）；2) 所查地址是唯一一个已有工程的上级目录。
    这样用户这次给首页、下次给登录页，都能找回同一个工程；同域名下不同目录的系统不会串。"""
    if not key:
        return None
    p = row("SELECT * FROM projects WHERE tenant_id=? AND kind=? AND key=? AND deleted_at=''", (tenant_id, kind, key))
    if p or "://" not in key:
        return p
    origin = "/".join(key.split("/")[:3])
    cands = rows("SELECT * FROM projects WHERE tenant_id=? AND kind=? AND deleted_at='' AND (key=? OR key LIKE ?)", (tenant_id, kind, origin, origin + "/%"))
    up = [c for c in cands if key.startswith(c["key"] + "/")]
    if up:
        return max(up, key=lambda c: len(c["key"]))
    down = [c for c in cands if c["key"].startswith(key + "/")]
    return down[0] if len(down) == 1 else None


def read_archive(blob: bytes) -> dict:
    """校验 tar.gz 并生成文件清单 {路径: {sha256, size}}。拒绝绝对路径、上跳路径、链接和设备文件。"""
    if len(blob) > MAX_ARCHIVE:
        fail(413, f"压缩包超过 {MAX_ARCHIVE // 1024 // 1024} MB")
    manifest: dict[str, dict] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            for m in tar:
                if m.isdir():
                    continue
                name = m.name.lstrip("./") if m.name.startswith("./") else m.name
                if not m.isfile():
                    fail(400, f"压缩包里只能有普通文件：{m.name}")
                if not name or name.startswith("/") or ".." in name.split("/") or "\\" in name or len(name) > 400:
                    fail(400, f"压缩包里有不允许的路径：{m.name}")
                total += m.size
                if total > MAX_UNPACKED or len(manifest) >= MAX_FILES:
                    fail(413, "工程文件过多或过大")
                fh, digest, size = tar.extractfile(m), hashlib.sha256(), 0
                while fh:   # 分块读，避免大文件整个进内存
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    size += len(chunk)
                manifest[name] = {"sha256": digest.hexdigest(), "size": size}
    except (tarfile.TarError, EOFError, OSError):
        fail(400, "上传的不是有效的 tar.gz 压缩包")
    if not manifest:
        fail(400, "压缩包是空的")
    return manifest


def manifest_digest(manifest: dict) -> str:
    return hashlib.sha256(json.dumps({k: v["sha256"] for k, v in sorted(manifest.items())}, sort_keys=True).encode()).hexdigest()


def read_file(blob: bytes, path: str) -> Optional[bytes]:
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar:
            name = m.name[2:] if m.name.startswith("./") else m.name
            if m.isfile() and name == path:
                fh = tar.extractfile(m)
                return fh.read() if fh else b""
    return None


_SPEC_FILE = re.compile(r"\.(spec|test)\.(ts|js|mjs|cjs)$")
_SRC_FILE = re.compile(r"\.(ts|js|mjs|cjs)$")
# 脚本里用到浏览器的迹象：page / browser / context 夹具、page.xxx() 调用、Page / Locator 类型
_USES_BROWSER = re.compile(
    r"\{[^{}()]*\b(?:page|browser|context)\b[^{}()]*\}\s*(?:,\s*\w+\s*)?\)\s*=>"
    r"|\bpage\s*\.\s*\w+\s*\("
    r"|\b(?:Page|Locator|BrowserContext)\b"
    r"|\bnewPage\s*\(")
# 只发 HTTP 请求的迹象：request 夹具、APIRequestContext、request.newContext()
_USES_REQUEST = re.compile(
    r"\{[^{}()]*\brequest\b[^{}()]*\}\s*(?:,\s*\w+\s*)?\)\s*=>"
    r"|\bAPIRequestContext\b"
    r"|\brequest\s*\.\s*(?:newContext|get|post|put|patch|delete|head|fetch)\s*\(")
_IMPORT_FROM = re.compile(r"""(?:from|require\()\s*['"](\.{1,2}/[^'"]+)['"]""")
FACET_RULE = 2                         # 判断规则的版本：变了以后启动时把已有工程重算一遍
_FACET_MAX_FILE = 300 * 1024
_FACET_MAX_FILES = 400


def _sources(blob: bytes, manifest: dict) -> dict:
    """取出压缩包里的脚本源码（.ts / .js，不含依赖目录和过大的文件），用来判断工程里实际是什么测试。"""
    want = {k for k, v in manifest.items() if _SRC_FILE.search(k) and "node_modules/" not in k and v.get("size", 0) <= _FACET_MAX_FILE}
    out: dict[str, str] = {}
    if not want or not blob:
        return out
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            for m in tar:
                name = m.name[2:] if m.name.startswith("./") else m.name
                if m.isfile() and name in want and len(out) < _FACET_MAX_FILES:
                    fh = tar.extractfile(m)
                    out[name] = (fh.read() if fh else b"").decode("utf-8", "replace")
    except (tarfile.TarError, OSError):
        return {}
    return out


def _with_imports(path: str, sources: dict, depth: int = 3) -> str:
    """一个脚本文件连同它引用的本地文件（页面对象、夹具）的内容：浏览器操作通常写在页面对象里，不在用例文件里。"""
    seen, todo, text = {path}, [(path, 0)], []
    while todo:
        cur, d = todo.pop()
        body = sources.get(cur, "")
        text.append(body)
        if d >= depth:
            continue
        base = cur.rsplit("/", 1)[0] if "/" in cur else ""
        for rel in _IMPORT_FROM.findall(body):
            parts = (base.split("/") if base else []) + rel.split("/")
            norm: list = []
            for part in parts:
                if part == "..":
                    if norm:
                        norm.pop()
                elif part not in (".", ""):
                    norm.append(part)
            target = "/".join(norm)
            for cand in (target, target + ".ts", target + ".js", target + ".mjs", target + ".cjs", target + "/index.ts", target + "/index.js"):
                if cand in sources and cand not in seen:
                    seen.add(cand)
                    todo.append((cand, d + 1))
                    break
    return "\n".join(text)


def facets_of(manifest: dict, blob: bytes = b"") -> list:
    """工程里实际有什么：web = 操作浏览器的 Web 自动化脚本，api = 接口测试（接口套件，或只发 HTTP 请求的 Playwright 脚本）。

    按内容判断，不靠建工程时填的类型：对话里让智测专家「测一下这几个接口」，它写出来的是只用 request 的 Playwright 脚本，
    这样的工程是接口测试，不是 Web 自动化。看不出来的（没给压缩包、读不出源码）按 Web 自动化算。
    """
    web = api = False
    specs = [k for k in manifest if _SPEC_FILE.search(k) and "node_modules/" not in k]
    if specs:
        sources = _sources(blob, manifest)
        for path in specs:
            text = _with_imports(path, sources) if path in sources else ""
            if text and not _USES_BROWSER.search(text) and _USES_REQUEST.search(text):
                api = True
            else:
                web = True
    if "api/suite.json" in manifest:
        api = True
    mobile = any(k.startswith("mobile/") and k.endswith((".yaml", ".yml")) for k in manifest)      # Maestro 流程
    return (["web"] if web else []) + (["api"] if api else []) + (["mobile"] if mobile else [])


def refresh_facets() -> int:
    """判断规则变了以后，把已有工程按最新版本重算一遍类型标记。每个规则版本只做一次，返回改动的工程数。"""
    mark = row("SELECT value FROM settings WHERE key='_facet_rule'")
    if mark and (mark["value"] or {}).get("v") == FACET_RULE:
        return 0
    changed = 0
    for p in rows("SELECT id, facets, latest_seq FROM projects WHERE latest_seq > 0"):
        v = row("SELECT manifest, blob_key FROM project_versions WHERE project_id=? AND seq=?", (p["id"], p["latest_seq"]))
        if not v:
            continue
        try:
            blob = store.get(v["blob_key"]) if store.exists(v["blob_key"]) else b""
        except OSError:
            blob = b""
        new = facets_of(v["manifest"] or {}, blob)
        if new != (p["facets"] or []):
            db.execute("UPDATE projects SET facets=? WHERE id=?", (new, p["id"]))
            changed += 1
    db.execute("INSERT INTO settings(key,value,updated_at) VALUES('_facet_rule',?,?) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
               ({"v": FACET_RULE}, now()))
    return changed


def clean_tags(value) -> list:
    """标签：去空白、去重，最多 8 个，每个最多 20 个字。"""
    out: list = []
    for x in value if isinstance(value, list) else []:
        x = s(x, 20)
        if x and x not in out:
            out.append(x)
    return out[:8]


def project_out(p: dict) -> dict:
    out = {k: p[k] for k in ("id", "key", "name", "kind", "base_url", "description", "latest_seq", "created_at", "updated_at")}
    out.update(status=p.get("status") or "active", tags=p.get("tags") or [], facets=p.get("facets") or [], origin=p.get("origin") or {},
               archived_at=p.get("archived_at") or "", deleted_at=p.get("deleted_at") or "", deleted_by_name=p.get("deleted_by_name") or "")
    return out


def version_out(v: dict, with_manifest: bool = False) -> dict:
    out = {k: v[k] for k in ("id", "seq", "digest", "message", "source", "session_id", "file_count", "size", "stats", "created_by_name", "created_at")}
    out["stage"] = str((v.get("stats") or {}).get("stage") or "")      # 非空 = 阶段保存
    if v.get("_promoted"):
        out["promoted"] = True                                         # 这次保存把一个阶段保存的版本转成了正式版本
    if v.get("_replaced"):
        out["replaced"] = True                                         # 2.31：这次保存就地更新了同一个对话的阶段保存，没有新增版本
    out["agent_id"] = "" if v.get("agent_id") in (None, "-") else v["agent_id"]
    out["agent_name"] = v.get("agent_name") or ""
    if with_manifest:
        out["files"] = [{"path": k, **val} for k, val in sorted((v["manifest"] or {}).items())]
    return out


def get_project(ctx: Ctx, pid: str, binned: bool = False) -> dict:
    """回收站里的工程对所有业务接口都是「不存在」；只有恢复、彻底删除、回收站列表用 binned=True 取。"""
    p = row("SELECT * FROM projects WHERE id=? AND tenant_id=?", (pid, ctx.tenant_id))
    if not p or bool(p["deleted_at"]) != binned:
        fail(404, "工程不存在")
    return p


def get_version(p: dict, seq: str) -> dict:
    if seq in ("latest", "", None):
        v = row("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 1", (p["id"],))
    else:
        try:
            v = row("SELECT * FROM project_versions WHERE project_id=? AND seq=?", (p["id"], int(seq)))
        except ValueError:
            v = None
    if not v:
        fail(404, "版本不存在")
    return v


def origin_of(ctx: Ctx, via: str = "", session_id: str = "") -> dict:
    """工程是怎么来的。via：agent 对话里的智测专家 / manual 页面上新建 / import 从接口文档生成 / api 用访问令牌调接口。"""
    if not via:
        via = ("agent" if (ctx.token or {}).get("kind") == "sandbox" or session_id else "api") if ctx.via_token else "manual"
    return {"via": via, "session_id": session_id, "agent_id": "", "agent_name": "", "user_name": ctx.user_name}


def ensure_project(ctx: Ctx, *, kind: str, base_url: str, name: str, description: str = "", tags: Optional[list] = None, via: str = "", session_id: str = "") -> tuple[dict, bool]:
    kind = kind if kind in KINDS else "web-ui"
    key = project_key(base_url, name)
    if not key:
        fail(400, "请提供被测地址或工程名称")
    p = find_project(ctx.tenant_id, kind, key)
    if p:
        return p, False
    pid = uuid.uuid4().hex
    db.execute("INSERT INTO projects(id,tenant_id,key,name,kind,base_url,description,created_by,created_at,updated_at,tags,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT (tenant_id, kind, key) WHERE deleted_at = '' DO NOTHING",
               (pid, ctx.tenant_id, key, name or key, kind, base_url, description, ctx.user_id, now(), now(), clean_tags(tags), origin_of(ctx, via, session_id)))
    p = row("SELECT * FROM projects WHERE tenant_id=? AND kind=? AND key=? AND deleted_at=''", (ctx.tenant_id, kind, key))
    if p["id"] == pid and ctx.user_id:
        # 创建者是这个工程的负责人
        db.execute("INSERT INTO project_members(project_id,user_id,user_name,role,added_by_name,created_at) VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                   (pid, ctx.user_id, ctx.user_name, "lead", ctx.user_name, now()))
    return p, True


@app.get("/v1/projects")
async def list_projects(request: Request, ctx: Ctx = Depends(auth_any)):
    """工程列表。筛选：q 名称或地址 / kind / facet（web|api|code）/ status（active 默认 | archived | all）/ tag / via / mine=1 我负责的 / bin=1 回收站。
    排序 sort：activity 最近动态（默认）/ name / created / pass_rate / findings，order=asc|desc。"""
    from . import library
    return ok(await library.list_view(ctx, request))


@app.get("/v1/projects/lookup")
async def lookup_project(request: Request, ctx: Ctx = Depends(auth_any)):
    """按被测地址（或名称）找工程。找不到时 data 为 null，不报错：技能脚本靠它判断「有没有可恢复的工程」。"""
    kind = s(request.query_params.get("kind"), 20) or "web-ui"
    key = project_key(s(request.query_params.get("base_url"), 500), s(request.query_params.get("name"), 120))
    p = find_project(ctx.tenant_id, kind, key)
    if not p:
        return ok(None)
    v = row("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 1", (p["id"],))
    return ok({**project_out(p), "latest": version_out(v) if v else None})


@app.post("/v1/projects")
async def create_project(request: Request, ctx: Ctx = Depends(auth_any)):
    """新建工程；同一空间里同类型、同地址（没有地址时同名）的工程已经存在时返回已有的那个（created=false）。
    页面上的「新建工程」带 strict=true：已经存在就报 409，不悄悄复用。"""
    body = await request.json()
    kind = s(body.get("kind"), 20) or "web-ui"
    if body.get("strict") and kind not in KINDS:
        fail(400, "不支持的工程类型")
    base_url, name = s(body.get("base_url"), 500), s(body.get("name"), 120)
    if body.get("strict"):
        if not name:
            fail(400, "请填写工程名称")
        if base_url and not re.match(r"^https?://[^\s/]+", base_url):
            fail(400, "被测地址必须以 http:// 或 https:// 开头")
    p, created = ensure_project(ctx, kind=kind, base_url=base_url, name=name, description=s(body.get("description"), 500),
                                tags=body.get("tags"), session_id=s(body.get("session_id"), 80))
    if body.get("strict") and not created:
        fail(409, f"这个空间里已经有同类型、同地址的工程「{p['name']}」" + ("（已归档）" if p["status"] == "archived" else ""))
    return ok({**project_out(p), "created": created})


@app.get("/v1/projects/{pid}")
async def get_project_detail(pid: str, ctx: Ctx = Depends(auth_any)):
    from . import library
    get_project(ctx, pid)
    await library.resolve_agents(ctx, pid)
    vs = rows("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 50", (pid,))
    return ok({**library.enrich(ctx, [get_project(ctx, pid)])[0], "versions": [version_out(v) for v in vs]})


@app.put("/v1/projects/{pid}")
async def update_project(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    p = get_project(ctx, pid)
    body = await request.json()
    name = s(body.get("name"), 120) or p["name"]
    desc = s(body.get("description"), 500) if "description" in body else p["description"]
    tags = clean_tags(body.get("tags")) if "tags" in body else (p["tags"] or [])
    base_url, key = p["base_url"], p["key"]
    if "base_url" in body and s(body.get("base_url"), 500).strip().rstrip("/") != (p["base_url"] or "").rstrip("/"):
        # 改被测地址：工程是按「类型 + 地址」识别的，新地址不能和同类型的另一个工程撞上
        need_role(ctx, "lead", pid)
        base_url = s(body.get("base_url"), 500).strip()
        if not re.match(r"^https?://[^\s/]+", base_url):
            fail(400, "被测地址要以 http:// 或 https:// 开头")
        key = project_key(base_url, name)
        other = row("SELECT id, name FROM projects WHERE tenant_id=? AND kind=? AND key=? AND deleted_at='' AND id<>?", (p["tenant_id"], p["kind"], key, pid))
        if other:
            fail(409, f"工程「{other['name']}」已经在用这个地址：同一个地址和类型只能有一个工程")
    db.execute("UPDATE projects SET name=?, description=?, tags=?, base_url=?, key=?, updated_at=? WHERE id=?", (name, desc, tags, base_url, key, now(), pid))
    return ok(project_out(get_project(ctx, pid)))


@app.delete("/v1/projects/{pid}")
async def delete_project(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """删除工程 = 移进回收站（保留 DEEPTUTOR_APPAUTO_TRASH_DAYS 天，默认 30），期间可以恢复；到期或手动「彻底删除」时才真正清除。
    带 ?permanent=1 直接彻底删除（工程已在回收站里时就是彻底删除）。有执行在排队或进行中时不能删。"""
    from . import library
    if ctx.via_token:
        fail(403, "访问令牌不能删除工程，请登录后操作")
    p = row("SELECT * FROM projects WHERE id=? AND tenant_id=?", (pid, ctx.tenant_id))
    if not p:
        fail(404, "工程不存在")
    need_role(ctx, "lead", pid)
    if p["deleted_at"] or request.query_params.get("permanent") in ("1", "true"):
        return ok({"purged": True, "removed": await library.purge(p)})
    library.no_active_runs(pid, "删除")
    db.execute("UPDATE projects SET deleted_at=?, deleted_by_name=? WHERE id=?", (now(), ctx.user_name, pid))
    return ok({"purged": False, "purge_at": library.purge_at(now())})


@app.post("/v1/projects/{pid}/versions")
async def save_version(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """提交一个版本。请求体是工程目录的 tar.gz；message / source / session_id / stats 走查询参数。"""
    p = get_project(ctx, pid)
    if p["status"] == "archived":
        fail(409, "这个工程已归档，不能保存新版本；在工程的「设置」里取消归档后再试")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_ARCHIVE:
        fail(413, f"压缩包超过 {MAX_ARCHIVE // 1024 // 1024} MB")
    blob = await request.body()
    q = request.query_params
    try:
        stats = json.loads(q.get("stats") or "{}")
        if not isinstance(stats, dict):
            stats = {}
    except ValueError:
        stats = {}
    # 2.27：已有内容的工程，不让智测专家的一次保存悄悄去掉里面的用例和脚本（移动端的上传入口 2.24 起就有这道拦截，这里补上压缩包入口）。
    # 只管 source=agent（技能脚本存的；用访问令牌调用又没写 source 的也算）：人或流水线明确推上来的一整份工程，删掉文件是本意。
    # 放行的三种情况：以最新版为基础改的（base_version 对得上）；明确要整体替换（replace=1）；
    # 最新版就是这同一个对话存的（接着自己刚才的工作改，旧版技能不带 base_version 也不受影响）。
    session_id = s(q.get("session_id"), 80)
    source = s(q.get("source"), 20) or ("agent" if ctx.via_token else "manual")
    if source == "agent" and p["latest_seq"] and q.get("replace") not in ("1", "true") and s(q.get("base_version"), 12) != str(p["latest_seq"]):
        last = row("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 1", (pid,))
        if last and not (session_id and last["session_id"] == session_id):
            lost = would_drop(p["kind"], last, blob)
            if lost["cases"] or lost["scripts"]:
                msg = drop_message(p, lost)
                request.state.error = ("would_drop " + msg)[:300]
                return JSONResponse(status_code=409, content={"success": False, "code": "would_drop", "lost": lost, "latest_seq": p["latest_seq"], "error": msg, "message": msg})
    stage = s(q.get("stage"), 30)
    if stage:                                   # 2.28 阶段保存：对话还没做完时先存下来的一版（脚本写好还没跑、只跑通了一部分……）
        stats = {**stats, "stage": stage}
    v, unchanged = store_version(p, blob, message=s(q.get("message"), 300), source=source,
                                 session_id=session_id, stats=stats, user=(ctx.user_id, ctx.user_name))
    return ok({**version_out(v), "unchanged": unchanged, "project": project_out(get_project(ctx, pid))})


SCRIPT_FILES = {
    "web-ui": lambda n: n.startswith("e2e/tests/") and n.endswith((".spec.ts", ".spec.js", ".spec.mjs", ".setup.ts")),
    "mobile": lambda n: n.startswith("mobile/") and n.endswith((".yaml", ".yml")),
    "api": lambda n: n.startswith("api/suites/") and n.endswith(".json"),
}


def _case_ids(raw: Optional[bytes], key: str = "cases") -> list:
    try:
        doc = json.loads(raw or b"{}")
        return [str(c.get("id")) for c in (doc.get(key) if isinstance(doc, dict) else doc) or [] if isinstance(c, dict) and c.get("id")]
    except (ValueError, AttributeError, TypeError):
        return []


def would_drop(kind: str, last: dict, blob: bytes) -> dict:
    """这个压缩包如果存成新版本，最新版里的哪些用例说明和脚本会消失。读不出旧版本时当作没有损失（不因为存储问题挡住保存）。"""
    none = {"cases": [], "scripts": []}
    if not store.exists(last["blob_key"]):
        return none
    is_script = SCRIPT_FILES.get(kind) or (lambda n: False)
    try:
        new_files = set(read_archive(blob))
        old_blob = store.get(last["blob_key"])
        new_ids = set(_case_ids(read_file(blob, "specs/cases.json"))) | set(_case_ids(read_file(blob, "api/suite.json")))
        old_ids = _case_ids(read_file(old_blob, "specs/cases.json"))
        if kind == "api":
            old_ids += [i for i in _case_ids(read_file(old_blob, "api/suite.json")) if i not in old_ids]
    except (tarfile.TarError, OSError):
        return none
    return {"cases": [i for i in old_ids if i not in new_ids],
            "scripts": sorted(n for n in (last["manifest"] or {}) if is_script(n) and n not in new_files)}


def drop_message(p: dict, lost: dict) -> str:
    parts = []
    if lost["cases"]:
        parts.append(f"{len(lost['cases'])} 条用例（{'、'.join(lost['cases'][:8])}{' 等' if len(lost['cases']) > 8 else ''}）")
    if lost["scripts"]:
        parts.append(f"{len(lost['scripts'])} 个脚本文件（{'、'.join(x.rsplit('/', 1)[-1] for x in lost['scripts'][:5])}{' 等' if len(lost['scripts']) > 5 else ''}）")
    return (f"测试项目「{p['name']}」已经有内容（第 {p['latest_seq']} 版），这次保存会去掉其中的 {'和 '.join(parts)}，没有保存。"
            f"要在它的基础上增改：先把这个项目恢复到沙箱（project_sync.py restore --force；沙箱里新写的同名文件会被覆盖，先另存），改完再保存；"
            f"确实要删掉这些内容：保存时加 --replace。旧版本始终保留，可以在项目的「版本」里找回。")


def _replaceable(p: dict, last: dict, source: str, session_id: str, blob: bytes) -> bool:
    """上一版能不能就地更新：是阶段保存、和这次是同一个对话存的、没有执行记录和计划指着它，
    而且新内容没有比它少用例、少脚本（少了就另存一版，旧的那份留着能找回）。"""
    pid = p["id"]
    if not session_id or source != "agent" or last["session_id"] != session_id or (last["source"] or "") != "agent":
        return False
    if not (last["stats"] or {}).get("stage"):
        return False
    if row("SELECT id FROM exec_runs WHERE project_id=? AND version_seq=? LIMIT 1", (pid, last["seq"])):
        return False
    if row("SELECT id FROM plans WHERE project_id=? AND version_seq=? LIMIT 1", (pid, last["seq"])):
        return False
    lost = would_drop(p["kind"], last, blob)
    return not (lost["cases"] or lost["scripts"])


def store_version(p: dict, blob: bytes, *, message: str = "", source: str = "manual", session_id: str = "", stats: Optional[dict] = None, user: tuple = ("", "")) -> tuple[dict, bool]:
    """把一个 tar.gz 存成工程的新版本。内容和上一版相同时不产生新版本，返回 (版本, 是否未变化)。"""
    pid = p["id"]
    manifest = read_archive(blob)
    digest = manifest_digest(manifest)
    with db.tx():
        # 锁住工程行，保证版本号连续且同一内容不会并发写出两个版本
        db.execute("SELECT id FROM projects WHERE id=? FOR UPDATE", (pid,))
        last = row("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 1", (pid,))
        if last and last["digest"] == digest:
            if (last["stats"] or {}).get("stage") and not (stats or {}).get("stage"):
                # 2.28：上一版是阶段保存，之后内容没再变，这次是正式保存——把那一版转正，不然做完了还一直标着「没做完」
                merged = {**{k: v for k, v in (last["stats"] or {}).items() if k != "stage"}, **(stats or {})}
                db.execute("UPDATE project_versions SET stats=?, message=? WHERE id=?", (merged, message or last["message"], last["id"]))
                last = {**row("SELECT * FROM project_versions WHERE id=?", (last["id"],)), "_promoted": True}
            return last, True
        if last and _replaceable(p, last, source, session_id, blob):
            # 2.31：上一版是同一个对话的阶段保存，而且没有任何执行、计划用到它——就地更新，不再多出一个版本。
            # 一轮对话里「改脚本 → 全量执行 → 再改」会来回很多次，以前每次都留下一个版本（线上一次对话 18 分钟存了 9 版）。
            # 现在同一个对话只留下「当前进度」这一版，做完时它变成正式版本。别的对话、人、流水线存的版本不受影响。
            seq, vid, key = last["seq"], last["id"], last["blob_key"]
            store.put(key, blob)
            merged = stats or {}
            db.execute("UPDATE project_versions SET digest=?, message=?, file_count=?, size=?, manifest=?, stats=?, created_by=?, created_by_name=?, created_at=? WHERE id=?",
                       (digest, message, len(manifest), sum(v["size"] for v in manifest.values()), manifest, merged, user[0], user[1], now(), vid))
            db.execute("UPDATE projects SET updated_at=?, facets=? WHERE id=?", (now(), facets_of(manifest, blob), pid))
            replaced = True
        else:
            replaced = False
            seq = (last["seq"] if last else 0) + 1
            key = f"projects/{p['tenant_id']}/{pid}/v{seq}.tar.gz"
            store.put(key, blob)
            vid = uuid.uuid4().hex
        if not replaced:
            db.execute(
                "INSERT INTO project_versions(id,project_id,seq,digest,message,source,session_id,file_count,size,manifest,stats,blob_key,created_by,created_by_name,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (vid, pid, seq, digest, message, source, session_id, len(manifest), sum(v["size"] for v in manifest.values()), manifest, stats or {}, key,
                 user[0], user[1], now()))
            db.execute("UPDATE projects SET latest_seq=?, updated_at=?, facets=? WHERE id=?", (seq, now(), facets_of(manifest, blob), pid))
            if session_id and seq == 1 and not (p.get("origin") or {}).get("session_id") and (p.get("origin") or {}).get("via") in ("agent", "api", None):
                # 工程是这次对话建的，建的时候没带会话：用第 1 个版本的会话补上，之后据此查出是哪个智测专家
                db.execute("UPDATE projects SET origin = origin || ? WHERE id=?", ({"via": "agent", "session_id": session_id}, pid))
    v = row("SELECT * FROM project_versions WHERE id=?", (vid,))
    if replaced:
        v = {**v, "_replaced": True}
    try:                               # 用例索引跟着版本走；建不出来不影响保存
        from . import cases
        cases.reindex(p, v, blob)
    except Exception:                  # noqa: BLE001
        log.exception("用例索引建立失败：工程 %s 第 %s 版", pid, seq)
    try:                               # 评审记录也跟着版本走：哪些用例是新出的、哪些内容变了、是谁改的
        from . import review
        review.sync(row("SELECT * FROM projects WHERE id=?", (pid,)), v, blob)
    except Exception:                  # noqa: BLE001
        log.exception("评审记录更新失败：工程 %s 第 %s 版", pid, seq)
    from . import trace                # 需求点也跟着版本走（cases.json 里的 requirements）
    trace.auto_sync({**p, "latest_seq": seq}, v, blob, user[1])
    return v, False


@app.get("/v1/projects/{pid}/versions")
async def list_versions(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    get_project(ctx, pid)
    page, size = page_args(request)
    total = db.execute("SELECT COUNT(*) FROM project_versions WHERE project_id=?", (pid,)).fetchone()[0]
    vs = rows("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT ? OFFSET ?", (pid, size, (page - 1) * size))
    return ok({"items": [version_out(v) for v in vs], "total": total, "page": page, "page_size": size})


@app.get("/v1/projects/{pid}/versions/{seq}")
async def get_version_detail(pid: str, seq: str, ctx: Ctx = Depends(auth_any)):
    return ok(version_out(get_version(get_project(ctx, pid), seq), with_manifest=True))


@app.get("/v1/projects/{pid}/versions/{seq}/archive")
async def download_version(pid: str, seq: str, ctx: Ctx = Depends(auth_any)):
    v = get_version(get_project(ctx, pid), seq)
    if not store.exists(v["blob_key"]):
        fail(410, "这个版本的文件已不在存储里")
    return StreamingResponse(store.stream(v["blob_key"]), media_type="application/gzip",
                             headers={"Content-Disposition": f'attachment; filename="project-v{v["seq"]}.tar.gz"',
                                      "Content-Length": str(store.size(v["blob_key"])), "X-Appauto-Version": str(v["seq"])})


def _text(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return ""
    if len(data) > MAX_TEXT or b"\x00" in data[:8000]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


@app.get("/v1/projects/{pid}/versions/{seq}/file")
async def get_version_file(pid: str, seq: str, request: Request, ctx: Ctx = Depends(auth_any)):
    v = get_version(get_project(ctx, pid), seq)
    path = s(request.query_params.get("path"), 400)
    if path not in (v["manifest"] or {}):
        fail(404, "文件不存在")
    text = _text(read_file(store.get(v["blob_key"]), path))
    return ok({"path": path, **v["manifest"][path], "binary": text is None, "content": text or ""})


@app.get("/v1/projects/{pid}/diff")
async def diff_versions(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """两个版本之间的差异：文件级的增删改清单；带 patch=1 时附上文本文件的统一差异。"""
    p = get_project(ctx, pid)
    b = get_version(p, s(request.query_params.get("to")) or "latest")
    a_seq = s(request.query_params.get("from")) or str(b["seq"] - 1)
    a = get_version(p, a_seq) if a_seq != "0" else {"seq": 0, "manifest": {}, "blob_key": ""}
    ma, mb = a["manifest"] or {}, b["manifest"] or {}
    added = sorted(k for k in mb if k not in ma)
    removed = sorted(k for k in ma if k not in mb)
    modified = sorted(k for k in mb if k in ma and ma[k]["sha256"] != mb[k]["sha256"])
    out = {"from": a["seq"], "to": b["seq"], "added": added, "removed": removed, "modified": modified}
    if request.query_params.get("patch") == "1":
        blob_a = store.get(a["blob_key"]) if a["blob_key"] else None
        blob_b = store.get(b["blob_key"])
        patches, budget = [], 400 * 1024
        for path in (modified + added + removed)[:200]:
            ta = _text(read_file(blob_a, path)) if blob_a and path in ma else ""
            tb = _text(read_file(blob_b, path)) if path in mb else ""
            if ta is None or tb is None:
                patches.append({"path": path, "binary": True, "patch": ""})
                continue
            text = "".join(difflib.unified_diff(ta.splitlines(True), tb.splitlines(True), f"a/{path}", f"b/{path}", n=3))
            if len(text) > budget:
                patches.append({"path": path, "binary": False, "truncated": True, "patch": ""})
                continue
            budget -= len(text)
            patches.append({"path": path, "binary": False, "patch": text})
        out["patches"] = patches
    return ok(out)
