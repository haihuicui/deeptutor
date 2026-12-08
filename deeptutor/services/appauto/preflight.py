"""执行前检查（2.27）：在把任务交给节点之前，先看这次执行缺不缺东西。

目前只查接口测试工程的凭据。来由：线上接口工程累计 15 次「执行出错」里有 14 次是「缺少变量 API_KEY / API_TOKEN」——
套件的认证信息引用了一个变量，工程里却没有同名凭据。以前要等节点领了任务、解包、启动执行器之后才发现，
执行记录里多出一条「出错」，用户再回头去配。这个判断不需要节点：套件在工程版本里，凭据在平台上，触发时就能算出来。

判断规则和节点上的执行器（node/zhice_apitest/runner.py 的 auth_of / lacking_credentials）保持一致：
只看认证信息（套件 headers、默认 auth、凭据方案）里引用的变量；前面步骤 extract 出来的不算缺；
已标为跳过的用例不查。两处规则由 tests/test_preflight.py 对同一批套件比对，改一处要改另一处。

平台看不到的一种情况：变量是配在自建节点那台机器的系统环境变量里的。所以拦下来的时候允许调用方带 force 继续执行。
"""
from __future__ import annotations

import io
import json
import re
import tarfile
from typing import Any, Optional

# 和 zhice/apidata.py 的 VAR、SECRET_NAME 相同。这里各写一份：判断规则本身不依赖数据库，单元测试可以直接导入本模块。
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
SECRET_NAME = re.compile(r"(token|secret|password|passwd|pwd|api[_-]?key|authorization|cookie|credential)", re.I)


def auth_of(suite: dict, req: dict) -> tuple[dict, dict]:
    """这一步要带的凭据模板（请求头, 查询参数）。方案名写错时抛 KeyError，由调用方忽略（执行到那一步时报得更具体）。"""
    if req.get("no_auth"):
        return {}, {}
    names = req.get("auth")
    if names in (None, "", [], False):
        default = suite.get("auth")
        return (default if isinstance(default, dict) else {}), {}
    schemes = suite.get("auth_schemes") if isinstance(suite.get("auth_schemes"), dict) else {}
    headers, query = {}, {}
    for name in names if isinstance(names, list) else [names]:
        sc = schemes.get(str(name))
        if not isinstance(sc, dict):
            raise KeyError(str(name))
        headers.update(sc.get("headers") if isinstance(sc.get("headers"), dict) else {})
        query.update(sc.get("query") if isinstance(sc.get("query"), dict) else {})
    return headers, query


def lacking(suite: dict, case: dict, provided: set) -> list:
    """这条用例的认证信息里用到、但既不在套件 variables 里也没有同名凭据 / 环境变量的名字。"""
    known = set(suite["variables"].keys()) if isinstance(suite.get("variables"), dict) else set()
    out: list = []
    for step in case.get("steps") or []:
        if not isinstance(step, dict):
            continue
        req = step.get("request") if isinstance(step.get("request"), dict) else {}
        try:
            parts = [suite.get("headers") or {}, *auth_of(suite, req)]
        except KeyError:
            parts = [suite.get("headers") or {}]
        for name in VAR.findall(json.dumps(parts, ensure_ascii=False)):
            if name not in known and name not in provided and name not in out:
                out.append(name)
        if isinstance(step.get("extract"), dict):
            known.update(str(k) for k in step["extract"])
    return out


def _suites(blob: bytes, files: list) -> list:
    """这次执行会读的套件文件。和节点一致：没有指定文件时读 suite.json 和 suites/*.json（工程里的 api/ 目录下）。"""
    docs: dict[str, Any] = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar:
            name = m.name[2:] if m.name.startswith("./") else m.name
            if not m.isfile() or not name.endswith(".json") or m.size > 8 * 1024 * 1024:
                continue
            rel = name[4:] if name.startswith("api/") else None
            if rel is None:
                continue
            wanted = rel in files if files else (rel == "suite.json" or (rel.startswith("suites/") and "/" not in rel[7:]))
            if not wanted:
                continue
            try:
                docs[rel] = json.loads(tar.extractfile(m).read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
    return [d for _n, d in sorted(docs.items(), key=lambda kv: (kv[0] != "suite.json", kv[0]))
            if isinstance(d, dict) and isinstance(d.get("cases"), list)]


def check_api(project: dict, version_seq: int, provided: set, selector: Optional[dict] = None) -> dict:
    """接口测试工程的一次执行缺不缺凭据。读不出套件时返回 checked=False：不拦，让执行器自己报。"""
    from .core import row
    from .store import store
    out = {"checked": False, "ok": True, "total": 0, "runnable": 0, "blocked": 0, "skipped": 0, "missing": []}
    v = row("SELECT blob_key FROM project_versions WHERE project_id=? AND seq=?", (project["id"], version_seq))
    if not v or not store.exists(v["blob_key"]):
        return out
    selector = selector or {}
    try:
        pattern = re.compile(selector["grep"]) if selector.get("grep") else None
        suites = _suites(store.get(v["blob_key"]), [str(f) for f in selector.get("files") or []])
    except (re.error, tarfile.TarError, OSError):
        return out
    if not suites:
        return out
    need: dict[str, int] = {}
    for suite in suites:
        for case in suite["cases"]:
            if not isinstance(case, dict):
                continue
            text = " ".join([str(case.get("id") or ""), str(case.get("title") or "")] + [str(t) for t in case.get("tags") or []])
            if pattern is not None and not pattern.search(text):
                continue
            out["total"] += 1
            if case.get("skip"):
                out["skipped"] += 1
                continue
            miss = lacking(suite, case, provided)
            if miss:
                out["blocked"] += 1
                for n in miss:
                    need[n] = need.get(n, 0) + 1
            else:
                out["runnable"] += 1
    out["checked"] = True
    out["missing"] = [{"name": n, "cases": c, "secret": bool(SECRET_NAME.search(n))} for n, c in need.items()]
    out["ok"] = not (out["missing"] and out["runnable"] == 0)
    return out


# --------------------------------------------------------------------------- 网页自动化工程（2.30）
# 对话里做出来的网页工程，账号密码是脚本从环境变量里读的（process.env.TEST_PASSWORD）。账号只在沙箱里有、平台的项目里没有时，
# 拿到平台上跑（手动、流水线），登录相关的用例会全部失败，报的是 locator.fill: expected string, got undefined，看不出原因。
# 这里在发起之前把脚本读一遍：哪些环境变量是「没有就不行」的、项目里有没有。
WEB_ENV_REF = re.compile(r"process\.env(?:\.([A-Za-z_][A-Za-z0-9_]*)|\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\])")
WEB_IMPORT = re.compile(r"""(?:from\s+|require\(\s*|import\s*\(\s*|import\s+)['"](\.{1,2}/[^'"]+)['"]""")
WEB_TEST = re.compile(r"""(?<![\w.])(?:test|it)(\.(?:only|skip|fixme|fail|slow))?\(\s*(['"`])((?:\\.|(?!\2).)*)\2""")
WEB_BUILTIN = {"BASE_URL", "CI", "NODE_ENV", "DEBUG", "TZ", "LANG", "HOME", "PATH", "HEADLESS", "HEADED"}
WEB_BUILTIN_PREFIX = ("E2E_", "PW", "PLAYWRIGHT_", "CRED_", "ZHICE_", "DT_", "npm_")
WEB_CODE_EXT = (".ts", ".js", ".mjs", ".cjs", ".tsx", ".jsx")


def web_required(text: str) -> set:
    """一个脚本文件里「没有就不行」的环境变量：后面跟着 || 或 ?? 给了默认值的不算；用它来决定跳过用例的（test.skip(!process.env.X …)）不算。"""
    need, optional = set(), set()
    for m in WEB_ENV_REF.finditer(text):
        name = m.group(1) or m.group(2)
        if name in WEB_BUILTIN or name.startswith(WEB_BUILTIN_PREFIX):
            continue
        tail = text[m.end():m.end() + 12].lstrip("! \t")
        head = text[max(0, m.start() - 60):m.start()]
        if tail.startswith(("||", "??")) or re.search(r"\.(?:skip|fixme)\([^;\n]*$", head):
            optional.add(name)
        else:
            need.add(name)
    return need - optional


def _web_files(blob: bytes) -> tuple[dict, set]:
    """工程里 e2e/ 下的脚本文件（不含依赖、结果），以及随工程一起保存的公开演示账号（e2e/.env.local）里已经有的变量名。"""
    files: dict[str, str] = {}
    builtin: set = set()
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar:
            name = m.name[2:] if m.name.startswith("./") else m.name
            if not m.isfile() or not name.startswith("e2e/") or "/node_modules/" in name or name.startswith(("e2e/results/", "e2e/playwright-report/", "e2e/test-results/")):
                continue
            if name == "e2e/.env.local" and m.size < 64 * 1024:
                for line in tar.extractfile(m).read().decode("utf-8", "replace").splitlines():
                    if "=" in line and not line.lstrip().startswith("#"):
                        builtin.add(line.split("=", 1)[0].strip())
            elif name.endswith(WEB_CODE_EXT) and m.size < 2 * 1024 * 1024:
                files[name[4:]] = tar.extractfile(m).read().decode("utf-8", "replace")
    return files, builtin


def _web_resolve(base: str, spec: str, files: dict) -> str:
    import posixpath
    target = posixpath.normpath(posixpath.join(posixpath.dirname(base), spec))
    for cand in [target] + [target + ext for ext in WEB_CODE_EXT] + [target + "/index" + ext for ext in WEB_CODE_EXT]:
        if cand in files:
            return cand
    return ""


def check_web(project: dict, version_seq: int, provided: set, selector: Optional[dict] = None) -> dict:
    """网页工程的一次执行缺不缺脚本要读的环境变量。按文件算：一个用例文件（连同它引用的页面对象、登录步骤）要读的变量项目里没有，
    这个文件里的用例都算「会失败」。读不出脚本时返回 checked=False：不拦。"""
    from .core import row
    from .store import store
    out = {"checked": False, "ok": True, "kind": "web-ui", "total": 0, "runnable": 0, "blocked": 0, "skipped": 0, "missing": []}
    v = row("SELECT blob_key FROM project_versions WHERE project_id=? AND seq=?", (project["id"], version_seq))
    if not v or not store.exists(v["blob_key"]):
        return out
    selector = selector or {}
    try:
        pattern = re.compile(selector["grep"]) if selector.get("grep") else None
        files, builtin = _web_files(store.get(v["blob_key"]))
    except (re.error, tarfile.TarError, OSError):
        return out
    specs = sorted(f for f in files if re.search(r"\.(?:spec|test)\.[cm]?[jt]sx?$", f))
    if not specs:
        return out
    have = set(provided) | builtin
    direct = {f: web_required(text) - have for f, text in files.items()}
    deps = {f: [d for d in (_web_resolve(f, s, files) for s in WEB_IMPORT.findall(text)) if d] for f, text in files.items()}

    def closure(start: str) -> set:
        seen, stack, need = set(), [start], set()
        while stack:
            f = stack.pop()
            if f in seen:
                continue
            seen.add(f)
            need |= direct.get(f, set())
            stack.extend(deps.get(f, []))
        return need
    # 登录步骤（*.setup.ts、全局 setup）和配置文件要读的变量，所有用例都受影响
    shared = set()
    for f in files:
        if re.search(r"\.setup\.[cm]?[jt]s$", f) or re.search(r"(?:^|/)global[-_.]?setup\.[cm]?[jt]s$", f, re.I) or re.search(r"(?:^|/)playwright\.config\.[cm]?[jt]s$", f):
            shared |= closure(f)
    wanted = [str(x).replace("\\", "/") for x in selector.get("files") or []]
    need: dict[str, int] = {}
    for f in specs:
        if wanted and not any(f == w or f.endswith("/" + w) or w.endswith("/" + f) or w.split(":")[0].endswith(f) for w in wanted):
            continue
        miss = closure(f) | shared
        for m in WEB_TEST.finditer(files[f]):
            title = m.group(3)
            if pattern is not None and not pattern.search(f + " " + title):
                continue
            out["total"] += 1
            if m.group(1) in (".skip", ".fixme"):
                out["skipped"] += 1
            elif miss:
                out["blocked"] += 1
                for n in miss:
                    need[n] = need.get(n, 0) + 1
            else:
                out["runnable"] += 1
    if not out["total"]:
        return out
    out["checked"] = True
    out["missing"] = [{"name": n, "cases": c, "secret": bool(SECRET_NAME.search(n))} for n, c in sorted(need.items())]
    out["ok"] = not (out["missing"] and out["runnable"] == 0)
    return out


def message(pf: dict, env_name: str = "") -> str:
    names = "、".join(m["name"] for m in pf["missing"])
    where = f"（执行环境：{env_name}）" if env_name else ""
    if pf.get("kind") == "web-ui":
        how = "到项目的「设置 → 环境与凭据」里添加同名凭据后再执行；这个项目是在对话里做的话，回到那个对话让专家重新保存一次，测试账号会自动同步过来。"
        if not pf["ok"]:
            return (f"还不能执行：脚本要从环境变量里读 {names}，但项目里没有同名的凭据或环境变量{where}，"
                    f"选中的 {pf['blocked']} 条用例都会因为拿不到它而失败。{how}")
        return (f"有 {pf['blocked']} 条用例要用到 {names}，但项目里没有同名的凭据或环境变量{where}，这些用例会失败，其余 {pf['runnable']} 条照常执行。{how}")
    if not pf["ok"]:
        return (f"还不能执行：套件的认证信息用到了 {names}，但工程里没有同名的凭据或环境变量{where}，"
                f"选中的 {pf['blocked']} 条用例一条都跑不了。到工程的「设置 → 环境与凭据」里添加同名凭据后再执行；配好之前重新发起，结果不会变。")
    return (f"有 {pf['blocked']} 条用例因为缺少 {names} 不会执行（会标为跳过），其余 {pf['runnable']} 条照常执行。"
            f"到工程的「设置 → 环境与凭据」里添加同名凭据后，它们就能执行。")
