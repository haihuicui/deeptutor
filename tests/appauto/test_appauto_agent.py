"""App 专家的对话工具（mobile / mobile_file）：和 但问智测 的 mobile-e2e 技能脚本同一套命令，在服务端跑。
设备是真的节点程序 + tests/appauto/bin 下的假 adb / maestro。"""
import json
import os
import subprocess
import sys
import time

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from aa_common import ALICE, API, REPO, data  # noqa: E402
from test_appauto_assist import _session_node, new_pairing, node  # noqa: E402

DRIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_drive.py")

FLOW = """appId: chat.huice.shop
name: TC-001 正确的账号可以登录
---
- launchApp: {clearState: true}
- runFlow: ../subflows/login.yaml
- assertVisible: "蓝牙耳机"
"""
LOGIN = """appId: chat.huice.shop
---
- tapOn: {id: input_username}
- inputText: demo
- tapOn: {id: btn_login}
"""
CASES = {"project": "靶场 App", "base_url": "app://chat.huice.shop", "cases": [
    {"id": "TC-001", "title": "正确的账号可以登录", "priority": "P0", "type": "功能", "steps": [{"action": "登录", "expected": "看到商品"}], "automation": "auto"}]}


def drive(svc, steps, user="alice", session="chat-1", timeout=240, popen=False):
    env = {**os.environ, "PYTHONPATH": str(REPO), "DEEPTUTOR_APPAUTO_DATA_DIR": svc.data_dir, "DEEPTUTOR_APPAUTO_INTERNAL_URL": API,
           "DEEPTUTOR_APPAUTO_PUBLIC_URL": API}
    args = [sys.executable, DRIVE, json.dumps(steps, ensure_ascii=False), user, session]
    if popen:
        return subprocess.Popen(args, env=env, cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    r = subprocess.run(args, env=env, cwd=str(REPO), capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, r.stderr[-3000:]
    return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]


def test_files_help_and_guards(svc):
    out = drive(svc, [
        ["cmd", "help"], ["cmd", "guide"], ["cmd", "guide maestro"], ["cmd", "guide nope"],
        ["file", "write", "mobile/flows/TC-001-login.yaml", FLOW], ["file", "list"], ["file", "read", "mobile/flows/TC-001-login.yaml"],
        ["file", "write", "../../etc/x.yaml", "x"], ["file", "write", "mobile/../../x.yaml", "x"], ["file", "write", "mobile/a.sh", "x"],
        ["file", "read", "/etc/passwd"], ["cmd", "do /etc/passwd"], ["cmd", "tap"], ["cmd", "frobnicate"], ["cmd", "input id=a 'oops"],
        ["file", "delete", "mobile/flows/TC-001-login.yaml"], ["cmd", "do -"], ["cmd", "spec"],
    ])
    assert "check" in out[0]["text"] and "必须遵守的六条" in out[1]["text"] and "launchApp" in out[2]["text"] and "guide maestro" in out[3]["text"]
    assert out[4]["ok"] and "mobile check flows/TC-001-login.yaml" in out[4]["text"]
    assert "mobile/flows/TC-001-login.yaml" in out[5]["text"] and out[6]["text"] == FLOW.strip() or FLOW in out[6]["text"]
    assert [o["ok"] for o in out[7:11]] == [False] * 4
    assert not out[11]["ok"] and "没有找到流程文件" in out[11]["text"] and "root:" not in out[11]["text"]
    assert not out[12]["ok"] and "[做不了]" in out[12]["text"]
    assert not out[13]["ok"] and "命令写得不对" in out[13]["text"] and not out[14]["ok"] and "引号" in out[14]["text"]
    assert out[15]["ok"] and not out[16]["ok"] and "stdin" in out[16]["text"]
    assert out[17]["ok"] and "但问商城" in out[17]["text"]
    assert svc.data_dir not in json.dumps(out, ensure_ascii=False)          # 服务器上的路径不出现在输出里


def test_devices_without_node(svc):
    out = drive(svc, [["cmd", "devices"], ["cmd", "open"], ["cmd", "status"]], user="carol")
    assert "还没有接入任何设备" in out[0]["text"] and not out[1]["ok"] and "接入我的电脑" in out[1]["text"]
    assert "设备会话：没有" in out[2]["text"] and "还没有移动端工程" in out[2]["text"]


def test_explore_check_save_run(api, tmp_path, svc):
    """对话里的整套流程：开会话 → 读界面、输入、点击 → 写流程 → check 跑通 → save 入库 → run 全量回归 → result。"""
    p = new_pairing(api)
    assert node(tmp_path, "setup", "--code", p["code"], "--api", API, "--yes", "--no-autostart", "--no-start").returncode == 0
    nid = data(api.post(f"/v1/node/pairings/{p['id']}/approve", headers=ALICE, json={}))["node"]["id"]
    assert node(tmp_path, "--service", FAKE_ADB_DEVICES="emulator-5554:device").returncode == 0
    out = drive(svc, [["cmd", "devices"]])
    assert "emulator-5554" in out[0]["text"] and "可以操作" in out[0]["text"], out

    agent = drive(svc, [
        ["cmd", "open"],
        ["cmd", "input id=input_username demo"],
        ["cmd", "tap id=btn_login"],
        ["cmd", "do -", "- tapOn: {text: 加入购物车}\n"],
        ["file", "write", "mobile/subflows/login.yaml", LOGIN],
        ["file", "write", "mobile/flows/TC-001-login-ok.yaml", FLOW],
        ["file", "write", "specs/cases.json", json.dumps(CASES, ensure_ascii=False)],
        ["cmd", "save --name 靶场App"],
        ["cmd", "check --keep-going flows/TC-001-login-ok.yaml"],
        ["cmd", "status"],
        ["cmd", "save --name 靶场App --message 对话里生成"],
        ["cmd", "close"],
    ], popen=True)
    time.sleep(2)
    proc = _session_node(tmp_path)
    try:
        stdout, stderr = agent.communicate(timeout=300)
    finally:
        if proc.poll() is None:
            proc.wait(timeout=30)
    assert agent.returncode == 0, stderr[-3000:]
    res = [json.loads(x) for x in stdout.splitlines() if x.strip()]
    texts = [r["text"] for r in res]
    assert res[0]["ok"] and "就绪" in texts[0] and "input_username" in texts[0], texts[0]
    assert res[1]["ok"] and "demo" in texts[1], texts[1]
    assert res[2]["ok"] and "蓝牙耳机" in texts[2], texts[2]
    assert res[3]["ok"] and "购物车(1)" in texts[3], texts[3]
    assert not res[7]["ok"] and "还没有在设备上跑通" in texts[7]                       # 没跑通不能入库
    assert res[8]["ok"] and "跑通 1 条" in texts[8], texts[8]
    assert "已跑通 1 次" in texts[9], texts[9]
    assert res[10]["ok"] and "已入库：工程「靶场App」第 1 版" in texts[10], texts[10]
    assert "设备会话已结束" in texts[11], texts[11]

    projects = data(api.get("/v1/projects", headers=ALICE, params={"kind": "mobile"}))["items"]
    proj = next(x for x in projects if x["name"] == "靶场App")
    assert proj["latest_seq"] == 1
    v = data(api.get(f"/v1/projects/{proj['id']}/versions/1", headers=ALICE))
    names = {f["path"] for f in v["files"]}
    assert {"mobile/flows/TC-001-login-ok.yaml", "mobile/subflows/login.yaml", "specs/cases.json"} <= names, names
    assert v["source"] == "agent" or v["session_id"] == "chat-1", v
    assert not any(n.startswith("mobile/.") for n in names)
    sessions = data(api.get("/v1/device-sessions", headers=ALICE))["items"]
    assert sessions and sessions[0]["status"] == "closed"

    # 全量回归走平台的执行通道：节点领走执行；结果写回工作区
    runner = drive(svc, [["cmd", "run --wait 120"], ["cmd", "result"], ["file", "read", "e2e/results/summary.json"]], popen=True)
    time.sleep(3)
    r = node(tmp_path, "--service", FAKE_ADB_DEVICES="emulator-5554:device")
    assert r.returncode == 0, r.stdout + r.stderr
    stdout, stderr = runner.communicate(timeout=200)
    assert runner.returncode == 0, stderr[-3000:]
    res = [json.loads(x) for x in stdout.splitlines() if x.strip()]
    assert "已触发执行 #1" in res[0]["text"] and "共 1 条" in res[0]["text"], res[0]["text"]
    assert "执行 #1" in res[1]["text"] and res[2]["ok"] and '"seq": 1' in res[2]["text"]
    runs = data(api.get("/v1/exec/runs", headers=ALICE, params={"project_id": proj["id"]}))["items"]
    assert runs[0]["trigger"] == "agent"

    # 另一个对话有自己的工作区；对话专家用的是会过期的 sandbox 令牌
    other = drive(svc, [["file", "list"], ["cmd", "pull --name 靶场App"], ["file", "list"]], session="chat-2")
    assert "还没有文件" in other[0]["text"] and "已从测试项目恢复「靶场App」第 1 版" in other[1]["text"] and "TC-001-login-ok.yaml" in other[2]["text"]
    agent_tokens = svc.sql("SELECT kind, expires_at FROM api_tokens WHERE tenant_id='alice' AND kind='sandbox'")
    assert agent_tokens and all(exp for _, exp in agent_tokens)          # 每个子进程领一个（服务里是进程内缓存），都有过期时间
    api.delete(f"/v1/nodes/{nid}", headers=ALICE)
