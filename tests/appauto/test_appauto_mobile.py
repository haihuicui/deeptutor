"""移动端执行（2.17）：节点上报设备、按设备分配任务、Maestro 执行器、证据、自检、上传工程。
用的是 tests/appauto/bin 下的假 adb 和假 maestro——命令行形状照真工具做，但不连任何设备。"""
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import httpx
import pytest

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from aa_common import NODE, BIN, REPO, PKG, ALICE, API, BOB, data

ROOT = REPO
GZ = {"Content-Type": "application/gzip"}
PHONE, EMU = "R58M123ABC", "emulator-5554"
TWO = f"{EMU}:device,{PHONE}:device:Xiaomi:2304FPN6DC:14"

FLOW = """appId: com.example.shop
name: {name}
---
- launchApp
- tapOn: "登录"
- inputText: ${{TEST_PASSWORD}}
- assertVisible: "登录成功"
"""


def archive(extra=None):
    files = {
        "mobile/app.json": json.dumps({"appId": "com.example.shop"}),
        "mobile/flows/TC-001-login.yaml": FLOW.format(name="TC-001 正确账号登录"),
        "mobile/flows/TC-002-cart.yaml": FLOW.format(name="加入购物车"),
        "mobile/flows/TC-003-pay.yaml": FLOW.format(name="TC-003 下单支付"),
        "mobile/flows/subflows/login.yaml": "appId: com.example.shop\n---\n- tapOn: 登录\n",
        "mobile/flows/_helper.yaml": "appId: com.example.shop\n---\n- back\n",
        "mobile/flows/config.yaml": "flows:\n  - '*'\n",
        "specs/cases.json": json.dumps({"cases": [{"id": f"TC-00{i}", "title": f"用例{i}"} for i in (1, 2, 3)]}),
        **(extra or {}),
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content in files.items():
            raw = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def node_env(tmp_path, token="", **env):
    return {**os.environ, "PATH": f"{BIN}:{os.environ['PATH']}", "DT_API_URL": API, "DT_NODE_TOKEN": token, "DT_NODE_ONCE": "1",
            "DT_NODE_WORK": str(tmp_path / "work"), "FAKE_MAESTRO_STATE": str(tmp_path), "FAKE_ADB_DEVICES": TWO, **env}


def run_node(token, tmp_path, **env):
    r = subprocess.run([sys.executable, str(NODE)], env=node_env(tmp_path, token, **env), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def doctor(tmp_path, token="", **env):
    r = subprocess.run([sys.executable, str(NODE), "--doctor", "--json"], env=node_env(tmp_path, token, **env), capture_output=True, text=True, timeout=120)
    return r.returncode, json.loads(r.stdout)


def claim(api, token, devices, caps=("mobile",), **kw):
    return data(api.post("/v1/node/claim", headers={"Authorization": f"Bearer {token}"}, json={"capabilities": list(caps), "devices": devices, **kw}))


def dev(serial, state="online", **kw):
    return {"serial": serial, "platform": "android", "state": state, "brand": "Xiaomi", "model": "14", "os_version": "14", "sdk": "34", "screen": "1080x2400", "emulator": serial.startswith("emulator-"), **kw}


@pytest.fixture(scope="module")
def ctx(svc):
    with httpx.Client(base_url=API, timeout=30) as api:
        p = data(api.post("/v1/projects", headers=ALICE, json={"kind": "mobile", "name": "商城 App", "strict": True}))
        assert p["kind"] == "mobile"
        data(api.post(f"/v1/projects/{p['id']}/versions", headers={**ALICE, **GZ}, content=archive()))
        data(api.put("/v1/secrets", headers=ALICE, json={"project_id": p["id"], "name": "TEST_PASSWORD", "value": "S3cret-Pass!"}))
        node = data(api.post("/v1/nodes", headers=ALICE, json={"name": "我的电脑"}))
        yield {"project": p, "token": node["token"], "node": node}
        api.delete(f"/v1/nodes/{node['id']}", headers=ALICE)        # 不给后面的测试留下一个在线的自有节点


def test_node_script_and_native_setup(api, ctx):
    """连手机的电脑不用 Docker：平台给出下载地址、配置文件内容和自检命令。"""
    native = ctx["node"]["native"]
    assert native["download"].endswith("/v1/node/script") and f"DT_NODE_TOKEN={ctx['token']}" in native["env_file"] and "--doctor" in native["doctor"] and "DT_NODE_CAPS=mobile" in native["env_file"]
    r = api.get("/v1/node/script")          # 不需要登录：文件里没有任何密钥
    assert r.status_code == 200 and "def maestro_run" in r.text and r.text == NODE.read_text(encoding="utf-8")
    assert ctx["token"] not in r.text


def test_run_on_device(api, ctx, tmp_path):
    pid = ctx["project"]["id"]
    # 节点第一次轮询就把设备报上来了（还没有任务）
    assert claim(api, ctx["token"], [dev(EMU), dev(PHONE), dev("OLD1", "unauthorized", brand="", model="")])["run"] is None
    devs = {d["serial"]: d for d in data(api.get("/v1/devices", headers=ALICE))}
    assert set(devs) == {EMU, PHONE, "OLD1"} and devs[PHONE]["state"] == "online" and devs["OLD1"]["state"] == "unauthorized" and devs[EMU]["emulator"] and devs[PHONE]["node_name"] == "我的电脑"
    assert data(api.get("/v1/devices", headers=BOB)) == []                          # 别的空间看不到
    assert api.put(f"/v1/devices/{devs[PHONE]['id']}", headers=BOB, json={"name": "x"}).status_code == 404
    named = data(api.put(f"/v1/devices/{devs[PHONE]['id']}", headers=ALICE, json={"name": "测试机 小米 14"}))
    assert named["label"] == "测试机 小米 14"

    # 计划指定设备；非移动端工程不能指定
    web = data(api.post("/v1/projects", headers=ALICE, json={"base_url": "https://m.example.com/", "name": "Web 工程"}))
    assert api.post(f"/v1/projects/{web['id']}/plans", headers=ALICE, json={"name": "x", "device_id": devs[PHONE]["id"]}).status_code == 400
    assert api.post(f"/v1/projects/{pid}/plans", headers=ALICE, json={"name": "x", "device_id": "nope"}).status_code == 400
    plan = data(api.post(f"/v1/projects/{pid}/plans", headers=ALICE, json={"name": "真机回归", "device_id": devs[PHONE]["id"]}))
    assert plan["device_id"] == devs[PHONE]["id"]
    run = data(api.post(f"/v1/plans/{plan['id']}/run", headers=ALICE))
    assert run["kind"] == "mobile" and run["device_id"] == devs[PHONE]["id"] and run["device"] == {}

    # 指定的手机不在线时，这个节点领不到（哪怕模拟器空着）；别的空间的节点、没有移动能力的节点也领不到
    assert claim(api, ctx["token"], [dev(EMU)])["run"] is None
    assert claim(api, ctx["token"], [dev(EMU), dev(PHONE, "unauthorized")])["run"] is None
    other = data(api.post("/v1/nodes", headers=BOB, json={"name": "别人的电脑"}))
    assert claim(api, other["token"], [dev(PHONE)])["run"] is None
    data(api.delete(f"/v1/nodes/{other['id']}", headers=BOB))
    assert data(api.get("/v1/devices", headers=BOB)) == []                          # 节点删了，它的设备记录跟着没了
    assert claim(api, ctx["token"], [dev(EMU), dev(PHONE)], caps=("web-ui",))["run"] is None

    out = run_node(ctx["token"], tmp_path, FAKE_MAESTRO_FAIL="TC-002", FAKE_MAESTRO_FLAKY="TC-003", FAKE_MAESTRO_LOG=str(tmp_path / "maestro.log"))
    assert "已交回结果：failed" in out, out
    r = data(api.get(f"/v1/exec/runs/{run['id']}", headers=ALICE))
    assert r["status"] == "failed" and r["tool"] == {"name": "maestro", "version": "2.4.0"} and r["node_name"] == "我的电脑"
    assert r["device"]["serial"] == PHONE and r["device"]["name"] == "测试机 小米 14" and r["device"]["emulator"] is False
    assert {k: r["totals"][k] for k in ("total", "passed", "failed", "flaky")} == {"total": 3, "passed": 1, "failed": 1, "flaky": 1}
    by = {x["case_key"]: x for x in r["results"]}
    assert set(by) == {"TC-001", "TC-002", "TC-003"}                                 # 被引用的子流程、_ 开头的、config.yaml 不当用例跑
    assert by["TC-002"]["retries"] == 1 and by["TC-003"]["status"] == "flaky" and by["TC-003"]["retries"] == 1
    # Maestro 是在指定的那台设备上跑的；凭据作为参数传给了脚本，但平台上看不到明文
    calls = [json.loads(x) for x in (tmp_path / "maestro.log").read_text(encoding="utf-8").splitlines()]
    tests = [c for c in calls if "test" in c and "--help" not in c]
    assert tests and all(c[:3] == ["--device", PHONE, "test"] for c in tests) and all("TEST_PASSWORD=S3cret-Pass!" in c for c in tests)
    assert "S3cret-Pass!" not in json.dumps(r, ensure_ascii=False) and "password was ***" in by["TC-002"]["error"]
    assert by["TC-002"]["error_location"] == "flows/TC-002-cart.yaml › tapOnElement 登录"
    # 证据：失败那一步的截图、设备日志、Maestro 输出、界面结构
    ev = by["TC-002"]["evidence"]
    assert ev[0]["kind"] == "screenshot" and {"设备日志 logcat", "Maestro 输出", "界面结构（失败那一步）"} <= {e["name"] for e in ev}
    img = api.get(f"/v1/exec/runs/{run['id']}/evidence/{by['TC-002']['id']}/0", headers=ALICE)
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG") and img.headers["content-type"] == "image/png"
    assert by["TC-001"]["evidence"] == []
    # 每条结果都带着设备、应用版本和逐步记录
    ext = by["TC-002"]["ext"]
    assert ext["device"]["serial"] == PHONE and ext["device"]["brand"] == "Xiaomi" and ext["app"] == {"id": "com.example.shop", "version": "3.2.1"}
    assert [(s["name"], s["detail"], s["ok"]) for s in ext["steps"]] == [("launchApp", "com.example.shop", True), ("tapOnElement", "登录", False)] and ext["steps"][0]["ms"] == 1200
    # 失败生成待确认问题；节点和设备清单是最新的
    assert [f["case_key"] for f in r["findings"]] == ["TC-002"]
    mine = next(n for n in data(api.get("/v1/nodes", headers=ALICE))["items"] if n["name"] == "我的电脑")
    assert "mobile" in mine["capabilities"] and mine["info"]["maestro"] == "2.4.0" and mine["info"]["version"] >= "1.2.0"


def test_one_task_per_device(svc, api, ctx):
    """一台设备同一时间只跑一个任务；没指定设备的任务拿任意一台空闲的。"""
    pid = ctx["project"]["id"]
    devs = {d["serial"]: d for d in data(api.get("/v1/devices", headers=ALICE))}
    a = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={"device_id": devs[PHONE]["id"]}))
    b = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={"device_id": devs[PHONE]["id"]}))
    c = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={}))
    both = [dev(EMU), dev(PHONE)]
    got = claim(api, ctx["token"], both)["run"]
    assert got["id"] == a["id"] and got["device"]["serial"] == PHONE
    listed = {d["serial"]: d for d in data(api.get("/v1/devices", headers=ALICE))}
    assert listed[PHONE]["state"] == "busy" and listed[PHONE]["run"]["id"] == a["id"] and listed[EMU]["state"] == "online"
    assert api.delete(f"/v1/devices/{devs[PHONE]['id']}", headers=ALICE).status_code == 409
    # 同一个令牌的第二个节点进程来领：手机被占着，b 领不到；没指定设备的 c 落到模拟器上
    got2 = claim(api, ctx["token"], both)["run"]
    assert got2["id"] == c["id"] and got2["device"]["serial"] == EMU
    assert claim(api, ctx["token"], both)["run"] is None
    # a 结束后 b 才领得到
    done = {"result": {"schema": "zhice.result/v1", "kind": "mobile", "results": [{"title": "TC-001 x", "status": "passed"}]}, "status": "", "error": ""}
    for rid in (a["id"], c["id"]):
        data(api.post(f"/v1/node/runs/{rid}/complete", headers={"Authorization": f"Bearer {ctx['token']}"}, json=done))
    # 停用的设备不分配任务
    data(api.put(f"/v1/devices/{devs[PHONE]['id']}", headers=ALICE, json={"enabled": False}))
    assert claim(api, ctx["token"], both)["run"] is None
    data(api.put(f"/v1/devices/{devs[PHONE]['id']}", headers=ALICE, json={"enabled": True}))
    got3 = claim(api, ctx["token"], both)["run"]
    assert got3["id"] == b["id"]
    data(api.post(f"/v1/node/runs/{b['id']}/complete", headers={"Authorization": f"Bearer {ctx['token']}"}, json=done))
    # 设备被移除后，指定它的计划退回「任意空闲设备」
    plan = data(api.post(f"/v1/projects/{pid}/plans", headers=ALICE, json={"name": "模拟器回归", "device_id": devs[EMU]["id"]}))
    claim(api, ctx["token"], [dev(PHONE)], busy=True)                    # 模拟器关了
    gone = {d["serial"]: d for d in data(api.get("/v1/devices", headers=ALICE))}[EMU]
    assert gone["state"] == "offline"
    data(api.delete(f"/v1/devices/{devs[EMU]['id']}", headers=ALICE))
    assert next(p for p in data(api.get("/v1/plans", headers=ALICE, params={"project_id": pid})) if p["id"] == plan["id"])["device_id"] == ""


def test_old_maestro_and_setup_errors(api, ctx, tmp_path):
    """老版本 Maestro 不认 --test-output-dir：不传它，照样拿到截图。没法执行时把原因直接显示出来。"""
    pid = ctx["project"]["id"]
    run = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={"selector": {"files": ["flows/TC-002-cart.yaml"]}}))
    out = run_node(ctx["token"], tmp_path, FAKE_MAESTRO_OLD="1", FAKE_MAESTRO_FAIL="TC-002", DT_MAESTRO_RETRY="0", FAKE_ADB_DEVICES=f"{PHONE}:device:HUAWEI:Mate60:12")
    assert "已交回结果：failed" in out, out
    r = data(api.get(f"/v1/exec/runs/{run['id']}", headers=ALICE))
    assert r["totals"]["total"] == 1 and r["results"][0]["evidence"][0]["name"].startswith("screenshot-") and r["results"][0]["retries"] == 0
    assert r["device"]["serial"] == PHONE

    # 安装包校验值不对：不执行，原因写在这次执行上
    data(api.post(f"/v1/projects/{pid}/versions", headers={**ALICE, **GZ}, content=archive({"mobile/app.json": json.dumps({"appId": "com.example.shop", "apk": "missing.apk"})})))
    run2 = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={}))
    out = run_node(ctx["token"], tmp_path, FAKE_ADB_DEVICES=f"{PHONE}:device")
    r2 = data(api.get(f"/v1/exec/runs/{run2['id']}", headers=ALICE))
    assert r2["status"] == "error" and "找不到安装包：missing.apk" in r2["error"], (r2["status"], r2["error"], out)


def test_doctor(api, ctx, tmp_path):
    """自检：结论三档，修复清单按依赖顺序。"""
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{EMU}:device")
    by = {c["id"]: c for c in rep["checks"]}
    assert by["platform"]["status"] == "ok" and by["adb"]["status"] == "ok" and by["device"]["status"] == "ok" and by["maestro"]["detail"] == "2.4.0"
    assert by["java"]["detail"] == "Java 17" and code == 0 and rep["verdict"] == "ready" and rep["capabilities"].count("mobile") == 1 and rep["next_steps"] == []
    # Java 太旧（8 的版本号写法是 1.8）：Maestro 起不来
    for old in ("8", "11"):
        code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{EMU}:device", FAKE_JAVA=old)
        assert code == 2 and {c["id"]: c for c in rep["checks"]}["java"]["detail"] == f"当前是 Java {old}"
    # 小米真机：能用，但提醒厂商开关
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{PHONE}:device:Xiaomi:14:14", FAKE_ADB_ASLEEP=PHONE)
    warn = [c for c in rep["checks"] if c["status"] == "warn"]
    assert {c["id"] for c in warn} == {f"brand:{PHONE}", f"screen:{PHONE}"} and rep["verdict"] == "degraded" and code == 1
    assert any("USB 安装" in s["text"] for s in rep["next_steps"])
    # 系统拒绝模拟点击：不可用
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{PHONE}:device:Xiaomi:14:14", FAKE_ADB_INJECT_DENY=PHONE)
    assert code == 2 and rep["verdict"] == "blocked" and any(c["id"] == f"inject:{PHONE}" and c["status"] == "fail" for c in rep["checks"])
    # 手机上还没点允许 / 没有设备 / 令牌不对
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{PHONE}:unauthorized")
    assert code == 2 and "允许 USB 调试" in json.dumps(rep["next_steps"], ensure_ascii=False) and "mobile" not in rep["capabilities"]
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES="")
    assert code == 2 and any(s["for"] == "device" for s in rep["next_steps"])
    # 只接移动端任务：其它能力不上报
    code, rep = doctor(tmp_path, ctx["token"], FAKE_ADB_DEVICES=f"{EMU}:device", DT_NODE_CAPS="mobile")
    assert rep["capabilities"] == ["mobile"]
    code, rep = doctor(tmp_path, "zn_wrong", FAKE_ADB_DEVICES=f"{EMU}:device")
    assert code == 2 and rep["checks"][0] == {"id": "platform", "title": "平台连接", "status": "fail", "detail": "平台拒绝了这个节点（HTTP 401）"}
    assert rep["next_steps"][0]["for"] == "platform"       # 排在最前：它不通，后面的都白做
    # 文字版能直接读
    r = subprocess.run([sys.executable, str(NODE), "--doctor"], env=node_env(tmp_path, ctx["token"], FAKE_ADB_DEVICES=""), capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "现在还不能执行移动端用例" in r.stdout and "需要你：" in r.stdout


def test_push_project(api, ctx, tmp_path):
    """在自己电脑上写好的流程，一条命令传上来成为移动端工程的一个版本。"""
    tok = data(api.post("/v1/tokens", headers=ALICE, json={"name": "上传用"}))["token"]
    src = tmp_path / "myapp"
    (src / "flows").mkdir(parents=True)
    (src / "flows" / "TC-101-home.yaml").write_text(FLOW.format(name="TC-101 首页"), encoding="utf-8")
    (src / "app.json").write_text('{"appId": "com.example.shop"}', encoding="utf-8")
    (src / "app-release.apk").write_bytes(b"PK" + b"0" * 1000)
    (src / "results").mkdir()
    (src / "results" / "old.txt").write_text("x")
    env = {**os.environ, "DT_API_URL": API, "DT_TOKEN": tok}
    cmd = [sys.executable, str(NODE), "push", str(src), "--name", "上传的 App", "--message", "首版"]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "已保存第 1 版，2 个文件" in r.stdout, r.stdout + r.stderr
    p = next(x for x in data(api.get("/v1/projects", headers=ALICE, params={"kind": "mobile"}))["items"] if x["name"] == "上传的 App")
    files = data(api.get(f"/v1/projects/{p['id']}/versions/1", headers=ALICE))
    assert "mobile/flows/TC-101-home.yaml" in json.dumps(files) and "apk" not in json.dumps(files) and "old.txt" not in json.dumps(files)
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "没有产生新版本" in r.stdout
    r = subprocess.run(cmd, env={**env, "DT_TOKEN": "zc_wrong"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "401" in r.stderr
    # 示例工程：写出来就能被执行器认出 3 条流程
    r = subprocess.run([sys.executable, str(NODE), "sample", str(tmp_path / "demo")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and (tmp_path / "demo" / "flows" / "TC-002-expected-failure.yaml").exists()
    r = subprocess.run([sys.executable, str(NODE), "maestro-run"], cwd=tmp_path / "demo", env=node_env(tmp_path, FAKE_ADB_DEVICES=f"{EMU}:device", FAKE_ADB_APP="com.android.settings"),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "共 3 条，失败 0 条" in r.stdout and "被测应用：com.android.settings 3.2.1" in r.stdout, r.stdout + r.stderr
