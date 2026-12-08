"""2.24：手机 App 执行时，执行页上直接看进度、每条的结果和设备的实时画面。"""
import importlib.util
import os
import subprocess
import sys
import threading
import time

import httpx
import pytest

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from test_appauto_mobile import ALICE, API, BOB, EMU, GZ, NODE, PHONE, archive, claim, data, dev, node_env

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64


@pytest.fixture(scope="module")
def ctx(svc):
    with httpx.Client(base_url=API, timeout=30) as api:
        p = data(api.post("/v1/projects", headers=ALICE, json={"kind": "mobile", "name": "实时画面 App", "strict": True}))
        data(api.post(f"/v1/projects/{p['id']}/versions", headers={**ALICE, **GZ}, content=archive()))
        data(api.put("/v1/secrets", headers=ALICE, json={"project_id": p["id"], "name": "TEST_PASSWORD", "value": "S3cret-Pass!"}))
        node = data(api.post("/v1/nodes", headers=ALICE, json={"name": "看画面的电脑"}))
        yield {"project": p, "token": node["token"], "node": node}
        api.delete(f"/v1/nodes/{node['id']}", headers=ALICE)


def test_live_progress_reads_finished_flows(tmp_path):
    spec = importlib.util.spec_from_file_location("zhice_node_live", NODE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    logf = tmp_path / "run.log"
    logf.write_text("设备：测试机（R58M123ABC，Android 14）\n[1/3] login.yaml › 用例1\n  通过，12 秒\n[2/3] cart.yaml › 用例2\n  失败，30 秒\n    Assertion is false\n[3/3] pay.yaml › 用例3\n", encoding="utf-8")
    body = mod.live_progress(str(logf))
    assert body["progress"]["started"] == 3 and body["progress"]["planned"] == 3 and body["progress"]["current"] == "用例3"
    assert body["progress"]["done"] == [{"title": "用例1", "status": "passed", "sec": 12}, {"title": "用例2", "status": "failed", "sec": 30}]
    assert mod.DEVICE_RE.search(logf.read_text(encoding="utf-8")).group(1) == "R58M123ABC"
    logf.write_text("Running 3 tests using 1 worker\n[1/3] [chromium] › a.spec.ts › 标题\n", encoding="utf-8")      # Web：没有逐条结果行，不猜
    assert "done" not in mod.live_progress(str(logf))["progress"]


def test_screen_only_while_someone_watches(api, ctx):
    pid, node = ctx["project"]["id"], {"Authorization": f"Bearer {ctx['token']}"}
    run = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={}))
    rid = run["id"]
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE).status_code == 404            # 还在排队
    assert claim(api, ctx["token"], [dev(EMU)])["run"]["id"] == rid
    # 没人看：心跳不要画面
    hb = data(api.post(f"/v1/node/runs/{rid}/heartbeat", headers=node, json={"log_tail": "[1/3] a.yaml › 用例1\n", "progress": {"started": 1, "planned": 3, "current": "用例1"}}))
    assert hb == {"cancel": False, "screen": False}
    # 有人打开执行页：第一次还没有画面，但节点下一次心跳就知道要传了
    r = api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE)
    assert r.status_code == 404 and "还没有画面" in r.text
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=BOB).status_code == 404               # 别的空间：看不到，也不算「有人在看」
    hb = data(api.post(f"/v1/node/runs/{rid}/heartbeat", headers=node, json={"progress": {"started": 2, "planned": 3, "current": "用例2", "done": [
        {"title": "用例1", "status": "passed", "sec": 12}, {"title": "x" * 500, "status": "weird", "sec": "abc"}, "bad"]}}))
    assert hb["screen"] is True
    assert api.post(f"/v1/node/runs/{rid}/screen", headers=node, content=b"<html>not an image</html>").status_code == 400
    assert data(api.post(f"/v1/node/runs/{rid}/screen", headers=node, content=PNG)) == {"screen": True, "bytes": len(PNG)}
    r = api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE)
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png" and r.headers["cache-control"] == "no-store"
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=BOB).status_code == 404
    assert api.get(f"/v1/exec/runs/{rid}/screen").status_code in (401, 403)
    # 执行中的详情里带着已经跑完的那几条
    t = data(api.get(f"/v1/exec/runs/{rid}", headers=ALICE))["totals"]
    assert t["partial"] and t["started"] == 2 and t["passed"] == 1 and t["failed"] == 1 and [d["status"] for d in t["done"]] == ["passed", "failed"]
    assert len(t["done"][1]["title"]) == 200 and t["done"][1]["sec"] == 0
    # 别的节点不能往这次执行里传画面
    other = data(api.post("/v1/nodes", headers=ALICE, json={"name": "另一台"}))
    assert api.post(f"/v1/node/runs/{rid}/screen", headers={"Authorization": f"Bearer {other['token']}"}, content=PNG).status_code == 404
    api.delete(f"/v1/nodes/{other['id']}", headers=ALICE)
    # 执行结束：画面删掉，不再给，也不再收
    data(api.post(f"/v1/node/runs/{rid}/complete", headers=node, json={"status": "error", "error": "测试收尾"}))
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE).status_code == 404
    assert data(api.post(f"/v1/node/runs/{rid}/screen", headers=node, content=PNG)) == {"screen": False}
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE).status_code == 404


def test_web_run_has_no_screen(api):
    web = data(api.post("/v1/projects", headers=ALICE, json={"base_url": "https://m.example.com/", "name": "没有画面的 Web 工程"}))
    r = api.get("/v1/exec/runs/nope/screen", headers=ALICE)
    assert r.status_code == 404
    api.delete(f"/v1/projects/{web['id']}", headers=ALICE)


def test_node_uploads_screen_during_run(api, ctx, tmp_path, svc):
    """整条链路：节点真的在跑（假 Maestro 每条慢 2 秒），执行页一边轮询画面一边看进度。"""
    pid = ctx["project"]["id"]
    run = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={}))
    rid, seen = run["id"], {"shots": 0, "done": 0, "status": set()}
    proc = subprocess.Popen([sys.executable, str(NODE)], env=node_env(tmp_path, ctx["token"], FAKE_MAESTRO_SLEEP="2", DT_NODE_BEAT="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []
    threading.Thread(target=lambda: out.extend(proc.stdout), daemon=True).start()
    end = time.time() + 90
    while proc.poll() is None and time.time() < end:
        r = api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE)
        if r.status_code == 200:
            assert r.content.startswith(b"\x89PNG")
            seen["shots"] += 1
        d = data(api.get(f"/v1/exec/runs/{rid}", headers=ALICE))
        seen["status"].add(d["status"])
        if d["status"] == "running":
            seen["done"] = max(seen["done"], len((d["totals"] or {}).get("done") or []))
        time.sleep(0.5)
    proc.wait(timeout=30)
    text = "".join(out)
    assert "已交回结果：passed" in text, text
    assert seen["shots"] >= 2, (seen, text)                    # 执行中拿到了画面
    assert seen["done"] >= 1, (seen, text)                     # 执行中就看到了已经跑完的流程
    d = data(api.get(f"/v1/exec/runs/{rid}", headers=ALICE))
    assert d["status"] == "passed" and d["totals"]["total"] == 3 and "done" not in d["totals"] and not d["totals"].get("partial")
    assert api.get(f"/v1/exec/runs/{rid}/screen", headers=ALICE).status_code == 404
    data_dir = svc.data_dir
    if os.path.isdir(os.path.join(data_dir, "runscreens")):
        assert not [f for f in os.listdir(os.path.join(data_dir, "runscreens")) if f.startswith(rid)]


def test_same_name_upload_cannot_silently_drop_cases(api):
    """线上出过：新对话里没有恢复工程就按同名入库，把原有的用例说明和流程整体换没了。现在平台不保存，说清楚会少什么。"""
    import json as _json
    flow = "appId: com.example.shop\nname: {n}\n---\n- launchApp\n"
    full = [{"path": f"mobile/flows/TC-00{i}-x.yaml", "content": flow.format(n=f"TC-00{i} 用例{i}")} for i in (1, 2, 3)] + \
           [{"path": "specs/cases.json", "content": _json.dumps({"cases": [{"id": f"TC-00{i}", "title": f"用例{i}"} for i in (1, 2, 3, 4)]}, ensure_ascii=False)}]
    r = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": full, "message": "首次生成"}))
    pid = r["project"]["id"]
    assert r["created"] and r["version"]["seq"] == 1
    # 另一个对话：只有 2 条流程、没有用例说明，按同名保存 → 拒绝，项目不变
    part = [{"path": f"mobile/flows/TC-00{i}-y.yaml", "content": flow.format(n=f"TC-00{i} 另写的{i}")} for i in (1, 2)]
    bad = api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": part, "message": "首次生成"})
    body = bad.json()
    assert bad.status_code == 409 and body["code"] == "would_drop" and body["latest_seq"] == 1
    assert body["lost"]["cases"] == ["TC-001", "TC-002", "TC-003", "TC-004"] and len(body["lost"]["flows"]) == 3
    assert "mobile.py pull --name" in body["message"] and "--replace" in body["message"] and "4 条用例" in body["message"]
    assert data(api.get(f"/v1/projects/{pid}", headers=ALICE))["latest_seq"] == 1
    # 在最新版的基础上改（base_version 对得上）：删掉一条也放行
    less = [f for f in full if "TC-003-x" not in f["path"]]
    r = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": less, "base_version": 1}))
    assert r["version"]["seq"] == 2
    # 基础版本已经过时（别人后来又存过）：同样拒绝
    assert api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": part, "base_version": 1}).status_code == 409
    # 只增不减：不需要任何声明
    more = less + [{"path": "mobile/flows/TC-005-new.yaml", "content": flow.format(n="TC-005 新增")}]
    r = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": more}))
    assert r["version"]["seq"] == 3
    # 明确整体替换
    r = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "覆盖保护 App", "files": part, "replace": True}))
    assert r["version"]["seq"] == 4
    api.delete(f"/v1/projects/{pid}", headers=ALICE)


def test_swap_in_when_rename_is_refused(tmp_path, monkeypatch):
    """Windows 上见过：新版本下载好了，但改名换文件被拒绝（WinError 5）。这时直接把内容写进去；写也不行才报错并说清楚怎么办。"""
    spec = importlib.util.spec_from_file_location("zhice_node_swap", NODE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    dest, new = tmp_path / "deeptutor_node.py", tmp_path / "deeptutor_node.py.new"
    dest.write_bytes(b"old")
    new.write_bytes(b"new")
    os.chmod(dest, 0o444)                                   # 只读：先去掉只读再换
    mod._swap_in(str(new), str(dest), b"new")
    assert dest.read_bytes() == b"new" and not new.exists()

    def refuse(a, b):
        raise PermissionError(5, "拒绝访问。")
    new.write_bytes(b"newer")
    monkeypatch.setattr(mod.os, "replace", refuse)
    mod._swap_in(str(new), str(dest), b"newer")           # 改名不行：原地写入
    assert dest.read_bytes() == b"newer" and not new.exists()
    new.write_bytes(b"x")
    real_open = open

    def no_write(path, mode="r", *a, **kw):
        if str(path) == str(dest) and "w" in mode:
            raise PermissionError(5, "拒绝访问。")
        return real_open(path, mode, *a, **kw)
    monkeypatch.setattr("builtins.open", no_write)
    with pytest.raises(RuntimeError) as err:
        mod._swap_in(str(new), str(dest), b"x")
    assert "换不掉" in str(err.value) and dest.read_bytes() == b"newer" and not new.exists()


# --------------------------------------------------------------------------- 2.25 / 节点 1.5.7：网页执行的逐条结果、实时画面、有头执行
JPEG = b"\xff\xd8\xff\xe0" + b"j" * 64 + b"\xff\xd9"
PW_CLI = "/usr/lib/node_modules/@playwright/test/cli.js"


def load_node(name):
    spec = importlib.util.spec_from_file_location(name, NODE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_playwright_list_output_is_read():
    mod = load_node("zhice_node_pwlist")
    text = ("\nRunning 5 tests using 2 workers\n\n  ✓  1 [chromium] › tests/a.spec.ts:3:5 › 登录 › TC-001 正常登录 (1.2s)\n  ✘  2 [chromium] › tests/a.spec.ts:9:5 › 登录 › TC-002 密码错误 (8.0s)\n"
            "  ✘  3 [chromium] › tests/a.spec.ts:9:5 › 登录 › TC-002 密码错误 (retry #1) (8.1s)\n  -  4 [chromium] › tests/a.spec.ts:20:5 › TC-003 跳过的\n"
            "  ✘  5 [chromium] › tests/b.spec.ts:3:5 › TC-004 先失败 (900ms)\n  ✓  6 [chromium] › tests/b.spec.ts:3:5 › TC-004 先失败 (retry #1) (2.0m)\n  ok  7 [chromium] › tests/b.spec.ts:9:5 › TC-005 Windows 上的写法 (3.4s)\n"
            "\n  1) [chromium] › tests/a.spec.ts:9:5 › 登录 › TC-002 密码错误 ────\n\n    Error: expect(received).toBe(expected)\n")
    got = mod.playwright_progress(text)
    assert got["planned"] == 5 and got["started"] == 5 and got["current"] == ""
    assert got["done"] == [{"title": "TC-001 正常登录", "status": "passed", "sec": 1}, {"title": "TC-002 密码错误", "status": "failed", "sec": 8},
                           {"title": "TC-004 先失败", "status": "flaky", "sec": 120}, {"title": "TC-005 Windows 上的写法", "status": "passed", "sec": 3}]
    assert mod.playwright_progress("没有 Playwright 的输出") is None


# test_web_run_options (web-ui nodes) is not part of App 自动化: DeepTutor runs web tests in WebAuto.


@pytest.mark.skipif(not os.path.exists(PW_CLI), reason="这台机器没有装 Playwright")
def test_playwright_live_with_real_browser(tmp_path, monkeypatch):
    """真的 Playwright + 无头 Chromium：套上节点的配置后，逐条结果认得出来，执行过程中拿得到画面帧；工程原来的报告照常产出。"""
    mod = load_node("zhice_node_pwreal")
    proj, bindir = tmp_path / "e2e", tmp_path / "bin"
    (proj / "tests").mkdir(parents=True)
    (proj / "node_modules" / "@playwright").mkdir(parents=True)
    os.symlink(os.path.dirname(PW_CLI), proj / "node_modules" / "@playwright" / "test")
    bindir.mkdir()
    (bindir / "playwright").write_text(f'#!/bin/sh\nexec node {PW_CLI} "$@"\n')
    os.chmod(bindir / "playwright", 0o755)
    (proj / "playwright.config.ts").write_text(
        "import { defineConfig } from '@playwright/test';\nexport default defineConfig({ testDir: './tests', workers: 1, retries: 0,\n"
        "  reporter: [['line'], ['json', { outputFile: 'results/results.json' }]],\n"
        "  use: { headless: true, screenshot: 'only-on-failure', trace: { mode: 'on-first-retry', screenshots: false, snapshots: true, sources: false }, video: 'off' } });\n")
    (proj / "tests" / "a.spec.ts").write_text(
        "import { test, expect } from '@playwright/test';\nfor (const n of [1, 2]) test(`TC-00${n} 点按钮`, async ({ page }) => {\n"
        "  await page.setContent('<h1 id=h>start</h1><button onclick=\"h.textContent=Date.now()\">go</button>');\n"
        "  for (let i = 0; i < 5; i++) { await page.click('button'); await page.waitForTimeout(500); }\n  if (n === 2) expect(1).toBe(2);\n});\n")
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "CI": "1"}
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setenv("DT_NODE_DESKTOP", "0")
    pack = {"dir": str(proj)}
    # 没有桌面的节点上要求有头：不加 --headed，写明原因；配置套上了，画面帧可用
    cmd, notes, frames = mod.playwright_live(pack, ["playwright", "test", "--grep", "TC-"], {"headed": True, "live_screen": True}, env)
    assert cmd == ["playwright", "test", "--config", "zhice.live.config.ts", "--grep", "TC-"] and frames is True and env["DT_LIVE_SCREEN"] == "1"
    assert notes == ["这台节点没有桌面，有头执行无从显示，按无头执行"]
    monkeypatch.setenv("DT_NODE_DESKTOP", "1")
    assert mod.playwright_live(pack, ["playwright", "test"], {"headed": True}, dict(env))[0] == ["playwright", "test", "--headed", "--config", "zhice.live.config.ts"]
    # 入口自己指定了配置：不套
    assert mod.playwright_live(pack, ["playwright", "test", "--config", "x.ts"], {}, dict(env))[0] == ["playwright", "test", "--config", "x.ts"]
    assert mod.playwright_live(pack, ["pytest", "-q"], {"headed": True}, dict(env)) == (["pytest", "-q"], [], False)
    logf = tmp_path / "run.log"
    seen = set()
    with open(logf, "wb") as out:
        proc = subprocess.Popen(cmd, cwd=proj, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        page = ""
        while proc.poll() is None:
            path, page = mod.newest_frame(str(proj), page)
            if path:
                try:
                    raw = open(path, "rb").read()
                except OSError:
                    raw = b""
                if raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9":
                    seen.add(path)
            time.sleep(0.3)
    assert proc.returncode == 1                                     # 有一条失败
    assert len(seen) >= 3, seen                                     # 执行过程中拿到了不止一帧
    prog = mod.live_progress(str(logf))["progress"]
    assert prog["planned"] == 2 and prog["started"] == 2 and [(d["title"], d["status"]) for d in prog["done"]] == [("TC-001 点按钮", "passed"), ("TC-002 点按钮", "failed")]
    assert (proj / "results" / "results.json").exists()             # 工程自己的报告没有被换掉
    assert mod.newest_frame(str(proj)) == ("", "")                  # 跑完以后帧已经清掉
    # 工程的配置加载不了：退回原样，不让执行失败
    (proj / "playwright.config.ts").write_text("export default (() => { throw new Error('boom') })();\n")
    cmd, notes, frames = mod.playwright_live(pack, ["playwright", "test"], {"live_screen": True}, dict(env))
    assert cmd == ["playwright", "test"] and frames is False and "逐条进度没有套上" in notes[0] and not (proj / "zhice.live.config.ts").exists()
