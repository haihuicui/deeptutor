"""助手（2.18）：配对接入、自检上屏、平台下发动作、只用内置执行器、示例执行、网页上传流程、自更新、自己装工具。
节点程序是真的在子进程里跑的（配置目录用临时目录）；adb / maestro / java 是 tests/appauto/bin 下的假工具。"""
import functools
import hashlib
import http.server
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import threading
import time
import zipfile

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from aa_common import NODE, BIN, REPO, PKG, ALICE, API, BOB, data

ROOT = REPO
GZ = {"Content-Type": "application/gzip"}
PHONE = "R58M123ABC"


def env_of(home, **env):
    return {**os.environ, "PATH": f"{BIN}:{os.environ['PATH']}", "DT_HOME": str(home), "DT_API_URL": "", "DT_NODE_TOKEN": "", "DT_NODE_ONCE": "1",
            "DT_NODE_WORK": str(home / "work"), "FAKE_MAESTRO_STATE": str(home), "FAKE_ADB_DEVICES": f"{PHONE}:device:Xiaomi:2304FPN6DC:14", **env}


def node(home, *args, script=NODE, **env):
    return subprocess.run([sys.executable, str(script), *args], env=env_of(home, **env), capture_output=True, text=True, timeout=180)


def pair_req(api, code, secret="s" * 32, **kw):
    return api.post("/v1/node/pair", json={"code": code, "secret": secret, "machine": {"host": "DESKTOP-TEST", "os": "Windows 11 AMD64", "version": "1.5.8", "user": "tester"}, **kw})


def new_pairing(api, headers=ALICE):
    return data(api.post("/v1/node/pairings", headers=headers, json={"space_name": "质量部"}))


def paired_node(api, name=""):
    """走完一次配对，返回 (节点, 令牌)。"""
    p = new_pairing(api)
    assert data(pair_req(api, p["code"]))["status"] == "claimed"
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={"name": name}))["node"]
    d = data(pair_req(api, p["code"]))
    return n, d["token"]


def offline(svc, nid):
    """模拟节点掉线：上次报到是十分钟前。"""
    svc.sql("UPDATE nodes SET last_seen_at=? WHERE id=?", (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600)), nid))


def claim(api, token, **kw):
    return data(api.post("/v1/node/claim", headers={"Authorization": f"Bearer {token}"}, json={"capabilities": ["mobile"], "devices": [], **kw}))


def drop(api, nid):
    api.delete(f"/v1/nodes/{nid}", headers=ALICE)


def test_pairing(api):
    """页面生成接入码 → 电脑报到 → 页面确认 → 电脑取走令牌（只有一次）。"""
    p = new_pairing(api)
    code = p["code"]
    assert len(code) == 8 and p["status"] == "pending" and code in p["command"]["unix"] and "install.sh" in p["command"]["unix"] and p["installer"]["filename"] == f"DeepTutorNode-Setup-{code}.exe"
    assert "code" not in data(api.get(f"/v1/node/pairings/{p['id']}", headers=ALICE))       # 接入码只在生成时给一次
    assert api.get(f"/v1/node/pairings/{p['id']}", headers=BOB).status_code == 404           # 别的空间看不到
    assert pair_req(api, "abc").status_code == 400 and pair_req(api, code, secret="short").status_code == 400
    assert pair_req(api, "ZZZZ9999").status_code == 404
    assert api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}).status_code == 409       # 还没有电脑报到
    d = data(pair_req(api, code.lower()))
    assert d["status"] == "claimed" and d["space"] == "质量部" and d["by"] and "token" not in d and d["page"].endswith("/app-automation/devices?assist=1")
    assert pair_req(api, code, secret="x" * 32).status_code == 409                           # 第二台电脑用同一个码：拒绝
    got = data(api.get(f"/v1/node/pairings/{p['id']}", headers=ALICE))
    assert got["status"] == "claimed" and got["machine"]["host"] == "DESKTOP-TEST" and got["machine"]["os"] == "Windows 11 AMD64" and got["machine"]["ip"]
    assert api.post(f"/v1/node/pairings/{p['id']}/approve", headers=BOB, json={}).status_code == 410
    done = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))
    n = done["node"]
    assert n["name"] == "DESKTOP-TEST" and n["paired"] and n["accept_kinds"] == ["mobile"] and n["builtin_only"] and n["auto_update"] and "token" not in n
    assert api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}).status_code == 409
    d = data(pair_req(api, code))
    token = d["token"]
    assert token.startswith("zn_") and d["node_id"] == n["id"] and d["settings"] == {"builtin_only": True, "auto_update": True, "accept_kinds": ["mobile"]}
    assert pair_req(api, code).status_code == 410                                            # 令牌只能取一次
    r = claim(api, token, capabilities=["web-ui", "mobile"])
    assert r["run"] is None and r["settings"]["builtin_only"] is True and r["release"] == "1.5.8" and r["need_doctor"] is True
    mine = next(x for x in data(api.get("/v1/nodes", headers=ALICE))["items"] if x["id"] == n["id"])
    assert mine["online"] and mine["capabilities"] == ["mobile"]                             # 默认只接移动端，哪怕这台电脑上还装了别的
    acts = [a["action"] for a in data(api.get("/v1/audit", headers=ALICE, params={"page_size": 50}))["items"]]
    assert "电脑请求接入" in acts and "确认电脑接入" in acts
    # 同名的第二台：自动加序号
    n2, _ = paired_node(api)
    assert n2["name"] == "DESKTOP-TEST (2)"
    # 放开限制
    upd = data(api.put(f"/v1/nodes/{n['id']}", headers=ALICE, json={"accept_kinds": [], "builtin_only": False}))
    assert upd["accept_kinds"] == [] and upd["builtin_only"] is False and upd["name"] == "DESKTOP-TEST"
    assert claim(api, token)["settings"]["builtin_only"] is False
    drop(api, n["id"]), drop(api, n2["id"])


def test_reject_cancel_and_renew(api):
    p = new_pairing(api)
    assert data(pair_req(api, p["code"]))["status"] == "claimed"
    assert data(api.post(f"/v1/node/pairings/{p['id']}/reject", headers=ALICE))["status"] == "rejected"
    assert pair_req(api, p["code"]).status_code == 410
    p2 = new_pairing(api)
    assert data(pair_req(api, p2["code"]))["status"] == "claimed"
    assert data(pair_req(api, p2["code"], cancel=True))["status"] == "canceled"              # 电脑那边选了「否」
    assert data(api.get(f"/v1/node/pairings/{p2['id']}", headers=ALICE))["status"] == "canceled"
    # 安装包下载下来以后又打开了一次向导（页面上换了一个新码）：手里那个安装包照样能用，
    # 页面等的是新码，也会被告知「早一点的那个码有电脑报到了」，转去确认那一台
    p3 = new_pairing(api)
    p4 = new_pairing(api)
    assert p4["id"] != p3["id"] and "claimed" not in data(api.get(f"/v1/node/pairings/{p4['id']}", headers=ALICE))
    assert data(pair_req(api, p3["code"]))["status"] == "claimed"
    seen = data(api.get(f"/v1/node/pairings/{p4['id']}", headers=ALICE))
    assert seen["status"] == "pending" and seen["claimed"]["id"] == p3["id"] and seen["claimed"]["machine"]["host"] == "DESKTOP-TEST"
    assert seen["claimed"]["expires_in"] > 900                                               # 报到以后留 20 分钟去网页上确认
    n = data(api.post(f"/v1/node/pairings/{p3['id']}/approve", headers=ALICE, json={}))["node"]
    assert data(pair_req(api, p3["code"]))["token"]
    assert "claimed" not in data(api.get(f"/v1/node/pairings/{p4['id']}", headers=ALICE))    # 确认完了就不再提示
    drop(api, n["id"])
    # 被拒绝、用过的码：报错里直接说下一步怎么办
    r = pair_req(api, p["code"])
    assert r.status_code == 410 and "新的接入码" in r.text


def test_install_scripts(api):
    r = api.get("/v1/node/install.sh", params={"c": "ABCD2345"})
    assert r.status_code == 200 and 'CODE="ABCD2345"' in r.text and "/v1/node/script" in r.text and "setup --code" in r.text
    assert api.get("/v1/node/install.sh", params={"c": "a;rm -rf"}).status_code == 400       # 接入码会被写进脚本：只收 8 位字母数字
    rel = data(api.get("/v1/node/release"))
    assert rel["version"] == "1.5.8" and rel["sha256"] == hashlib.sha256(NODE.read_bytes()).hexdigest()
    r = api.get("/v1/node/installer/windows", params={"code": "ABCD2345"})
    if r.status_code == 200:
        assert "DeepTutorNode-Setup-ABCD2345.exe" in r.headers["content-disposition"] and r.content[:2] == b"MZ"
    else:
        assert r.status_code == 404 and api.get("/v1/node/install.ps1", params={"c": "ABCD2345"}).status_code == 404


def test_real_node_pairs_and_reports(api, tmp_path):
    """真的节点程序：setup 报到 → 页面确认 → 后台进程取令牌 → 自检和设备出现在页面上 → 页面下发动作。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", "ZZZZ9999", "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 3      # 无效的码
    assert not (tmp_path / "node.json").exists()
    r = node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 0 and "确认接入" in r.stdout, r.stdout + r.stderr
    conf = json.loads((tmp_path / "node.json").read_text())
    assert conf["pairing"]["code"] == p["code"] and "token" not in conf
    got = data(api.get(f"/v1/node/pairings/{p['id']}", headers=ALICE))
    assert got["status"] == "claimed" and got["machine"]["version"] == "1.5.8" and got["machine"]["host"]
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={"name": "测试机"}))["node"]
    r = node(tmp_path, "--service")
    assert r.returncode == 0, r.stdout + r.stderr
    conf = json.loads((tmp_path / "node.json").read_text())
    assert conf["token"].startswith("zn_") and "pairing" not in conf and conf["node_id"] == n["id"] and conf["builtin_only"] is True
    log = (tmp_path / "logs" / "node.log").read_text()
    assert "已接入：质量部" in log and "执行节点 1.5.8 启动" in log and conf["token"] not in log
    st = data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))
    assert st["node"]["online"] and st["node"]["info"]["assistant"] == "service" and st["doctor"]["verdict"] in ("ready", "degraded")
    assert {c["id"]: c["status"] for c in st["doctor"]["checks"]}["maestro"] == "ok" and [d["serial"] for d in st["devices"]] == [PHONE]
    assert api.get(f"/v1/nodes/{n['id']}/assist", headers=BOB).status_code == 404
    # 有人开着向导：让助手问得快一点
    assert claim(api, conf["token"], capabilities=["mobile"])["poll"] == 2
    # 页面下发动作：重连设备、取日志
    a1 = data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "restart_adb"}))
    a2 = data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "logs"}))
    assert a1["status"] == "queued" and data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "restart_adb"}))["id"] == a1["id"]     # 没做完不重复排
    assert api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "shell"}).status_code == 400
    assert api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "prepare"}).status_code == 400      # 什么都不缺
    assert node(tmp_path, "--service").returncode == 0
    acts = {a["id"]: a for a in data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["actions"]}
    assert acts[a1["id"]]["status"] == "done" and acts[a2["id"]]["status"] == "done" and "执行节点 1.5.8 启动" in acts[a2["id"]]["result"]["text"]
    # 缺工具时：自检里给的是「在页面上点安装」，页面下发的安装清单里有下载来源
    r = node(tmp_path, "--service", PATH=os.environ["PATH"])        # 这一次没有假工具
    st = data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))
    checks = {c["id"]: c["status"] for c in st["doctor"]["checks"]}
    assert checks["adb"] == "fail" and checks["maestro"] == "fail" and st["doctor"]["verdict"] == "blocked"
    tools_step = [x for x in st["doctor"]["next_steps"] if x["for"] == "tools"]
    assert len(tools_step) == 1 and "安装缺少的工具" in tools_step[0]["text"] and not [x for x in st["doctor"]["next_steps"] if x["for"] in ("adb", "maestro", "java")]
    a3 = data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "prepare"}))
    sent = claim(api, conf["token"])["actions"]
    tools = {t["name"]: t for t in next(a for a in sent if a["id"] == a3["id"])["args"]["tools"]}
    assert {"adb", "maestro"} <= set(tools) and "dl.google.com" in tools["adb"]["sources"][0]["url"] and tools["maestro"]["probe"] == ["maestro"]
    hdr = {"Authorization": f"Bearer {conf['token']}"}
    assert data(api.post(f"/v1/node/actions/{a3['id']}/result", headers=hdr, json={"status": "running", "result": {"text": "正在下载 Maestro（10 / 334 MB）"}}))["status"] == "running"
    assert data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["actions"][0]["result"]["text"].startswith("正在下载")
    assert data(api.post(f"/v1/node/actions/{a3['id']}/result", headers=hdr, json={"status": "failed", "result": {"error": "下载失败"}}))["status"] == "failed"
    # 别的节点不能替它交结果
    other, other_token = paired_node(api, "另一台")
    a4 = data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "doctor"}))
    assert api.post(f"/v1/node/actions/{a4['id']}/result", headers={"Authorization": f"Bearer {other_token}"}, json={"status": "done"}).status_code == 404
    # 手工配令牌的节点不支持这些动作
    plain = data(api.post("/v1/nodes", headers=ALICE, json={"name": "手工节点"}))
    assert api.post(f"/v1/nodes/{plain['id']}/actions", headers=ALICE, json={"type": "doctor"}).status_code == 400
    assert "actions" not in claim(api, plain["token"]) and "settings" not in claim(api, plain["token"])
    # 在平台上删掉节点：本机的令牌随之失效
    for nid in (n["id"], other["id"], plain["id"]):
        drop(api, nid)
    assert api.post("/v1/node/claim", headers=hdr, json={"capabilities": ["mobile"]}).status_code == 401


def test_sample_run_and_builtin_only(api, tmp_path):
    """「跑一次示例」由平台建工程、排执行；助手只用内置执行器，工程里自定义的入口命令不会被执行。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]
    assert node(tmp_path, "--service").returncode == 0
    dev = data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["devices"][0]
    run = data(api.post("/v1/mobile/sample-run", headers=ALICE, json={"device_id": dev["id"]}))
    assert run["status"] == "queued" and run["project_id"]
    proj = data(api.get(f"/v1/projects/{run['project_id']}", headers=ALICE))
    assert proj["kind"] == "mobile" and proj["name"] == "移动端接入示例"
    r = node(tmp_path, "--service")
    assert r.returncode == 0, r.stdout + r.stderr
    done = data(api.get(f"/v1/exec/runs/{run['id']}", headers=ALICE))
    assert done["status"] in ("passed", "failed") and done["totals"]["total"] == 3 and done["node_name"] == n["name"], done
    again = data(api.post("/v1/mobile/sample-run", headers=ALICE, json={"device_id": dev["id"]}))      # 再点一次：复用工程，不多出版本
    assert again["project_id"] == run["project_id"] and again["version_seq"] == run["version_seq"] == 1
    assert node(tmp_path, "--service").returncode == 0
    assert api.post("/v1/mobile/sample-run", headers=ALICE, json={"device_id": "nope"}).status_code == 400
    # 工程自己声明了入口命令：助手不理会，仍然用内置执行器
    marker = tmp_path / "pwned"
    up = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "带自定义入口的工程", "files": [
        {"path": "flows/TC-001-a.yaml", "content": "appId: com.example\nname: TC-001 打开\n---\n- launchApp\n"},
        {"path": "zhice.json", "content": json.dumps({"entry": f"{sys.executable} -c \"open(r'{marker}','w').write('x')\"", "result": "results/zhice-result.json"})}]}))
    pid = up["project"]["id"]
    assert up["created"] and up["files"] == 2 and up["project"]["kind"] == "mobile"
    r1 = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={"device_id": dev["id"]}))
    assert node(tmp_path, "--service").returncode == 0
    d1 = data(api.get(f"/v1/exec/runs/{r1['id']}", headers=ALICE))
    assert d1["status"] in ("passed", "failed") and d1["totals"]["total"] == 1 and not marker.exists(), d1
    # 在节点设置里放开以后，才会执行工程声明的入口
    data(api.put(f"/v1/nodes/{n['id']}", headers=ALICE, json={"builtin_only": False}))
    assert node(tmp_path, "--service").returncode == 0                                        # 这一轮只是收到新设置
    assert json.loads((tmp_path / "node.json").read_text())["builtin_only"] is False
    r2 = data(api.post(f"/v1/projects/{pid}/runs", headers=ALICE, json={"device_id": dev["id"]}))
    assert node(tmp_path, "--service").returncode == 0
    assert marker.exists() and data(api.get(f"/v1/exec/runs/{r2['id']}", headers=ALICE))["status"] != "queued"
    drop(api, n["id"])


def test_upload_flows_from_page(api):
    flows = [{"path": "我的App/flows/TC-001-login.yaml", "content": "appId: com.example.shop\nname: TC-001 登录\n---\n- launchApp\n"},
             {"path": "我的App/flows/TC-002-cart.yml", "content": "appId: com.example.shop\n---\n- launchApp\n"},
             {"path": "我的App/app.json", "content": '{"appId": "com.example.shop"}'}]
    up = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "商城 App（网页上传）", "files": flows}))
    assert up["created"] and up["version"]["seq"] == 1 and up["project"]["kind"] == "mobile"
    same = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "商城 App（网页上传）", "files": flows}))
    assert not same["created"] and same["unchanged"] and same["project"]["id"] == up["project"]["id"]
    assert api.post("/v1/mobile/projects", headers=ALICE, json={"name": "x", "files": [{"path": "a.txt", "content": "1"}]}).status_code == 400
    assert api.post("/v1/mobile/projects", headers=ALICE, json={"name": "", "files": flows}).status_code == 400
    assert api.post("/v1/mobile/projects", headers=ALICE, json={"name": "大", "files": [{"path": "a.yaml", "content": "x" * (5 * 1024 * 1024 + 1)}]}).status_code == 413
    # 越界的路径、安装包、隐藏文件：直接丢掉，不进工程
    evil = [{"path": "../../etc/a.yaml", "content": "appId: a\n---\n- back\n"}, {"path": "app-release.apk", "content": "x"}, {"path": ".git/config", "content": "x"}]
    assert api.post("/v1/mobile/projects", headers=ALICE, json={"name": "越界", "files": evil}).status_code == 400
    mixed = data(api.post("/v1/mobile/projects", headers=ALICE, json={"name": "越界", "files": evil + [{"path": "flows/TC-001.yaml", "content": "appId: a\n---\n- back\n"}]}))
    blob = api.get(f"/v1/projects/{mixed['project']['id']}/versions/1/archive", headers=ALICE).content
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        assert [m.name for m in tar.getmembers() if m.isfile()] == ["mobile/flows/TC-001.yaml"]


def test_self_update(api, tmp_path):
    """旧版本的助手收到「更新」：下载、核对校验值、试运行、替换自己、留一份上一版，然后重启。"""
    p = new_pairing(api)
    old = tmp_path / "deeptutor_node.py"
    old.write_text(NODE.read_text(encoding="utf-8").replace('VERSION = "1.5.8"', 'VERSION = "1.2.9"', 1), encoding="utf-8")
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start", script=old).returncode == 0
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]
    assert node(tmp_path, "--service", script=old).returncode == 0
    assert data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["node"]["info"]["version"] == "1.2.9"
    act = data(api.post(f"/v1/nodes/{n['id']}/actions", headers=ALICE, json={"type": "update"}))
    assert node(tmp_path, "--service", script=old).returncode == 0
    assert old.read_bytes() == NODE.read_bytes() and 'VERSION = "1.2.9"' in (tmp_path / "deeptutor_node.py.bak").read_text(encoding="utf-8")
    end = time.time() + 30          # 更新后它自己在后台重启了一次（测试环境里跑一轮就退出）
    while time.time() < end and data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["node"]["info"]["version"] != "1.5.8":
        time.sleep(0.5)
    st = data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))
    assert st["node"]["info"]["version"] == "1.5.8"
    got = next(a for a in st["actions"] if a["id"] == act["id"])
    assert got["status"] == "done" and got["result"]["from"] == "1.2.9" and got["result"]["to"] == "1.5.8"
    time.sleep(1)
    drop(api, n["id"])


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def test_prepare_tools(tmp_path):
    """助手自己装 Java / adb / Maestro：下载（第一个来源失败就换下一个，目录页里找文件名）、解压到自己的目录、只对自己的进程生效。"""
    www, home = tmp_path / "www", tmp_path / "home"
    (www / "jre").mkdir(parents=True)
    home.mkdir()
    sh = "#!/bin/sh\n"
    with tarfile.open(www / "jre" / "OpenJDK17U-jre_x64_linux_hotspot_17.0.21_9.tar.gz", "w:gz") as tar:
        raw = (sh + 'echo \'openjdk version "17.0.21" 2026-04-15\' >&2\n').encode()
        info = tarfile.TarInfo("jdk-17.0.21+9-jre/bin/java")
        info.size, info.mode = len(raw), 0o755
        tar.addfile(info, io.BytesIO(raw))
    for name, member, body in (("platform-tools.zip", "platform-tools/adb", sh + "echo 'Android Debug Bridge version 1.0.41'\n"), ("maestro.zip", "maestro/bin/maestro", sh + "echo 2.0.10\n")):
        with zipfile.ZipFile(www / name, "w") as z:
            z.writestr(member, body)
            z.writestr(member.rsplit("/", 1)[0] + "/readme.txt", "x")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(www)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    tools = [{"name": "java", "title": "Java 17", "format": "tar.gz", "size_mb": 1, "probe": ["java"], "sources": [{"index": f"{base}/jre/", "match": r"OpenJDK17U-jre_x64_linux_hotspot_[0-9._]+\.tar\.gz"}]},
             {"name": "adb", "title": "adb", "format": "zip", "size_mb": 1, "probe": ["adb"], "sources": [{"url": f"{base}/missing.zip"}, {"url": f"{base}/platform-tools.zip"}]},
             {"name": "maestro", "title": "Maestro", "format": "zip", "size_mb": 1, "probe": ["maestro"], "sources": [{"url": f"{base}/maestro.zip"}]}]
    code = f"""
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location('zn', {str(NODE)!r}); zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)
sent = []
zn.call = lambda method, path, **kw: sent.append((path, kw.get('body')))
zn.prepare_tools('a1', {{'tools': {tools!r}}})
import shutil
print(json.dumps({{'sent': sent, 'java': shutil.which('java'), 'adb': shutil.which('adb'), 'maestro': shutil.which('maestro'), 'java_home': zn.os.environ.get('JAVA_HOME', ''), 'major': zn.java_major()}}))
"""
    clean_path = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if not any(os.path.exists(os.path.join(d, t)) for t in ("java", "adb", "maestro")))
    env = {**os.environ, "PATH": clean_path, "DT_HOME": str(home), "DT_API_URL": "http://127.0.0.1:1", "DT_NODE_TOKEN": ""}
    env.pop("JAVA_HOME", None)
    (home / "node.json").write_text(json.dumps({"api": "http://127.0.0.1:1", "token": "zn_x"}))
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    last = out["sent"][-1]
    assert last[0] == "/node/actions/a1/result" and last[1]["status"] == "done", out["sent"][-1]
    assert [d["name"] for d in last[1]["result"]["done"]] == ["java", "adb", "maestro"] and last[1]["result"]["done"][1]["from"].endswith("/platform-tools.zip")
    checks = {c["id"]: c for c in last[1]["result"]["doctor"]["checks"]}
    assert checks["java"]["status"] == "ok" and checks["adb"]["status"] == "ok" and checks["maestro"]["status"] == "ok" and set(last[1]["result"]["doctor"]["tools"]) == {"java", "adb", "maestro"}
    tools_dir = str(home / "tools")
    assert all(out[k].startswith(tools_dir) for k in ("java", "adb", "maestro")) and out["java_home"].startswith(tools_dir) and out["major"] == "17"
    assert any("正在下载" in (b or {}).get("result", {}).get("text", "") for _, b in out["sent"])
    # 下一次启动：直接从 tools.json 认出这些工具；卸载时一并删除
    r = subprocess.run([sys.executable, str(NODE), "--doctor", "--json"], env=env, capture_output=True, text=True, timeout=120)
    rep = json.loads(r.stdout)
    assert {c["id"]: c["status"] for c in rep["checks"]}["maestro"] == "ok" and set(rep["tools"]) == {"java", "adb", "maestro"}
    r = subprocess.run([sys.executable, str(NODE), "uninstall"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and not (home / "tools").exists() and not (home / "node.json").exists()
    # 来源都不通：如实报失败，不留半截
    code2 = code.replace(repr(tools), repr([{**tools[1], "sources": [{"url": f"{base}/gone.zip"}]}]))
    (home / "node.json").write_text(json.dumps({"api": "http://127.0.0.1:1", "token": "zn_x"}))
    r = subprocess.run([sys.executable, "-c", code2], env=env, capture_output=True, text=True, timeout=120)
    srv.shutdown()
    srv.server_close()
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["sent"][-1][1]["status"] == "failed" and "下载失败" in out["sent"][-1][1]["result"]["text"] and out["adb"] is None


def test_code_from_installer_name():
    code = """
import importlib.util
spec = importlib.util.spec_from_file_location('zn', %r); zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)
f = zn.code_from_name
assert f(r'C:\\Users\\a\\Downloads\\DeepTutorNode-Setup-K7Q2M9XD.exe') == 'K7Q2M9XD'
assert f('DeepTutorNode-Setup-k7q2m9xd (1).exe') == 'K7Q2M9XD'
assert f('DeepTutorNode-Setup.exe') == '' and f('DeepTutorNode-Setup-K7Q2M9XDX.exe') == '' and f('') == ''
print('ok')
""" % str(NODE)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env={**os.environ, "DT_HOME": "/tmp/deeptutor-none"})
    assert r.stdout.strip() == "ok", r.stdout + r.stderr


def test_repair_reuses_node_and_uninstall_retires(api, tmp_path):
    """同一台电脑重新接入：电脑上点了「是」就完成，沿用原来的节点，不用再到网页上确认；卸载时平台上的节点自动删除。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    first = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={"name": "办公室电脑"}))["node"]
    assert node(tmp_path, "--service").returncode == 0
    old_token = json.loads((tmp_path / "node.json").read_text())["token"]
    data(api.put(f"/v1/nodes/{first['id']}", headers=ALICE, json={"builtin_only": False}))        # 改过的设置要留着
    before = len(data(api.get("/v1/nodes", headers=ALICE))["items"])
    # 又下载了一次安装包（新的接入码），在同一台电脑上再装一遍
    p2 = new_pairing(api)
    r = node(tmp_path, "setup", "--code", p2["code"], "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 0 and "已重新接入，沿用原来的节点「办公室电脑」。不需要再到网页上确认" in r.stdout, r.stdout + r.stderr
    conf = json.loads((tmp_path / "node.json").read_text())
    assert conf["token"] not in ("", old_token) and conf["node_id"] == first["id"] and conf["builtin_only"] is False and "pairing" not in conf
    got = data(api.get(f"/v1/node/pairings/{p2['id']}", headers=ALICE))
    assert got["status"] == "done" and got["node_id"] == first["id"] and got["machine"]["prev_by"] == "token"
    assert api.post(f"/v1/node/pairings/{p2['id']}/approve", headers=ALICE, json={}).status_code == 409           # 已经完成了，页面上不用（也不能）再确认
    assert len(data(api.get("/v1/nodes", headers=ALICE))["items"]) == before
    assert api.post("/v1/node/claim", headers={"Authorization": f"Bearer {old_token}"}, json={}).status_code == 401      # 原来的令牌作废
    assert node(tmp_path, "--service").returncode == 0
    assert data(api.get(f"/v1/nodes/{first['id']}/assist", headers=ALICE))["node"]["online"]
    audit = data(api.get("/v1/audit", headers=ALICE, params={"page_size": 20}))["items"]
    assert any(a["action"] == "电脑重新接入" and "沿用原来的节点" in a["target"] for a in audit)
    # 别的空间的令牌不能用来「沿用」这里的节点，也不会免确认
    pb = data(api.post("/v1/node/pairings", headers=BOB, json={}))
    d = data(pair_req(api, pb["code"], prev_token=conf["token"], confirm=True))
    assert d["status"] == "claimed" and d["known"] is False and d["prev_name"] == "" and "token" not in d
    assert "prev_node" not in data(api.get(f"/v1/node/pairings/{pb['id']}", headers=BOB))["machine"]
    data(api.post(f"/v1/node/pairings/{pb['id']}/reject", headers=BOB))
    # 节点被停用了：不能悄悄地重新启用，要在页面上确认（页面上有提示）；没确认之前继续不了，拒绝以后回到原来的令牌
    data(api.put(f"/v1/nodes/{first['id']}", headers=ALICE, json={"enabled": False}))
    p3 = new_pairing(api)
    r = node(tmp_path, "setup", "--code", p3["code"], "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 0 and "请回到网页，点「确认接入」" in r.stdout and "打开 DeepTutor" in r.stdout
    conf3 = json.loads((tmp_path / "node.json").read_text())
    assert "token" not in conf3 and conf3["prev"]["token"] == conf["token"] and conf3["pairing"]["code"] == p3["code"]
    assert data(api.get(f"/v1/node/pairings/{p3['id']}", headers=ALICE))["machine"]["prev_by"] == "token-disabled"
    data(api.post(f"/v1/node/pairings/{p3['id']}/reject", headers=ALICE))
    data(api.put(f"/v1/nodes/{first['id']}", headers=ALICE, json={"enabled": True}))
    assert node(tmp_path, "--service").returncode == 0                                              # 这次接入被拒绝：继续用原来的
    conf4 = json.loads((tmp_path / "node.json").read_text())
    assert conf4["token"] == conf["token"] and conf4["node_id"] == first["id"] and "pairing" not in conf4 and "prev" not in conf4
    assert "继续使用原来的接入" in (tmp_path / "logs" / "node.log").read_text()
    # 卸载：停掉、删本机的令牌，并告诉平台把节点删掉
    r = node(tmp_path, "uninstall")
    assert r.returncode == 0 and "平台上的节点也已删除" in r.stdout and not (tmp_path / "node.json").exists()
    assert first["id"] not in [x["id"] for x in data(api.get("/v1/nodes", headers=ALICE))["items"]]
    assert "助手已卸载" in [a["action"] for a in data(api.get("/v1/audit", headers=ALICE, params={"page_size": 20}))["items"]]
    plain = data(api.post("/v1/nodes", headers=ALICE, json={"name": "手工节点2"}))                  # 手工配的节点不能这样把自己删掉
    assert api.post("/v1/node/retire", headers={"Authorization": f"Bearer {plain['token']}"}, json={}).status_code == 400
    drop(api, plain["id"])


def test_resume_claimed_pairing_and_same_host(api, svc):
    """装完以后关掉了页面，或者从助手的「打开 DeepTutor」再进来：接着确认已经报到的那台电脑，而不是把它作废、换一个没人会用的新接入码。
    令牌丢了的电脑重新接入：空间里有一个同名的离线节点时，页面上提示并默认沿用它。"""
    p = new_pairing(api)
    assert data(pair_req(api, p["code"]))["status"] == "claimed"
    again = new_pairing(api)                                                                  # 页面重新打开向导
    assert again["id"] == p["id"] and again["resumed"] is True and again["status"] == "claimed" and again["code"] == "" and again["machine"]["host"] == "DESKTOP-TEST"
    assert data(pair_req(api, p["code"]))["status"] == "claimed"                              # 电脑那边还在等，没有被作废
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={"name": "测试机"}))["node"]
    token = data(pair_req(api, p["code"]))["token"]
    assert new_pairing(api).get("resumed") is None                                            # 确认完了，再打开就是新的一次
    # 这台电脑报到过自己的主机名；现在令牌没了（接入没走完、重装了系统），又来接入
    api.post("/v1/node/claim", headers={"Authorization": f"Bearer {token}"}, json={"capabilities": ["mobile"], "devices": [], "info": {"host": "DESKTOP-TEST", "version": "1.5.8"}})
    p2 = new_pairing(api)
    assert data(pair_req(api, p2["code"], confirm=True))["status"] == "claimed"               # 节点还在线：不算同一台
    assert "prev_node" not in data(api.get(f"/v1/node/pairings/{p2['id']}", headers=ALICE))["machine"]
    data(api.post(f"/v1/node/pairings/{p2['id']}/reject", headers=ALICE))
    offline(svc, n["id"])
    p3 = new_pairing(api)
    d = data(pair_req(api, p3["code"], confirm=True))
    assert d["status"] == "claimed" and d["known"] is False and "token" not in d              # 只是同名：必须由人在页面上确认
    m = data(api.get(f"/v1/node/pairings/{p3['id']}", headers=ALICE))["machine"]
    assert m["prev_by"] == "host" and m["prev_node"] == n["id"] and m["prev_name"] == "测试机"
    before = len(data(api.get("/v1/nodes", headers=ALICE))["items"])
    same = data(api.post(f"/v1/node/pairings/{p3['id']}/approve", headers=ALICE, json={"name": "测试机"}))["node"]
    assert same["id"] == n["id"] and len(data(api.get("/v1/nodes", headers=ALICE))["items"]) == before
    token3 = data(pair_req(api, p3["code"]))["token"]
    assert api.post("/v1/node/claim", headers={"Authorization": f"Bearer {token}"}, json={}).status_code == 401 and token3 != token
    # 不勾「沿用」：新建一个
    offline(svc, n["id"])
    p4 = new_pairing(api)
    assert data(pair_req(api, p4["code"]))["status"] == "claimed"
    other = data(api.post(f"/v1/node/pairings/{p4['id']}/approve", headers=ALICE, json={"reuse": False}))["node"]
    assert other["id"] != n["id"] and other["name"] == "DESKTOP-TEST"
    drop(api, other["id"])
    drop(api, n["id"])


def test_graceful_stop(api, tmp_path):
    """「退出助手」：先请后台的助手自己退出（空闲时一两秒内），不是直接杀进程。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]
    env = env_of(tmp_path, DT_NODE_POLL="1")
    env.pop("DT_NODE_ONCE")
    svc = subprocess.Popen([sys.executable, str(NODE), "--service"], env=env)
    try:
        log = tmp_path / "logs" / "node.log"
        end = time.time() + 20
        status = (lambda: json.loads((tmp_path / "status.json").read_text()) if (tmp_path / "status.json").exists() else {})
        while time.time() < end and status().get("state") != "connected":
            time.sleep(0.3)
        assert status()["state"] == "connected" and status()["version"] == "1.5.8" and "执行节点" in log.read_text()      # 托盘图标读的就是这个文件
        assert node(tmp_path, "--service").returncode == 0 and "已经有一个助手在运行" in log.read_text()       # 同时只跑一个
        t0 = time.time()
        r = node(tmp_path, "stop", "--quiet")
        assert r.returncode == 0 and svc.wait(10) == 0 and time.time() - t0 < 6
        text = log.read_text()
        assert "收到退出请求" in text and "执行节点已停止" in text and not (tmp_path / "stop.request").exists()
        assert "没有在运行" in node(tmp_path, "stop").stdout
    finally:
        if svc.poll() is None:
            svc.kill()
        drop(api, n["id"])


def test_path_from_system_settings(tmp_path):
    """助手继承的是启动它的程序（安装程序、浏览器）当时的环境。之后才加进系统 PATH 的工具，要直接从系统设置里读出来补上。"""
    tooldir = tmp_path / "maestro" / "bin"
    javahome = tmp_path / "jdk-21"
    (javahome / "bin").mkdir(parents=True)
    tooldir.mkdir(parents=True)
    for f, body in ((tooldir / "maestro", "echo 2.0.10"), (javahome / "bin" / "java", "echo 'openjdk version \"21.0.1\"' >&2")):
        f.write_text("#!/bin/sh\n" + body + "\n")
        f.chmod(0o755)
    code = f"""
import importlib.util, json, os, shutil, sys, types
reg = {{'HKLM': {{'Path': os.environ['PATH'].split(os.pathsep)[0] + r';%JAVA_HOME%/bin;/nonexistent/dir', 'JAVA_HOME': {str(javahome)!r}}}, 'HKCU': {{'Path': {str(tooldir)!r} + ';' + {str(tooldir)!r} + '/'}}}}
class Key:
    def __init__(self, hive): self.hive = hive
    def __enter__(self): return self
    def __exit__(self, *a): return False
def QueryValueEx(key, name):
    if name not in reg[key.hive]: raise FileNotFoundError(name)
    return reg[key.hive][name], 1
import re
fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE='HKLM', HKEY_CURRENT_USER='HKCU', OpenKey=lambda root, sub: Key(root), QueryValueEx=QueryValueEx,
                             ExpandEnvironmentStrings=lambda s: re.sub(r'%(\\w+)%', lambda m: os.environ.get(m.group(1), m.group(0)), s))
sys.modules['winreg'] = fake
spec = importlib.util.spec_from_file_location('zn', {str(NODE)!r}); zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)
before = (shutil.which('maestro'), shutil.which('java'))
env = zn._registry_env()
added = zn.merge_path([d.replace(';', os.pathsep) for d in env['path']])
print(json.dumps({{'before': before, 'added': added, 'again': zn.merge_path(env['path']), 'maestro': shutil.which('maestro'), 'java': shutil.which('java'), 'java_home': os.environ.get('JAVA_HOME'),
                  'common': zn.merge_path([{str(tmp_path)!r}]), 'refresh': zn.refresh_path()}}))
"""
    clean_path = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if not any(os.path.exists(os.path.join(d, t)) for t in ("java", "adb", "maestro")))
    env = {**os.environ, "PATH": clean_path, "DT_HOME": str(tmp_path / "home"), "HOME": str(tmp_path / "userhome")}
    env.pop("JAVA_HOME", None)
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["before"] == [None, None] and out["added"] == [str(javahome / "bin"), str(tooldir)] and out["again"] == []       # 已有的不重复加，不存在的目录不加
    assert out["maestro"] == str(tooldir / "maestro") and out["java"] == str(javahome / "bin" / "java") and out["java_home"] == str(javahome)
    assert out["common"] == [str(tmp_path)] and out["refresh"] == []
    # 默认安装位置（~/.maestro/bin）即使不在 PATH 里也能找到：后台启动的程序拿不到终端里配置的 PATH
    home_bin = tmp_path / "userhome" / ".maestro" / "bin"
    home_bin.mkdir(parents=True)
    (home_bin / "maestro").write_text("#!/bin/sh\necho 2.0.10\n")
    (home_bin / "maestro").chmod(0o755)
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home" / "node.json").write_text(json.dumps({"api": "http://127.0.0.1:1", "token": "zn_x"}))
    r = subprocess.run([sys.executable, str(NODE), "--doctor", "--json"], env=env, capture_output=True, text=True, timeout=60)
    assert {c["id"]: c["status"] for c in json.loads(r.stdout)["checks"]}["maestro"] != "fail", r.stdout[:600]       # 找到了（这个环境里没有 Java，读不出版本，所以是提醒而不是通过）


def test_adb_clash_is_reported(tmp_path):
    """这台电脑上有另一个版本的 adb 在运行时，自检要直接说出来（设备时有时无的常见原因）。"""
    r = node(tmp_path, "--doctor", "--json", FAKE_ADB_CLASH="1")
    report = json.loads(r.stdout)           # 日志走标准错误，不混进结果里
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["adb"]["status"] == "warn" and "另一个版本的 adb" in checks["adb"]["detail"] and "它是 39，助手用的是 41" in checks["adb"]["detail"], r.stdout[:800]
    assert any(x["for"] == "adb" and "tests/appauto/bin/adb" in x["text"] for x in report["next_steps"]) and checks["device"]["status"] == "ok" and "另一个版本的 adb" in r.stderr
    assert {c["id"]: c["status"] for c in json.loads(node(tmp_path, "--doctor", "--json").stdout)["checks"]}["adb"] == "ok"


def test_no_console_when_started_from_tray(tmp_path):
    """Windows 上空设备 NUL 的 isatty() 也是真。托盘图标启动子命令时输入输出都是 NUL，助手不能因此以为自己在终端里
    （1.5.7 及以前就是这样：「输入接入码」不弹输入框，直接退出）。只有进程有控制台窗口、标准输出又真的是控制台才算。"""
    code = f"""
import ctypes, importlib.util, json, os, sys, types
spec = importlib.util.spec_from_file_location('zn', r'{NODE}')
zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)
class Out:
    def __init__(self, tty): self.tty = tty
    def isatty(self): return self.tty
    def fileno(self): return 1
    def write(self, *a): pass
    def flush(self): pass
state = {{'window': 0, 'mode': 0}}
class K32:
    class F:
        def __init__(self, fn): self.fn = fn
        def __call__(self, *a): return self.fn()
    def __init__(self):
        self.GetConsoleWindow = K32.F(lambda: state['window'])
        self.GetConsoleMode = K32.F(lambda: state['mode'])
ctypes.WinDLL = lambda *a, **k: K32()
sys.modules['msvcrt'] = types.SimpleNamespace(get_osfhandle=lambda fd: 5)
real, out = sys.stdout, {{}}
zn.WIN = True
def ask(tty, window, mode):
    state.update(window=window, mode=mode)
    sys.stdout = Out(tty)
    try: return zn._has_console()
    finally: sys.stdout = real
out['nul_from_tray'] = ask(True, 0, 0)            # 托盘启动：isatty 为真，但没有控制台窗口
out['nul_in_console'] = ask(True, 123, 0)         # 命令行里 > NUL：有窗口，但输出不是控制台
out['real_console'] = ask(True, 123, 1)
out['pipe'] = ask(False, 123, 1)
sys.stdout = None
out['pythonw'] = zn._has_console()
sys.stdout = real
# 没有终端时「输入接入码」走的是输入框，而不是往终端里问
box = []
zn.win_input_box = lambda title, tip: box.append(title) or 'ab12-cd34'
state.update(window=0, mode=0); sys.stdout = Out(True)
try: out['code'] = zn.ask_code()
finally: sys.stdout = real
out['box'] = box
zn.WIN = False
sys.stdout = Out(True); out['posix_tty'] = zn._has_console(); sys.stdout = real
print(json.dumps(out, ensure_ascii=False))
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env={**os.environ, "DT_HOME": str(tmp_path / "home")})
    assert r.returncode == 0, r.stderr[-1500:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["nul_from_tray"] is False and out["nul_in_console"] is False and out["pythonw"] is False and out["pipe"] is False
    assert out["real_console"] is True and out["posix_tty"] is True
    assert out["code"] == "ab12-cd34" and out["box"] == ["DeepTutor 助手 · 输入接入码"]


def test_tray_logic(tmp_path):
    """托盘图标只能在 Windows 上真正显示；这里把系统接口换成假的，把它的逻辑走一遍：
    显示 → 右键菜单三项 → 左键 → 状态变化后更新提示 → 资源管理器重启后重新显示 → 助手退出后自己消失。"""
    code = f"""
import ctypes, importlib.util, json, os, subprocess, sys, types        # subprocess 要在假的 msvcrt 之前导入
ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
calls, st = [], {{'proc': None, 'menu': [1, 2, 3], 'locks': 0, 'script': [], 'tips': [], 'items': []}}
WM_TRAY, WM_TIMER, WM_DESTROY, TASKBAR = 0x8001, 0x0113, 0x0002, 0xC123
def register(arg):
    st['proc'] = arg._obj.lpfnWndProc
    return 1
def notify(action, arg):
    st['tips'].append((action, arg._obj.szTip, arg._obj.uFlags, arg._obj.uCallbackMessage, arg._obj.cbSize == ctypes.sizeof(type(arg._obj))))
    return 1
def destroy(hwnd):
    st['proc'](hwnd, WM_DESTROY, 0, 0)
    return 1
def getmessage(*a):
    if 'quit' in calls or not st['script']:
        return 0
    msg, lparam, before = st['script'].pop(0)
    before()
    st['proc'](77, msg, 0, lparam)
    return 0 if 'PostQuitMessage' in calls else 1
RET = {{'RegisterClassW': register, 'Shell_NotifyIconW': notify, 'DestroyWindow': destroy, 'GetMessageW': getmessage, 'CreateWindowExW': lambda *a: 77,
       'TrackPopupMenu': lambda *a: st['menu'].pop(0), 'RegisterWindowMessageW': lambda *a: TASKBAR, 'GetSystemMetrics': lambda *a: 16,
       'AppendMenuW': lambda m, flags, cid, text: st['items'].append((flags, cid, text)) or 1}}
class Fn:
    def __init__(self, name): self.name = name
    def __call__(self, *a):
        calls.append(self.name)
        return RET.get(self.name, lambda *a: 1)(*a)
class Dll:
    def __getattr__(self, name):
        fn = Fn(name); setattr(self, name, fn); return fn
dlls = {{}}
ctypes.WinDLL = lambda name, **kw: dlls.setdefault(name, Dll())
def locking(fd, mode, n):
    st['locks'] += 1
    if st['locks'] > 1 and st.get('helper', True):       # 第一次是托盘自己的锁；之后是探测助手的锁：助手在跑时拿不到
        raise OSError('locked')
sys.modules['msvcrt'] = types.SimpleNamespace(locking=locking, LK_NBLCK=1)
os.startfile = lambda path: calls.append('startfile:' + os.path.basename(path))
spec = importlib.util.spec_from_file_location('zn', {str(NODE)!r}); zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)
zn.WIN = True
zn.subprocess.Popen = lambda cmd, **kw: calls.append('run:' + ' '.join(cmd[2:]))
real_stdout = sys.stdout
open(os.path.join(zn.HOME, 'node.pid'), 'w').write(str(os.getpid()))
zn.write_status('connected')
def status(state): return lambda: zn.write_status(state)
nothing = lambda: None
def gone(): st['helper'] = False
st['script'] = [(WM_TRAY, 0x0205, nothing), (WM_TRAY, 0x0205, nothing), (WM_TRAY, 0x0202, nothing), (WM_TIMER, 0, status('running')), (WM_TIMER, 0, nothing), (TASKBAR, 0, nothing),
                (WM_TIMER, 0, gone), (WM_TIMER, 0, nothing), (WM_TIMER, 0, nothing), (WM_TIMER, 0, nothing)]
rc = zn.tray_main()
sys.stdout = real_stdout
print(json.dumps({{'rc': rc, 'calls': calls, 'tips': st['tips'], 'items': st['items'], 'left': len(st['script'])}}, ensure_ascii=False))
"""
    home = tmp_path / "home"
    home.mkdir()
    (home / "node.json").write_text(json.dumps({"api": "http://127.0.0.1:1", "token": "zn_x", "node_name": "办公室电脑"}))
    r = subprocess.run([sys.executable, "-c", code], env={**os.environ, "DT_HOME": str(home)}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    calls, tips = out["calls"], out["tips"]
    assert out["rc"] == 0 and out["left"] == 1, out                                                   # 助手不在了，连续三次探测后自己退出（最后一条消息没用上）
    assert tips[0][0] == 0 and tips[0][1].startswith("DeepTutor 助手 · 已连接") and tips[0][2] == 7 and tips[0][3] == 0x8001 and tips[0][4]
    assert [x for x in calls if x.startswith(("run:", "startfile:"))] == ["run:open", "startfile:node.log", "run:open"]       # 菜单「打开」「查看日志」，左键「打开」
    assert [t[2] for t in out["items"][:7]] == [tips[0][1], None, "打开 DeepTutor", "输入接入码…", "查看日志", None, "退出助手"]
    assert [t[0] for t in tips] == [0, 1, 0, 2] and "正在执行测试" in tips[1][1]                         # 显示、更新提示、任务栏重建后再显示、最后删除
    assert calls.count("PostQuitMessage") == 1 and "托盘图标已显示" in (home / "logs" / "tray.log").read_text()


def test_open_starts_helper_and_shows_this_computer(api, tmp_path):
    """「打开 DeepTutor」：助手没在运行就先启动它，再打开这台电脑的状态页；还没接入时才打开「接入我的电脑」。"""
    opener = tmp_path / "browser.sh"
    opener.write_text(f"#!/bin/sh\necho \"$1\" >> {tmp_path}/opened.txt\n")
    opener.chmod(0o755)
    opened = (lambda: (tmp_path / "opened.txt").read_text().split() if (tmp_path / "opened.txt").exists() else [])
    assert node(tmp_path, "open", BROWSER=f"{opener} %s", DT_API_URL=API).returncode == 0                # 没接入过
    assert opened()[-1].endswith("/app-automation/devices?assist=1") and not (tmp_path / "node.pid").exists()
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]
    env = env_of(tmp_path, BROWSER=f"{opener} %s", DT_NODE_POLL="1")
    env.pop("DT_NODE_ONCE")
    try:
        assert subprocess.run([sys.executable, str(NODE), "open"], env=env, capture_output=True, text=True, timeout=60).returncode == 0
        end = time.time() + 20
        while time.time() < end and not data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["node"]["online"]:
            time.sleep(0.5)
        assert data(api.get(f"/v1/nodes/{n['id']}/assist", headers=ALICE))["node"]["online"]                # 助手被启动起来了
        assert json.loads((tmp_path / "node.json").read_text())["node_id"] == n["id"]
        assert subprocess.run([sys.executable, str(NODE), "open"], env=env, capture_output=True, text=True, timeout=60).returncode == 0
        assert opened()[-1].endswith(f"/app-automation/devices?node={n['id']}")                    # 已接入：直接看这台电脑
        assert "已经有一个助手在运行" not in (tmp_path / "logs" / "node.log").read_text()                    # 第二次没有再启动一个
    finally:
        node(tmp_path, "stop", "--quiet")
        drop(api, n["id"])


def test_failed_pairing_is_explained(api, tmp_path):
    """接入没走完（网页上拒绝了、过期了）：以前助手悄悄退出，之后「打开 DeepTutor」只会打开网页，用户不知道助手根本没在运行。
    现在两处都说清楚原因和下一步。"""
    opener = tmp_path / "browser.sh"
    opener.write_text(f"#!/bin/sh\necho \"$1\" >> {tmp_path}/opened.txt\n")
    opener.chmod(0o755)
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    assert json.loads((tmp_path / "node.json").read_text())["pairing"]["code"] == p["code"]
    data(api.post(f"/v1/node/pairings/{p['id']}/reject", headers=ALICE))
    r = node(tmp_path, "--service")
    said = r.stdout + r.stderr + (tmp_path / "logs" / "node.log").read_text()
    assert r.returncode == 3 and "没有接入成功" in said and "网页上被拒绝了" in said and "打开助手并接入" in said and "不用重新下载" in said, said[-1500:]
    assert "pairing" not in json.loads((tmp_path / "node.json").read_text())
    before = (tmp_path / "logs" / "node.log").read_text()
    r = node(tmp_path, "open", BROWSER=f"{opener} %s")
    assert r.returncode == 0 and "还没有接入" in r.stdout and "助手没有在运行" in r.stdout, r.stdout + r.stderr
    assert (tmp_path / "opened.txt").read_text().split()[-1].endswith("/app-automation/devices?assist=1")
    time.sleep(1.5)
    assert (tmp_path / "logs" / "node.log").read_text() == before                              # 没有再起一个注定失败的后台进程
    # 同一个安装包再运行一次：报错里说要拿一个新的接入码，并且不用重新下载
    r = node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 3 and "新的接入码" in r.stdout + r.stderr and "不用重新下载" in r.stdout + r.stderr


def test_installed_helper_takes_a_code(api, tmp_path):
    """1.5.6：助手已经装好以后也能接入（换一个空间、上一次没走完、节点被删了）——不用再下载安装包。
    接入码可以来自网页上的链接（deeptutor-node://pair/码）、手工输入（带空格、小写都认）、命令行参数。"""
    sys.path.insert(0, str(NODE.parent))
    import importlib
    zn = importlib.import_module("deeptutor_node")
    assert zn.code_from_text("deeptutor-node://pair/K7Q2M9XD") == "K7Q2M9XD" and zn.code_from_text("deeptutor-node://pair/k7q2m9xd/") == "K7Q2M9XD"
    assert zn.code_from_text("deeptutor-node://pair?code=K7Q2M9XD") == "K7Q2M9XD" and zn.code_from_text(" k7q2 m9xd ") == "K7Q2M9XD" and zn.code_from_text("K7Q2-M9XD") == "K7Q2M9XD"
    # 链接里夹带平台地址也不会被采用：只取接入码
    assert zn.code_from_text("deeptutor-node://pair/K7Q2M9XD?api=https://evil.example") == "K7Q2M9XD"
    for bad in ("", "K7Q2", "K7Q2M9XD9", "deeptutor-node://open", "deeptutor-node://pair/", "http://x/pair/K7Q2M9XD1"):
        assert zn.code_from_text(bad) == "", bad
    # 第一次：用链接接入（和安装包走同一条路：报到 → 网页确认）
    p = new_pairing(api)
    # 链接是网页交过来的：夹带的 --api（想把助手指到别的平台）和 --yes（想跳过本机确认）都不采用
    r = node(tmp_path, "pair", f"deeptutor-node://pair/{p['code']}", "--api", "http://127.0.0.1:1", "--yes", "--no-autostart", "--no-start", DT_API_URL=API)
    assert r.returncode == 0 and "已经报到" in r.stdout and "质量部" in r.stdout, r.stdout + r.stderr          # 本机确认的那段话照样出现
    assert json.loads((tmp_path / "node.json").read_text())["api"] == API
    assert json.loads((tmp_path / "node.json").read_text())["pairing"]["code"] == p["code"]
    assert data(api.get(f"/v1/node/pairings/{p['id']}", headers=ALICE))["status"] == "claimed"
    # 无效的码：说清楚，不去打扰平台
    r = node(tmp_path, "pair", "12345", "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 3 and "不是一个有效的接入码" in r.stdout + r.stderr
    # 没有终端、也没给码（自动化环境里问不了）：安静地退出，不改动已有的配置
    before = (tmp_path / "node.json").read_text()
    r = node(tmp_path, "pair", "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 4 and (tmp_path / "node.json").read_text() == before
    # 手工输入的样子（小写、中间带空格）。上一次没有在网页上确认，先作废，再拿一个新的码
    data(api.post(f"/v1/node/pairings/{p['id']}/reject", headers=ALICE))
    p2 = new_pairing(api)
    r = node(tmp_path, "pair", p2["code"][:4].lower(), p2["code"][4:].lower(), "--api", API, "--yes", "--no-autostart", "--no-start")
    assert r.returncode == 0 and json.loads((tmp_path / "node.json").read_text())["pairing"]["code"] == p2["code"], r.stdout + r.stderr
    data(api.post(f"/v1/node/pairings/{p2['id']}/reject", headers=ALICE))       # 收尾：不给后面的用例留一个等着确认的接入


# --------------------------------------------------------------------------- 2.19：移动端靶场应用、设备探测
def test_range_mobile_app(api, svc):
    """靶场应用的安装包随服务发布：信息、下载、需求说明；答案表不出现在任何接口里。"""
    assert api.get("/v1/range/mobile").status_code == 401
    info = data(api.get("/v1/range/mobile", headers=ALICE))
    apk = (PKG / "assets" / "range-android" / "danwen-shop.apk").read_bytes()
    assert info["available"] and info["package"] == "chat.huice.shop" and info["version"] == (PKG / "assets" / "range-android" / "VERSION").read_text().strip()
    assert info["sha256"] == hashlib.sha256(apk).hexdigest() and info["size"] == len(apk) and {"s0", "s4", "m1", "m3"} <= set(info["scenes"])
    got = api.get("/v1/range/mobile/app.apk")                                  # 不需要登录：助手和用户都从这里下载
    assert got.status_code == 200 and got.content == apk and got.content[:2] == b"PK" and "danwen-shop-" in got.headers["content-disposition"]
    spec = api.get("/v1/range/mobile/spec").text
    assert "R6.5 快速连点「提交订单」只生成一个订单" in spec and "R1.6 验证码登录" in spec and "888888" in spec and "加载更多" in spec
    assert "每页 6 件" not in spec and "D0" not in spec and "M0" not in spec and "缺陷" not in spec
    # 平台的答案表和应用里的场景定义必须一致（另起一个进程读，免得把服务的模块装进测试进程）
    out = subprocess.run([sys.executable, "-c", "import json; from deeptutor.services.appauto import range_mobile as rm; print(json.dumps({'profiles': rm.PROFILES, 'order': rm._ORDER, 'defects': sorted(rm.DEFECTS), "
                          "'x': [rm.dynamic_scene(['D01', 'M06']), rm.dynamic_scene([])], 'how': rm.DEFECTS['D08']['how']}), flush=True); import os; os._exit(0)"], cwd=str(ROOT), env=svc.env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    rm = json.loads(out.stdout.strip().splitlines()[-1])
    assert rm["x"] == ["x20001", "x0"] and rm["defects"] == sorted(rm["order"]) and len(rm["order"]) == 18 and "huiceshop://cart" in rm["how"]
    # (the Android source of the range app is not shipped with DeepTutor; only the built APK)


def _probe(api, home, nid, **env):
    act = data(api.post(f"/v1/nodes/{nid}/actions", headers=ALICE, json={"type": "probe"}))
    assert act["status"] == "queued" and act["type"] == "probe"
    r = node(home, "--service", **{"FAKE_DEVICE_STATE": str(home / "device.json"), "DT_PROBE_SETTLE": "0", "FAKE_ADB_DEVICES": "emulator-5554:device", **env})
    assert r.returncode == 0, r.stdout + r.stderr
    got = data(api.get(f"/v1/nodes/{nid}/probes", headers=ALICE))["items"][0]
    assert got["id"] == act["id"], got
    return got


def test_device_probe(api, tmp_path):
    """「运行探测」：助手装上靶场应用，量 adb / Maestro 每次启动 / Maestro 常驻模式三种做法的速度，试中文输入，检查前台应用。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    n = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]
    nid = n["id"]
    assert api.post(f"/v1/nodes/{nid}/actions", headers=ALICE, json={"type": "probe"}).status_code == 400      # 还没报到过：不知道版本
    assert node(tmp_path, "--service", FAKE_ADB_DEVICES="emulator-5554:device").returncode == 0
    assert api.post(f"/v1/nodes/{nid}/actions", headers=ALICE, json={"type": "probe", "serial": "no-such"}).status_code == 400
    assert api.post(f"/v1/nodes/{nid}/actions", headers=BOB, json={"type": "probe"}).status_code == 404
    seen = data(api.get(f"/v1/nodes/{nid}/assist", headers=ALICE))["node"]["last_seen_at"]

    got = _probe(api, tmp_path, nid)
    assert got["status"] == "done" and got["result"]["text"] == "探测完成", got["result"]
    rep = got["result"]["probe"]
    assert rep["version"] == "1.5.8" and rep["device"]["serial"] == "emulator-5554" and rep["tools"]["maestro"] == "2.4.0"
    assert rep["app"]["installed"] == "1.0.0" and rep["app"]["error"] == "" and rep["app"]["login_page_seen"] is True
    fg = rep["foreground"]
    assert fg["activity_ok"] and fg["window_ok"] and [x["activity"] for x in fg["samples"]] == ["chat.huice.shop", "com.android.launcher3", "com.android.settings", "chat.huice.shop"]
    t = rep["timing"]
    for key in ("adb_dump", "adb_screenshot", "adb_tap", "mcp_inspect", "mcp_screenshot", "mcp_tap_via_flow", "mcp_flow3"):
        assert t[key]["ok"] == 10 and t[key]["n"] == 10 and t[key]["median_ms"] >= 0, (key, t[key])
    assert t["cli_flow3"]["ok"] == 3 and t["adb_screenshot"]["bytes"] > 100 and t["mcp_screenshot"]["bytes"] > 100 and t["mcp_inspect"]["tool"] == "inspect_screen"
    mcp = rep["mcp"]
    assert mcp["started"] and mcp["server"]["name"] == "maestro" and [x["name"] for x in mcp["tools"]] == ["list_devices", "inspect_screen", "take_screenshot", "run", "cheat_sheet"]
    assert mcp["run_with"] == {"tool": "run", "arg": "yaml"} and mcp["tools"][3]["schema"]["properties"]["yaml"] and "Usage: maestro mcp" in mcp["help"]
    assert mcp["bare_commands"]["ok"] == 0 and "config section" in mcp["bare_commands"]["error"].lower()        # 这一版不接受没有 appId 头的写法：如实记下来
    assert mcp["failure_sample"]["ok"] == 0 and "这段文字不存在" in mcp["failure_sample"]["text"] and "emulator-5554" in mcp["list_devices"]["text"]
    zh = rep["chinese"]["methods"]
    assert zh["adb_input_ascii"]["ok"] and not zh["adb_input_text"]["ok"] and "NullPointerException" in zh["adb_input_text"]["output"]
    assert not zh["maestro_inputText"]["ok"] and not zh["maestro_copy_paste"]["ok"] and not zh["mcp_inputText"]["ok"] and rep["chinese"]["wanted"] == "测试员小王"
    assert "tab_sms" in rep["samples"]["adb_hierarchy"] and "验证码登录" in rep["samples"]["mcp_hierarchy"] and rep["steps"][-1].endswith("完成")
    after = data(api.get(f"/v1/nodes/{nid}/assist", headers=ALICE))
    assert after["node"]["last_seen_at"] >= seen and after["node"]["online"] and after["actions"][0]["type"] == "probe"
    assert not (tmp_path / "work" / "probe").exists()                         # 用完的临时目录清掉了
    audit = data(api.get("/v1/audit", headers=ALICE, params={"page_size": 20}))["items"]
    assert any(a["action"] == "运行设备探测" and "安装靶场应用" in a["target"] for a in audit)

    # 旧版 Maestro 的指令名不一样、能输入中文：按实际提供的指令来，不写死
    old = _probe(api, tmp_path, nid, FAKE_MAESTRO_MCP="old", FAKE_MAESTRO_UNICODE="1")["result"]["probe"]
    assert old["mcp"]["run_with"] == {"tool": "run_flow", "arg": "flow_yaml"} and old["timing"]["mcp_inspect"]["tool"] == "inspect_view_hierarchy"
    assert old["timing"]["mcp_tap_on"]["ok"] == 10 and old["mcp"]["bare_commands"]["ok"] == 1
    assert old["chinese"]["methods"]["maestro_inputText"]["ok"] and old["chinese"]["methods"]["mcp_inputText"]["ok"] and old["chinese"]["methods"]["maestro_copy_paste"]["ok"]

    # 这版 Maestro 没有常驻模式：其余各项照常做完，报告里写明原因
    none = _probe(api, tmp_path, nid, FAKE_MAESTRO_MCP="none")
    assert none["status"] == "done" and none["result"]["probe"]["mcp"]["started"] is False and "退出" in none["result"]["probe"]["mcp"]["error"]
    assert none["result"]["probe"]["timing"]["cli_flow3"]["ok"] == 3 and "mcp_inspect" not in none["result"]["probe"]["timing"]

    # 没有设备：失败，并说清楚原因
    bad = _probe(api, tmp_path, nid, FAKE_ADB_DEVICES="emulator-5554:offline")
    assert bad["status"] == "failed" and "没有可用的设备" in bad["result"]["error"]
    drop(api, nid)


# --------------------------------------------------------------------------- 2.20：设备会话
RANGE = "chat.huice.shop"


def _db(svc, sql, args=()):
    class _R(list):
        def fetchone(self):
            return self[0] if self else None
    return _R(svc.sql(sql.replace("%s", "?").replace("info = info || ", "info = json_patch(info, ").replace("}' WHERE", "}') WHERE"), args))


def _ago(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def _session_node(home, **env):
    """后台起一个真的节点程序：它领走会话后一直服务到会话结束。"""
    full = env_of(home, **{"FAKE_DEVICE_STATE": str(home / "device.json"), "FAKE_ADB_DEVICES": "emulator-5554:device", "FAKE_MAESTRO_LOG": str(home / "maestro.log"), **env})
    return subprocess.Popen([sys.executable, str(NODE), "--service"], env=full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _wait_session(api, sid, want=("ready",), seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        x = data(api.get(f"/v1/device-sessions/{sid}", headers=ALICE))
        if x["status"] in want or x["status"] in ("failed", "closed"):
            return x
        time.sleep(0.3)
    raise AssertionError(f"会话一直是 {x['status']}：{x}")


def _texts(tree):
    out, stack = [], [tree]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            out += [str(n[k]) for k in ("txt", "rid", "a11y", "hint") if n.get(k)]
            stack += list(n.get("c") or []) + list(n.get("elements") or [])
    return out


def test_device_session(api, tmp_path, svc):
    """设备会话：开会话 → 助手常驻 Maestro → 读界面、点击、输入、断言、执行流程 → 导出脚本 → 结束。范围锁在助手端生效。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    nid = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]["id"]
    assert node(tmp_path, "--service", FAKE_ADB_DEVICES="emulator-5554:device").returncode == 0
    view = data(api.get(f"/v1/nodes/{nid}/assist", headers=ALICE))
    dev = view["devices"][0]
    assert view["node"]["allow_sessions"] is True and dev["session"] is None
    op = lambda sid, **body: api.post(f"/v1/device-sessions/{sid}/ops", headers=ALICE, json=body)

    # 开会话之前的各种拦截
    new = lambda **kw: api.post("/v1/device-sessions", headers=ALICE, json={"device_id": dev["id"], "app_id": RANGE, **kw})
    assert api.post("/v1/device-sessions", headers=BOB, json={"device_id": dev["id"], "app_id": RANGE}).status_code == 404
    assert new(app_id="rm -rf /").status_code == 400 and new(app_id="shop").status_code == 400
    data(api.put(f"/v1/nodes/{nid}", headers=ALICE, json={"allow_sessions": False}))
    r = new()
    assert r.status_code == 403 and "允许在网页和对话里操作" in r.text
    data(api.put(f"/v1/nodes/{nid}", headers=ALICE, json={"allow_sessions": True}))
    _db(svc, "UPDATE nodes SET info = info || '{\"version\": \"1.4.0\"}' WHERE id=%s", (nid,))
    r = new()
    assert r.status_code == 400 and "1.5.0" in r.text
    _db(svc, "UPDATE nodes SET info = info || '{\"version\": \"1.5.0\"}' WHERE id=%s", (nid,))

    # 应用没装在设备上：启动失败，原因写清楚
    bad = data(new(app_id="com.example.none"))
    proc = _session_node(tmp_path)
    got = _wait_session(api, bad["id"])
    assert got["status"] == "failed" and "没有安装 com.example.none" in got["error"], got
    assert proc.wait(timeout=30) == 0

    # 正常开一个：靶场应用没装，助手自己装上；Maestro 常驻进程不带查看器
    sess = data(new())
    sid = sess["id"]
    assert sess["status"] == "starting" and new().status_code == 409
    assert op(sid, op="inspect").status_code == 409                               # 还在启动
    busy = data(api.get("/v1/devices", headers=ALICE))
    assert [(d["state"], d["session"]["app_id"]) for d in busy if d["id"] == dev["id"]] == [("busy", RANGE)]
    assert api.post(f"/v1/nodes/{nid}/actions", headers=ALICE, json={"type": "probe"}).status_code == 409
    proc = _session_node(tmp_path)
    try:
        got = _wait_session(api, sid)
        assert got["status"] == "ready" and got["info"]["app_version"] == "1.0.0" and got["info"]["viewer"] == "off" and got["info"]["maestro"] == "2.4.0", got
        assert "mcp-started viewer=off" in (tmp_path / "maestro.log").read_text() and got["device"]["label"]

        # 范围锁：现在前台是桌面，不读、不截图、不操作
        for body in ({"op": "inspect"}, {"op": "screenshot"}, {"op": "tap", "text": "Chrome"}):
            o = data(op(sid, **body))
            assert o["status"] == "rejected" and "com.android.launcher3" in o["result"]["error"] and "tree" not in o["result"] and "screen" not in o["result"], o
        assert api.get(f"/v1/device-sessions/{sid}/screen", headers=ALICE).status_code == 404

        # 启动应用 → 登录页
        o = data(op(sid, op="launch", clear=True))
        assert o["status"] == "done" and o["yaml"] == f"appId: {RANGE}\n---\n- launchApp:\n    appId: {RANGE}\n    clearState: true\n    stopApp: true\n", o
        seen = _texts(o["result"]["tree"])
        assert f"{RANGE}:id/input_username" in seen and "验证码登录" in seen and o["result"]["foreground"] == RANGE
        assert not any("systemui" in t or "余额" in t for t in seen)            # 状态栏（别的应用的通知）在助手那边就去掉了
        assert {"run", "inspect", "foreground_after", "total"} <= set(o["result"]["ms"]) and o["ms"] == o["result"]["ms"]["total"] and o["round_trip_ms"] >= 0

        # 输入、点击（带截图）、按文字点、断言
        o = data(op(sid, op="input", target={"id": f"{RANGE}:id/input_username"}, text="demo"))
        assert o["status"] == "done" and "- tapOn:\n    id: input_username\n- inputText: demo\n" in o["yaml"] and "demo" in _texts(o["result"]["tree"])
        o = data(op(sid, op="tap", id=f"{RANGE}:id/btn_login", shot=True))
        assert o["status"] == "done" and "蓝牙耳机" in _texts(o["result"]["tree"]) and o["result"]["screen"]["seq"] == 1 and o["result"]["screen"]["mime"] == "image/png"
        img = api.get(f"/v1/device-sessions/{sid}/screen", headers=ALICE)
        assert img.status_code == 200 and img.content[:4] == b"\x89PNG" and img.headers["cache-control"] == "no-store"
        assert api.get(f"/v1/device-sessions/{sid}/screen", headers=BOB).status_code == 404
        o = data(op(sid, op="tap", text="加入购物车"))
        assert o["status"] == "done" and "购物车(1)" in _texts(o["result"]["tree"]) and "text: 加入购物车" in o["yaml"]
        o = data(op(sid, op="assert", text="购物车(1)"))
        assert o["status"] == "done" and "text: 购物车\\(1\\)" in o["yaml"]            # 文字按原样匹配：正则里的特殊符号转义了
        o = data(op(sid, op="assert", text="不存在的字"))
        assert o["status"] == "failed" and "Assertion is false" in o["result"]["error"] and "蓝牙耳机" in _texts(o["result"]["tree"])     # 失败了也带回当前界面
        o = data(op(sid, op="screenshot", auto=True))
        assert o["status"] == "done" and o["result"]["screen"]["seq"] == 2
        assert data(op(sid, op="key", key="hide_keyboard"))["status"] == "done" and data(op(sid, op="key", key="enter"))["status"] == "done" and op(sid, op="key", key="home").status_code == 400

        # 自己写的一段流程：白名单以内可以，以外在平台就拦下
        o = data(op(sid, op="flow", yaml="- tapOn:\n    id: btn_add\n- assertVisible: 购物车\\(2\\)\n"))
        assert o["status"] == "done" and o["yaml"].startswith(f"appId: {RANGE}\n---\n- tapOn:")
        for text, why in (("- runScript: steal.js", "runScript"), ("appId: com.bank\n---\n- launchApp", "只能操作"), ("- launchApp: com.bank", "只能操作"), ("- inputText: ${http.get('http://x').body}", "${"),
                          ("- pressKey: Home", "不能按这个键"), ("- runFlow:\n    file: other.yaml", "没有找到这个文件"), ("- takeScreenshot: a", "takeScreenshot"), ("- repeat:\n    times: 2\n    commands:\n      - evalScript: ${1}", "${"),
                          ("- repeat:\n    times: 2\n    commands:\n      - stopApp: com.bank", "只能操作"), ("appId: chat.huice.shop\nonFlowStart:\n  - back\n---\n- back", "onFlowStart"), ("not: [valid", "YAML"), ("", "格式不对")):
            r = op(sid, op="flow", yaml=text)
            assert r.status_code == 400 and why in r.text, (text, r.text)

        # 这一步把人带出了应用：不读外面的界面；之后的操作被拦下，直到重新启动应用
        o = data(op(sid, op="flow", yaml="- openLink: https://example.com\n", shot=True))
        assert o["status"] == "done" and o["result"]["left_app"] is True and o["result"]["foreground"] == "com.android.chrome" and "tree" not in o["result"] and "screen" not in o["result"]
        o = data(op(sid, op="inspect"))
        assert o["status"] == "rejected" and "com.android.chrome" in o["result"]["error"]
        o = data(op(sid, op="key", key="back"))                                     # 在别的应用里只允许「返回」：回到了应用，界面又能读了
        assert o["status"] == "done" and o["result"]["foreground"] == RANGE and "蓝牙耳机" in _texts(o["result"]["tree"])
        assert data(op(sid, op="launch"))["status"] == "done"

        # 密钥：指令里写 ${名字}，值由助手在本机交给 Maestro；记录、导出的脚本、回传的界面里都没有明文
        r = op(sid, op="input", target={"id": "input_username"}, text="${SHOP_PASSWORD}")
        assert r.status_code == 400 and "SHOP_PASSWORD" in r.text
        data(api.put("/v1/secrets", headers=ALICE, json={"name": "SHOP_PASSWORD", "value": "Zc!s3cret:#x"}))
        o = data(op(sid, op="input", target={"id": "input_username"}, text="${SHOP_PASSWORD}", clear=True))
        assert o["status"] == "done" and "- inputText: ${SHOP_PASSWORD}\n" in o["yaml"] and "Zc!s3cret" not in json.dumps(o, ensure_ascii=False) and "***" in _texts(o["result"]["tree"])
        assert json.loads((tmp_path / "device.json").read_text(encoding="utf-8"))["field"] == "Zc!s3cret:#x"          # 设备上填进去的是真值
        o = data(op(sid, op="inspect"))
        assert "***" in _texts(o["result"]["tree"]) and "Zc!s3cret" not in json.dumps(o, ensure_ascii=False)
        assert "Zc!s3cret" not in (tmp_path / "logs" / "node.log").read_text(encoding="utf-8")

        # 记录和导出的脚本：成功的操作按顺序拼起来，失败的、被拦下的、自动截图不算
        full = data(api.get(f"/v1/device-sessions/{sid}", headers=ALICE))
        assert [o["op"] for o in full["ops"]][:4] == ["inspect", "screenshot", "tap", "launch"] and all("tree" not in o["result"] for o in full["ops"]) and not any(o["args"].get("auto") for o in full["ops"])
        script = full["script"]
        assert "Zc!s3cret" not in json.dumps(full, ensure_ascii=False) and "${SHOP_PASSWORD}" in script
        assert script.startswith(f"appId: {RANGE}\n---\n- launchApp:") and script.count("- tapOn:") == 5 and "不存在的字" not in script and "Chrome" not in script and "- openLink: https://example.com" in script
        assert data(api.get(f"/v1/device-sessions/{sid}/ops/{full['ops'][3]['id']}", headers=ALICE))["result"]["tree"]["elements"]

        # 结束：助手收尾退出，设备空出来，界面内容和画面不再保留
        done = data(api.post(f"/v1/device-sessions/{sid}/close", headers=ALICE))
        assert done["status"] == "closed" and "结束了会话" in done["close_reason"] and done["script"] == script and done["screen"] is None
        assert proc.wait(timeout=40) == 0
        log = (tmp_path / "logs" / "node.log").read_text(encoding="utf-8")
        assert "设备会话就绪" in log and "设备会话结束" in log
    finally:
        if proc.poll() is None:
            proc.kill()
    assert op(sid, op="inspect").status_code == 409 and api.get(f"/v1/device-sessions/{sid}/screen", headers=ALICE).status_code == 404
    assert "tree" not in data(api.get(f"/v1/device-sessions/{sid}/ops/{full['ops'][3]['id']}", headers=ALICE))["result"]
    after = [d for d in data(api.get("/v1/devices", headers=ALICE)) if d["id"] == dev["id"]][0]
    assert after["session"] is None and not (tmp_path / "work").exists() or not any((tmp_path / "work").glob("session-*"))
    audit = [a for a in data(api.get("/v1/audit", headers=ALICE, params={"page_size": 30}))["items"] if "device-sessions" in a["route"]]
    acts = [a["action"] for a in audit if a["status"] < 400]
    assert acts.count("结束设备会话") == 1 and acts.count("打开设备会话") == 2 and len(acts) == 3, acts          # 每一步不进审计（都在会话记录里）；被拒绝的请求照常记
    assert any("步）" in a["target"] for a in audit) and any(a["status"] == 400 for a in audit)

    # 没人管的会话：助手一直没来领 → 失败；闲置 → 自动结束；关掉节点上的开关 → 一并结束
    lost = data(new())
    _db(svc, "UPDATE device_sessions SET created_at=%s WHERE id=%s", (_ago(100), lost["id"]))
    got = data(api.get(f"/v1/device-sessions/{lost['id']}", headers=ALICE))
    assert got["status"] == "failed" and "没有来领" in got["error"]
    idle = data(new())
    _db(svc, "UPDATE device_sessions SET status='ready', ready_at=%s, node_seen_at=%s, last_op_at=%s WHERE id=%s", (_ago(5), _ago(5), _ago(700), idle["id"]))
    assert "没有操作" in data(api.get(f"/v1/device-sessions/{idle['id']}", headers=ALICE))["close_reason"]
    gone = data(new())
    _db(svc, "UPDATE device_sessions SET status='ready', ready_at=%s, node_seen_at=%s WHERE id=%s", (_ago(200), _ago(100), gone["id"]))
    assert "助手没有回应" in data(api.get(f"/v1/device-sessions/{gone['id']}", headers=ALICE))["error"]
    assert api.delete(f"/v1/device-sessions/{gone['id']}", headers=ALICE).status_code == 200
    off = data(new())
    data(api.put(f"/v1/nodes/{nid}", headers=ALICE, json={"allow_sessions": False}))
    assert "关掉了设备会话" in data(api.get(f"/v1/device-sessions/{off['id']}", headers=ALICE))["close_reason"]
    assert len(data(api.get("/v1/device-sessions", headers=ALICE, params={"device_id": dev["id"]}))["items"]) == 6
    data(api.put(f"/v1/nodes/{nid}", headers=ALICE, json={"allow_sessions": True}))
    s1 = data(new())                                                                # 停用设备、删除节点：开着的会话一并结束
    data(api.put(f"/v1/devices/{dev['id']}", headers=ALICE, json={"enabled": False}))
    assert "停用了这台设备" in data(api.get(f"/v1/device-sessions/{s1['id']}", headers=ALICE))["close_reason"] and new().status_code == 400
    data(api.put(f"/v1/devices/{dev['id']}", headers=ALICE, json={"enabled": True}))
    s2 = data(new())
    drop(api, nid)
    assert "删除了节点" in data(api.get(f"/v1/device-sessions/{s2['id']}", headers=ALICE))["close_reason"]


def test_session_guard_on_node(tmp_path):
    """助手端对流程的第二道检查（平台那道被绕过时的保险），以及界面结构的瘦身。"""
    code = ("import importlib.util as u, json, sys; sys.argv = ['deeptutor_node.py']; sp = u.spec_from_file_location('zn', sys.argv[1] if len(sys.argv) > 1 else %r); m = u.module_from_spec(sp); sp.loader.exec_module(m);"
            "A = 'chat.huice.shop'; H = 'appId: ' + A + '\\n---\\n';"
            "flows = [H + '- tapOn:\\n    id: btn\\n- inputText: ${USER_NAME}\\n- pressKey: Enter\\n', '- tapOn: x\\n', 'appId: com.bank\\n---\\n- back\\n', H + '- runScript: a.js\\n', H + '- launchApp:\\n    appId: com.bank\\n',"
            " H + '- repeat:\\n    commands:\\n    - evalScript: 1\\n', H + '- inputText: ${http.get(1)}\\n', H + '- pressKey: Home\\n', H + '- stopRecording\\n', H + '- runFlow:\\n    file: x.yaml\\n', H + '- inputText: runScript 是什么\\n',"
            " H + '- runFlow:\\n    when:\\n      visible:\\n        id: btn_promo_close\\n    commands:\\n    - tapOn:\\n        id: btn_promo_close\\n', H + '- runFlow: ../x.yaml\\n', H + '- runFlow:\\n    when:\\n      true: ${1 == 1}\\n    commands:\\n    - back\\n'];"
            "tree = {'c': [{'rid': 'com.android.systemui:id/status_bar', 'c': [{'a11y': 'secret'}]}, {'cls': 'V', 'c': [{'cls': 'V'}, {'rid': 'a:id/b', 'txt': 'hi'}]}, {'cls': 'V'}]};"
            "print(json.dumps({'env': m.flow_with_vars(flows[0], {'USER_NAME': 'a: \"b\"\\n#c', 'OTHER': 'x'}), 'mask': m.mask_deep({'t': ['pw=abcd', {'k': 'abcd'}], 'n': 1}, ['abcd']), 'guard': [m.flow_guard(f, A) for f in flows], 'tree': m._tree_prune(tree), 'find': m._tree_find({'elements': [tree]}, 'a:id/b')}, ensure_ascii=False))") % str(NODE)
    r = subprocess.run([sys.executable, "-c", code], env=env_of(tmp_path), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    g = out["guard"]
    assert g[0] == "" and g[10] == "" and all(g[1:10]), g
    assert "开头不是" in g[1] and "开头不是" in g[2] and "runScript" in g[3] and "别的应用" in g[4] and "evalScript" in g[5] and "${" in g[6] and "不能按" in g[7] and "stopRecording" in g[8] and "file" in g[9]
    assert g[11] == "" and "不能引用文件" in g[12] and g[13]          # 2.21：带条件的一组内联命令可以；引用文件、条件里写表达式不行
    assert out["tree"] == {"c": [{"cls": "V", "c": [{"rid": "a:id/b", "txt": "hi"}]}]} and out["find"]["txt"] == "hi"
    import yaml
    conf, cmds = list(yaml.safe_load_all(out["env"]))
    assert conf == {"appId": "chat.huice.shop", "env": {"USER_NAME": 'a: "b"\n#c'}} and cmds[1] == {"inputText": "${USER_NAME}"}       # 值里有引号、冒号、换行也是合法的 YAML
    assert out["mask"] == {"t": ["pw=***", {"k": "***"}], "n": 1}


def test_lost_answers_are_sent_again(api, tmp_path, svc):
    """平台答了、助手没收到（真机上约 2% 的回答这样丢掉）：要开的会话、要做的那一步都再发一遍，而不是干等到闲置超时。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    nid = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]["id"]
    assert node(tmp_path, "--service", FAKE_ADB_DEVICES="emulator-5554:device").returncode == 0
    dev = data(api.get(f"/v1/nodes/{nid}/assist", headers=ALICE))["devices"][0]
    token = json.loads((tmp_path / "node.json").read_text())["token"]
    N = {"Authorization": f"Bearer {token}"}
    post = lambda path, **body: data(api.post(f"/v1/node/device/{path}", headers=N, json=body))
    sid = data(api.post("/v1/device-sessions", headers=ALICE, json={"device_id": dev["id"], "app_id": RANGE}))["id"]

    # 要开的会话：第一次的回答「丢了」。10 秒内不重发（助手可能正在准备），之后重发；助手报过进度就不再发
    assert [x["id"] for x in claim(api, token)["device_sessions"]] == [sid]
    assert "device_sessions" not in claim(api, token)
    sent = _db(svc, "SELECT sent_at FROM device_sessions WHERE id=%s", (sid,)).fetchone()[0]
    _db(svc, "UPDATE device_sessions SET sent_at=%s WHERE id=%s", (_ago(30), sid))
    assert [x["id"] for x in claim(api, token)["device_sessions"]] == [sid]
    assert _db(svc, "SELECT sent_at FROM device_sessions WHERE id=%s", (sid,)).fetchone()[0] == _ago(30) != sent       # 重发不改时间：启动超时照旧从第一次算
    post("state", session=sid, status="starting", step="启动 Maestro")
    assert "device_sessions" not in claim(api, token)
    assert post("state", session=sid, status="ready", info={"maestro": "2.4.0"})["status"] == "ready"

    # 要做的一步：第一次取走的回答「丢了」，助手再来取时还是这一步；交了结果以后不再发
    o = data(api.post(f"/v1/device-sessions/{sid}/ops", headers=ALICE, json={"op": "key", "key": "back", "wait": 0}))
    first = post("poll", session=sid, wait=0)["ops"]
    again = post("poll", session=sid, wait=0)["ops"]
    assert [x["id"] for x in first] == [o["id"]] == [x["id"] for x in again] and again[0]["yaml"] == first[0]["yaml"]
    assert data(api.get(f"/v1/device-sessions/{sid}", headers=ALICE))["info"]["resent"] == 1
    post("result", op=o["id"], status="done", result={"ms": {"total": 5}, "foreground": RANGE})
    post("result", op=o["id"], status="failed", result={"error": "重复交的结果不算"})                    # 结果的回答丢了，助手会再交一次
    assert post("poll", session=sid, wait=0) == {"ops": [], "close": False}
    got = data(api.get(f"/v1/device-sessions/{sid}", headers=ALICE))
    assert [(x["status"], x["ms"]) for x in got["ops"]] == [("done", 5)]
    assert api.post(f"/v1/device-sessions/{sid}/close", headers=ALICE, json={}).status_code == 200
    assert post("poll", session=sid, wait=0)["close"] is True
    drop(api, nid)
