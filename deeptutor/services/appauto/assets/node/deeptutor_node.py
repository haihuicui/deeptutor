#!/usr/bin/env python3
"""DeepTutor App 自动化执行节点：领取回归任务 → 下载工程 → 跑统一入口命令 → 上传统一格式的结果和证据。不调用任何模型。

    DT_API_URL=http://你的DeepTutor地址/api/appauto DT_NODE_TOKEN=zn_… python3 deeptutor_node.py

只用 Python 标准库，Windows / macOS / Linux 都能直接跑。节点主动向平台发起连接（HTTPS 出站），所以可以放在内网、防火墙后面。
两个必填项也可以写在脚本同目录（或当前目录）的 deeptutor-node.env 里，每行一个 KEY=VALUE，省得每次设环境变量。

    python3 deeptutor_node.py --doctor      逐项检查这台机器能不能跑（平台连接、adb、设备、Java、Maestro），给出按顺序的修复清单
    python3 deeptutor_node.py --doctor --fix    同上，并做安全的自动修复（没有设备在线时重启 adb 服务）
    python3 deeptutor_node.py sample [目录]    写一个最小的示例工程（3 条流程，被测应用是系统「设置」），用来验证整条链路
    python3 deeptutor_node.py push <目录> --name 工程名    把本机写好的 Maestro 流程作为移动端工程的新版本传到平台（用个人访问令牌 DT_TOKEN）

助手（1.3.0）：连手机的电脑不用手工配置——在平台页面点「接入我的电脑」，安装包（或一行命令）会运行
    python3 deeptutor_node.py setup --code 接入码      报到 → 本机确认接入哪个空间 → 登记开机自启 → 在后台启动（--service）
之后的自检、设备、示例执行都在页面上；stop / open / uninstall 是开始菜单里那三项。配置、日志和助手自己装的工具放在
Windows 的 %LOCALAPPDATA%\\DeepTutorNode、其他系统的 ~/.deeptutor-node 下。

设备会话（1.5.0）：平台上有人在网页（之后是对话里）一步一步操作手机时，助手为那台设备常驻一个 Maestro 进程，执行平台发来的读界面、
截图和一小段流程。一个会话只针对一个应用：前台不是它时不读、不截图、不操作；没有任意命令。

设备探测（1.4.0）：页面上点「运行探测」时，助手在一台设备上装好平台自带的靶场应用，量一遍读界面、截图、点击、执行流程的速度
（直接用 adb、每次启动 Maestro、Maestro 常驻模式三种做法），试几种输入中文的办法，把结果交回页面。只操作靶场应用，不调用任何模型。

移动端（1.2.0）：机器上有 adb、maestro，并且连着至少一台已授权的 Android 设备或模拟器时，节点上报 mobile 能力和设备清单。
移动工程的默认入口是节点自带的 Maestro 执行器：逐条运行 mobile/flows 下的脚本，产出统一格式结果、失败截图和设备日志。
可选环境变量：DT_NODE_CAPS（只接这些类型的任务，逗号分隔，如 mobile；不设 = 这台机器能跑的都接）、DT_NODE_WORK（工作目录，默认系统临时目录下的 deeptutor-node）、DT_NODE_POLL（空闲时轮询间隔秒，默认 5）、
DT_NODE_ONCE=1（跑完一个任务或没有任务就退出，测试和一次性容器用）。

工程里的能力声明 zhice.json（放在压缩包根目录或测试目录里，可以没有；没有时按测试类型用默认值）：
    {"entry": "playwright test", "cwd": "e2e", "result": "results/zhice-result.json", "junit": "results/junit.xml"}
入口命令退出后，节点按顺序找结果：result（统一格式）→ 该测试类型的原生结果（Playwright 的 results/results.json）→ junit。
"""
import io
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.5.8"
WIN = os.name == "nt"
SELF = os.path.abspath(__file__)
# 1.3.0「DeepTutor 助手」：装在当前用户名下的常驻程序。HOME 里放它的配置（配对得到的令牌）、日志、自己装的工具。
HOME = os.environ.get("DT_HOME") or (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "DeepTutorNode") if WIN else os.path.join(os.path.expanduser("~"), ".deeptutor-node"))
CONF_FILE = os.path.join(HOME, "node.json")
TOOLS = os.path.join(HOME, "tools")
LOG_FILE = os.path.join(HOME, "logs", "node.log")
SERVICE = "--service" in sys.argv[1:] or os.environ.get("DT_SERVICE") == "1"     # 后台运行：不开窗口，输出写日志文件
# 用 pythonw.exe（无窗口）启动时，子进程要用同目录的 python.exe，否则读不到它的输出
PYEXE = (lambda alt: alt if WIN and os.path.basename(sys.executable).lower() == "pythonw.exe" and os.path.isfile(alt) else sys.executable)(os.path.join(os.path.dirname(sys.executable), "python.exe"))

if WIN and (SERVICE or os.path.basename(sys.executable).lower() == "pythonw.exe"):
    # 没有控制台的进程每启动一个命令行程序（adb、maestro、taskkill…），Windows 都会闪一个黑窗口：统一加上 CREATE_NO_WINDOW
    if SERVICE:
        os.environ["DT_SERVICE"] = "1"   # 传给 maestro-run 子进程
    _RealPopen = subprocess.Popen

    class _QuietPopen(_RealPopen):
        def __init__(self, *a, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | 0x08000000
            super().__init__(*a, **kw)
    subprocess.Popen = _QuietPopen


def load_conf():
    try:
        with open(CONF_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_conf(conf):
    os.makedirs(HOME, exist_ok=True)
    tmp = CONF_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(conf, fh, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o600)        # 里面有节点令牌：只有本人可读（Windows 上用户目录本来就只有本人能进）
    except OSError:
        pass
    os.replace(tmp, CONF_FILE)


def _installer_api():
    """安装包里带的平台地址（和脚本放在一起的 installer.json）。"""
    try:
        with open(os.path.join(os.path.dirname(SELF), "installer.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("api") or "")
    except (OSError, ValueError):
        return ""


def use_private_tools():
    """助手自己装的 Java / adb / Maestro（在 HOME/tools 下，不改系统的 PATH 和 JAVA_HOME）：只对本进程和它启动的子进程生效。"""
    try:
        with open(os.path.join(TOOLS, "tools.json"), encoding="utf-8") as fh:
            found = json.load(fh)
    except (OSError, ValueError):
        return
    parts = os.environ.get("PATH", "").split(os.pathsep)
    java = found.get("java")
    if java and os.path.isdir(java) and java not in parts:
        parts.insert(0, java)       # 装它是因为系统里没有 17 以上的 Java，所以放最前，并接管 JAVA_HOME
        os.environ["JAVA_HOME"] = os.path.dirname(java)
    for key in ("adb", "maestro"):
        d = found.get(key)
        if d and os.path.isdir(d) and d not in parts:
            parts.append(d)         # 系统里已经有的优先：两个版本的 adb 服务会互相打架
    os.environ["PATH"] = os.pathsep.join(parts)


def _registry_env():
    """Windows：直接读注册表里现在的环境变量（系统级 + 当前用户）。
    助手是从安装程序或浏览器启动的，继承的是它们启动那一刻的环境——之后才加进 PATH 的工具（比如刚装的 Maestro）它看不到。"""
    out = {"path": [], "vars": {}}
    try:
        import winreg
        hives = ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment"))
        raw_paths = []
        for root, sub in hives:
            try:
                with winreg.OpenKey(root, sub) as key:
                    for name in ("JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "Path"):
                        try:
                            val = str(winreg.QueryValueEx(key, name)[0])
                        except OSError:
                            continue
                        if name == "Path":
                            raw_paths.append(val)
                        elif val.strip():
                            out["vars"][name] = val.strip()        # 用户级的覆盖系统级的
            except OSError:
                continue
        for name, val in out["vars"].items():      # PATH 里可能写着 %JAVA_HOME%\bin：先把这几个变量补上再展开
            os.environ.setdefault(name, winreg.ExpandEnvironmentStrings(val))
        for val in raw_paths:
            out["path"] += [d.strip().strip('"') for d in winreg.ExpandEnvironmentStrings(val).split(";") if d.strip()]
    except Exception:   # noqa: BLE001  读不到就用继承来的环境
        pass
    return out


def _common_tool_dirs():
    """各工具默认装在哪。后台启动的程序拿不到终端里（.zshrc 等）配置的 PATH，这些位置直接补上。"""
    home = os.path.expanduser("~")
    sdk = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
           os.path.join(os.environ.get("LOCALAPPDATA") or home, "Android", "Sdk") if WIN else os.path.join(home, "Library", "Android", "sdk") if sys.platform == "darwin" else os.path.join(home, "Android", "Sdk")]
    dirs = [os.path.join(home, ".maestro", "bin")] + [os.path.join(d, "platform-tools") for d in sdk if d]
    if os.environ.get("JAVA_HOME"):
        dirs.append(os.path.join(os.environ["JAVA_HOME"], "bin"))
    if not WIN:
        dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/opt/homebrew/opt/openjdk/bin", "/opt/homebrew/opt/openjdk@17/bin"]
    return dirs


def merge_path(dirs):
    """把还不在 PATH 里的目录补到末尾（已有的顺序不动）。返回补上的目录。"""
    norm = (lambda d: os.path.normcase(os.path.normpath(d)))
    parts = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    seen, added = {norm(d) for d in parts}, []
    for d in dirs:
        if d and norm(d) not in seen and os.path.isdir(d):
            seen.add(norm(d))
            parts.append(d)
            added.append(d)
    if added:
        os.environ["PATH"] = os.pathsep.join(parts)
    return added


def refresh_path():
    """以系统里现在的设置为准，把缺的目录补进本进程的 PATH。启动时和每次自检前都做：在系统里配好 PATH 后点「重新检查」就能认出来。"""
    try:
        if WIN:     # maestro 在 Windows 上是 maestro.bat：PATHEXT 里得有 .BAT / .CMD 才找得到
            exts = [e for e in (os.environ.get("PATHEXT") or ".COM;.EXE").split(";") if e]
            os.environ["PATHEXT"] = ";".join(exts + [e for e in (".BAT", ".CMD") if e not in [x.upper() for x in exts]])
        return merge_path((_registry_env()["path"] if WIN else []) + _common_tool_dirs())
    except Exception:   # noqa: BLE001
        return []


CONF = load_conf()
PATH_ADDED = refresh_path() if (SERVICE or CONF.get("token") or CONF.get("pairing")) else []      # 只有作为助手运行时才动 PATH；手工在终端里启动的节点用终端的环境
use_private_tools()
for _stream in (sys.stdout, sys.stderr):
    # 输出被接到文件或管道时（后台运行、被节点当作执行器启动）统一用 UTF-8：
    # 中文 Windows 默认是 GBK，遇到 GBK 里没有的字符（Maestro 输出里的符号）会直接报错退出
    try:
        if _stream is not None and not _stream.isatty():
            _stream.reconfigure(encoding="utf-8", errors="replace")
        elif _stream is not None:
            _stream.reconfigure(errors="replace")      # 终端（Windows 上空设备也算）：编码不动，写不出的字符换成 ? 而不是报错退出
    except Exception:   # noqa: BLE001
        pass


def _load_env_file():
    """deeptutor-node.env：每行 KEY=VALUE。已经在环境变量里的不覆盖。"""
    for d in (os.getcwd(), os.path.dirname(SELF)):
        path = os.path.join(d, "deeptutor-node.env")
        if os.path.isfile(path):
            with open(path, encoding="utf-8-sig") as fh:
                for line in fh:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return path
    return ""


ENV_FILE = _load_env_file()
API = (os.environ.get("DT_API_URL") or CONF.get("api") or _installer_api()).rstrip("/")
TOKEN = os.environ.get("DT_NODE_TOKEN") or CONF.get("token") or ""
ASSIST = not os.environ.get("DT_NODE_TOKEN") and bool(CONF.get("token") or CONF.get("pairing"))    # 通过配对接入的（助手），不是手工配令牌的节点
BUILTIN_ONLY = ASSIST and CONF.get("builtin_only", True) is not False    # 只用内置执行器，不执行工程自定义的入口命令（个人电脑的默认）
WORK = os.environ.get("DT_NODE_WORK") or (os.path.join(HOME, "work") if ASSIST else os.path.join(tempfile.gettempdir(), "deeptutor-node"))
POLL = float(os.environ.get("DT_NODE_POLL", "5"))
BEAT = float(os.environ.get("DT_NODE_BEAT", "0"))        # 心跳间隔（秒）；0 = 按租约自动取，最长 8 秒
ONCE = os.environ.get("DT_NODE_ONCE", "") == "1"
MAX_EVIDENCE_FILE = 10 * 1024 * 1024
MAX_EVIDENCE_RUN = 200 * 1024 * 1024
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_stop = threading.Event()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True, file=sys.stderr if "--json" in sys.argv[1:] else None)     # --json 时标准输出只放结果


# --------------------------------------------------------------------------- 平台接口
def call(method, path, *, body=None, raw=None, query=None, timeout=60, binary=False):
    url = f"{API}/v1{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Authorization": f"Bearer {TOKEN}", "User-Agent": f"deeptutor-node/{VERSION}"}
    data = None
    if raw is not None:
        data, headers["Content-Type"] = raw, "application/octet-stream"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = resp.read()
    return payload if binary else json.loads(payload).get("data")


def call_retry(method, path, tries=5, first=3, note="", **kw):
    """交回结果这类不能丢的请求：网络抖动时重试。first 是第一次重试前等的秒数，之后每次加倍（最多 30 秒）。"""
    for i in range(tries):
        try:
            return call(method, path, **kw)
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise
            err = e
        except (urllib.error.URLError, OSError) as e:
            err = e
        if note:
            log(f"  {note}：第 {i + 1} 次没有成功（{err}），重试")
        time.sleep(min(30, first * 2 ** i))
    raise err


# --------------------------------------------------------------------------- 能力包
def have(cmd):
    return shutil.which(cmd) is not None


def popen(cmd, **kw):
    """启动一个子进程并让它自成一组，超时或取消时能连同它的子进程一起结束。
    Windows 上 maestro、playwright 是 .bat / .cmd，要用查到的完整路径才能启动。"""
    if WIN:
        kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kw["start_new_session"] = True
    return subprocess.Popen([shutil.which(cmd[0]) or cmd[0]] + list(cmd[1:]), **kw)


def kill_tree(proc):
    if proc.poll() is not None:
        return
    try:
        if WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=20)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


_PW_TEST = {}
QUIET = {"creationflags": 0x08000000} if WIN else {}      # Windows 上探测用的短命令不弹黑窗口


def have_playwright_test():
    """PATH 里的 playwright 是不是带测试执行器的那一个（npm 的 @playwright/test）。
    Python 版（pip install playwright）也叫 playwright，但没有 test 命令，拿它接网页任务只会每次都失败。只查一次。"""
    if "ok" not in _PW_TEST:
        ok = False
        if have("playwright"):
            try:
                ok = subprocess.run([shutil.which("playwright") or "playwright", "test", "--help"], capture_output=True, timeout=90, stdin=subprocess.DEVNULL, **QUIET).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        _PW_TEST["ok"] = ok
    return _PW_TEST["ok"]


def capabilities():
    caps = []
    if have("adb") and have("maestro") and any(d["state"] == "online" for d in list_devices()):
        caps.append("mobile")       # 有 Maestro，并且至少连着一台已授权的设备
    if have_playwright_test():
        caps.append("web-ui")
    import importlib.util
    if importlib.util.find_spec("zhice_apitest"):
        caps.append("api")          # 接口测试包（随节点镜像安装）
    if have("k6"):
        caps.append("perf")
    caps.append("other")            # 带 zhice.json 入口声明的任意工程
    only = [c.strip() for c in os.environ.get("DT_NODE_CAPS", "").split(",") if c.strip()]
    return [c for c in caps if c in only] if only else caps     # DT_NODE_CAPS=mobile：这台机器只接移动端任务


def default_pack(kind, root):
    """各测试类型的默认入口。工程里有 zhice.json 时以它为准。"""
    if kind == "web-ui":
        return {"cwd": "e2e" if os.path.isdir(os.path.join(root, "e2e")) else ".", "entry": "playwright test", "native": "playwright", "junit": "results/junit.xml"}
    if kind == "api":
        return {"cwd": "api" if os.path.isdir(os.path.join(root, "api")) else ".", "entry": f"{shlex.quote(PYEXE)} -m zhice_apitest run", "result": "results/zhice-result.json"}
    if kind == "mobile":            # 入口是节点自带的 Maestro 执行器（见文件末尾 maestro_run）
        return {"cwd": "mobile" if os.path.isdir(os.path.join(root, "mobile")) else ".", "entry": "@maestro", "native": "maestro", "result": "results/zhice-result.json"}
    return {"cwd": ".", "entry": "", "result": "results/zhice-result.json", "junit": "results/junit.xml"}


def load_pack(kind, root):
    if BUILTIN_ONLY and kind != "mobile":
        raise RuntimeError("这台电脑设置成了「只用内置执行器」，只执行移动端任务。要在它上面跑别的类型，请在平台的节点设置里放开。")
    pack = default_pack(kind, root)
    for cand in ("zhice.json", os.path.join(pack["cwd"], "zhice.json")):
        path = os.path.join(root, cand)
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    decl = json.load(fh)
                keys = ("cwd",) if BUILTIN_ONLY else ("entry", "cwd", "result", "junit")      # 只用内置执行器时，不理会工程自己声明的入口命令
                pack.update({k: str(v) for k, v in decl.items() if k in keys and isinstance(v, str)})
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"zhice.json 读取失败：{exc}")
            break
    if not pack.get("entry"):
        raise RuntimeError("工程里没有入口声明（zhice.json 的 entry），节点不知道该执行什么命令")
    cwd = os.path.realpath(os.path.join(root, pack["cwd"]))
    if not cwd.startswith(os.path.realpath(root)) or not os.path.isdir(cwd):
        raise RuntimeError(f"zhice.json 的 cwd 不在工程目录里：{pack['cwd']}")
    pack["dir"] = cwd
    return pack


def build_command(pack, selector):
    cmd = [PYEXE, SELF, "maestro-run"] if pack["entry"].strip() == "@maestro" else shlex.split(pack["entry"], posix=not WIN)
    if selector.get("grep"):
        cmd += ["--grep", selector["grep"]]
    cmd += [f for f in selector.get("files") or [] if not f.startswith("-")]
    return cmd


def prepare(kind, pack):
    if kind == "web-ui":
        # 用例 import '@playwright/test'：指向全局安装的那一份，不在节点上 npm install
        try:
            groot = subprocess.run([shutil.which("npm") or "npm", "root", "-g"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, **QUIET).stdout.strip()   # Windows 上是 npm.cmd，要用查到的完整路径
        except (OSError, subprocess.SubprocessError):
            groot = ""
        src = os.path.join(groot, "@playwright", "test") if groot else ""
        if src and os.path.isdir(src):
            os.makedirs(os.path.join(pack["dir"], "node_modules", "@playwright"), exist_ok=True)
            link = os.path.join(pack["dir"], "node_modules", "@playwright", "test")
            if not os.path.lexists(link):
                try:
                    os.symlink(src, link)
                except OSError:
                    if not WIN:
                        raise
                    # Windows 上普通用户通常建不了符号链接：改用目录联接（不需要管理员权限）
                    subprocess.run(["cmd", "/c", "mklink", "/J", link, src], capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=0x08000000)
        for d in ("results", "test-results", "playwright-report"):
            shutil.rmtree(os.path.join(pack["dir"], d), ignore_errors=True)
    os.makedirs(os.path.join(pack["dir"], "results"), exist_ok=True)


def has_desktop():
    """这台机器有没有人能看见的桌面（有头执行的浏览器窗口要开在这上面）。容器、没有显示器的服务器：没有。"""
    if os.environ.get("DT_NODE_DESKTOP") in ("0", "1"):
        return os.environ["DT_NODE_DESKTOP"] == "1"
    if WIN:
        try:
            import ctypes
            sid = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
            return bool(ok) and sid.value != 0          # 0 号会话是系统服务，没有桌面
        except Exception:   # noqa: BLE001
            return False
    if sys.platform == "darwin":
        return not os.environ.get("SSH_CONNECTION")
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


LIVE_CONFIG = "zhice.live.config"
LIVE_CONFIG_BODY = """// DeepTutor App 自动化执行节点在执行时生成：在工程自己的配置外面套一层，工程文件不改。
// 1) 加上逐条输出（list），执行页据此显示每一条的通过 / 失败；2) 要看实时画面时，让浏览器边跑边出画面帧。
import base from './%(base)s';
const b = (base && base.default) || base;
const rep = Array.isArray(b.reporter) ? b.reporter : (b.reporter ? [[b.reporter]] : []);
const live = process.env.DT_LIVE_SCREEN === '1';
const withTrace = (use) => {
  const t = use && use.trace;
  const old = t && typeof t === 'object' ? t : {};
  return { ...(use || {}), trace: { snapshots: true, sources: false, ...old, mode: 'retain-on-failure', screenshots: true } };
};
export default {
  ...b,
  reporter: [...rep.filter((r) => !['list', 'line', 'dot'].includes(Array.isArray(r) ? r[0] : r)), ['list']],
  ...(live ? { use: withTrace(b.use), projects: Array.isArray(b.projects) ? b.projects.map((p) => (p.use && p.use.trace !== undefined ? { ...p, use: withTrace(p.use) } : p)) : b.projects } : {}),
};
"""


def playwright_live(pack, cmd, options, env):
    """网页（Playwright）执行前的准备（1.5.7）。返回 (命令, 说明列表, 画面帧是否可用)。

    - 逐条结果：在工程配置外套一层配置，加上 list 输出。套不上（工程没有配置文件、入口自己指定了 --config、配置加载失败）就按原样执行。
    - 实时画面（options.live_screen）：同一层配置里把 trace 改成「失败时保留、带画面帧」，节点从帧文件里取最新的一张上传。
    - 有头（options.headed）：只在有桌面的机器上加 --headed；没有桌面就按无头执行，并在日志里说明。"""
    notes, frames = [], False
    if not cmd or os.path.basename(cmd[0]).split(".")[0] != "playwright" or "test" not in cmd[1:2]:
        return cmd, notes, frames
    head, tail = cmd[:2], cmd[2:]
    extra = []
    if options.get("headed"):
        if has_desktop():
            extra.append("--headed")
            notes.append("有头执行：浏览器窗口会在这台电脑上打开")
        else:
            notes.append("这台节点没有桌面，有头执行无从显示，按无头执行")
    base = next((f for f in ("playwright.config.ts", "playwright.config.mts", "playwright.config.js", "playwright.config.mjs", "playwright.config.cjs")
                 if os.path.isfile(os.path.join(pack["dir"], f))), "")
    if base and not any(a in ("-c", "--config") or a.startswith("--config=") for a in tail):
        ext = ".ts" if base.endswith((".ts", ".mts")) else ".mjs" if base.endswith(".mjs") else ".js"
        name = LIVE_CONFIG + ext
        path = os.path.join(pack["dir"], name)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(LIVE_CONFIG_BODY % {"base": base if ext != ".ts" else base.rsplit(".", 1)[0]})
            # 先让 Playwright 用这层配置列一遍用例：配置能加载才用它，不能就退回工程原来的配置，不因为它让执行失败
            r = subprocess.run([shutil.which(head[0]) or head[0], "test", "--list", "--config", name], cwd=pack["dir"], env=env, capture_output=True, timeout=120, stdin=subprocess.DEVNULL, **QUIET)
            if r.returncode == 0:
                extra += ["--config", name]
                if options.get("live_screen"):
                    env["DT_LIVE_SCREEN"] = "1"
                    frames = True
            else:
                os.remove(path)
                notes.append("逐条进度没有套上（工程的配置按这种方式加载不了），按工程原来的配置执行；结果不受影响")
        except (OSError, subprocess.SubprocessError) as exc:
            notes.append(f"逐条进度没有套上（{exc}），按工程原来的配置执行；结果不受影响")
    if options.get("live_screen") and not frames:
        notes.append("这次执行看不了实时画面（没有套上节点的配置）")
    return head + extra + tail, notes, frames


def newest_frame(pack_dir, keep=""):
    """Playwright 边跑边写的画面帧里最新的一张：(路径, 页面标识)。keep 是上一次看的那个页面，它 3 秒内还在出帧就继续看它
    （并行跑两条时画面不来回跳）。帧在 <输出目录>/.playwright-artifacts-*/traces/screencast/ 下，一条用例结束时被清掉。"""
    import glob
    best, mine, now_ = None, None, time.time()
    for f in glob.glob(os.path.join(glob.escape(pack_dir), "*", ".playwright-artifacts-*", "traces", "screencast", "*.jpeg")):
        try:
            mt = os.path.getmtime(f)
        except OSError:
            continue
        page = os.path.basename(f).rsplit("-", 1)[0]
        if best is None or mt > best[0]:
            best = (mt, f, page)
        if keep and page == keep and (mine is None or mt > mine[0]):
            mine = (mt, f, page)
    pick = mine if mine and now_ - mine[0] < 3 else best
    return (pick[1], pick[2]) if pick else ("", "")


# --------------------------------------------------------------------------- 结果适配
def clean(text, limit=6000):
    return ANSI.sub("", str(text or "")).replace("\r", "")[:limit]


PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\]\s*(.*)$", re.M)
DONE_RE = re.compile(r"^\s+(通过|重试后通过|失败)，(\d+) 秒\s*$")
DEVICE_RE = re.compile(r"^设备：.*?（([^，）]+)，Android", re.M)
# Playwright 的 list 输出（1.5.7 起网页执行套上这种输出）：「  ✓  3 [chromium] › a.spec.ts:3:5 › 标题 (1.2s)」；Windows 上是 ok / x
PW_TOTAL_RE = re.compile(r"^Running (\d+) tests? using \d+ workers?", re.M)
PW_LINE_RE = re.compile(r"^\s{2}(✓|✘|×|-|ok|x)\s+(\d+)\s+(.+?)(?:\s+\(retry #(\d+)\))?(?:\s+\(([\d.]+)(ms|s|m)\))?\s*$")


def playwright_progress(text):
    """从 Playwright 的 list 输出里认出「共几条、跑完了哪几条」。认不出返回 None。
    一条用例失败后重试：先记失败，重试通过了改成「重试后通过」；跳过的不算进通过 / 失败，只算进度。"""
    m = PW_TOTAL_RE.search(text)
    if not m:
        return None
    seen, order, skipped = {}, [], set()
    for line in text.splitlines():
        m2 = PW_LINE_RE.match(line)
        if not m2:
            continue
        mark, _, rest, retry, num, unit = m2.groups()
        title = rest.split(" › ")[-1].strip()[:200]
        key = rest.strip()
        if mark == "-":
            skipped.add(key)
            continue
        sec = int(float(num or 0) * {"ms": 0.001, "s": 1, "m": 60}.get(unit or "s", 1))
        ok = mark in ("✓", "ok")
        if key not in seen:
            order.append(key)
        seen[key] = {"title": title, "status": ("flaky" if retry else "passed") if ok else "failed", "sec": sec}
    return {"started": min(len(order) + len(skipped) + 1, int(m.group(1))),      # 「正在执行第几条」= 跑完的条数 + 1
             "planned": int(m.group(1)), "current": "", "done": [seen[k] for k in order][-200:]}


def live_progress(logf):
    """执行过程中随心跳上报的内容：日志末尾，以及能认出来时的「第几条 / 共几条」和已经跑完的那几条。

    进度只认行式输出的 `[3/16] … › 用例标题`（Playwright 和移动端执行器都这样写）；别的工具或输出格式认不出来就只报日志，不猜。
    「跑完的那几条」只认移动端执行器在每条流程后面写的「  通过，12 秒」「  失败，30 秒」。"""
    try:
        with open(logf, "rb") as fh:
            fh.seek(max(0, os.path.getsize(logf) - 200000))
            text = clean(fh.read().decode("utf-8", "replace"), 200000)
    except OSError:
        return {}
    tail = text[-4000:]
    body = {"log_tail": tail} if tail.strip() else {}
    found = PROGRESS_RE.findall(text)
    web = None if found else playwright_progress(text)
    if web:
        body["progress"] = web
    elif found:
        started, planned, rest = found[-1]
        body["progress"] = {"started": int(started), "planned": int(planned), "current": rest.split(" › ")[-1].strip()[:300]}
        done, cur = [], ""
        for line in text.splitlines():
            m = PROGRESS_RE.match(line)
            if m:
                cur = m.group(3).split(" › ")[-1].strip()[:200]
                continue
            m = DONE_RE.match(line)
            if m and cur:
                done.append({"title": cur, "status": {"通过": "passed", "重试后通过": "flaky"}.get(m.group(1), "failed"), "sec": int(m.group(2))})
                cur = ""
        if done:
            body["progress"]["done"] = done[-200:]
    return body


def adapt_playwright(path, base_dir):
    """Playwright 的 JSON 报告 → 统一格式。"""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    results = []

    def walk(suite, parents):
        title = suite.get("title") or ""
        titles = parents + ([title] if title and title != suite.get("file") else [])
        for spec in suite.get("specs") or []:
            for test in spec.get("tests") or []:
                if test.get("projectName") == "setup":
                    continue
                runs = test.get("results") or []
                last = runs[-1] if runs else {}
                outcome = test.get("status")
                status = {"expected": "skipped" if last.get("status") == "skipped" else "passed", "flaky": "flaky", "skipped": "skipped"}.get(outcome, "failed")
                failing = next((r for r in runs if r.get("status") not in ("passed", "skipped")), None)
                err = ((failing or {}).get("error") or {}) if status in ("failed", "flaky") else {}
                loc = err.get("location") or {}
                evidence = []
                for r in runs:
                    for att in r.get("attachments") or []:
                        p = att.get("path")
                        if p and os.path.isfile(p) and status in ("failed", "flaky"):
                            kind = "screenshot" if (att.get("contentType") or "").startswith("image/") else "trace" if att.get("name") == "trace" else "file"
                            evidence.append({"kind": kind, "name": os.path.basename(p), "path": os.path.relpath(p, base_dir)})
                results.append({"title": spec.get("title") or "", "file": spec.get("file") or suite.get("file") or "", "suite": " › ".join(titles), "status": status,
                                "duration_ms": int(sum(r.get("duration", 0) for r in runs)), "retries": max(0, len(runs) - 1),
                                "error": {"message": clean(err.get("message") or (err.get("stack") or "")),
                                          "location": f"{os.path.relpath(loc['file'], base_dir)}:{loc.get('line')}" if loc.get("file") else ""},
                                "evidence": evidence[:4]})
        for child in suite.get("suites") or []:
            walk(child, titles)
    for suite in data.get("suites") or []:
        walk(suite, [])
    stats = data.get("stats") or {}
    ver = (data.get("config") or {}).get("version") or ""
    global_errors = [clean(e.get("message"), 800) for e in (data.get("errors") or [])]
    return {"schema": "zhice.result/v1", "kind": "web-ui", "tool": {"name": "playwright", "version": ver}, "started_at": stats.get("startTime", ""),
            "duration_ms": int(stats.get("duration", 0)), "results": results}, global_errors


def collect(kind, pack):
    """按顺序找结果文件，返回 (统一格式结果, 提示信息)。"""
    d = pack["dir"]
    std = os.path.join(d, pack.get("result") or "results/zhice-result.json")
    if os.path.isfile(std):
        with open(std, encoding="utf-8") as fh:
            return json.load(fh), ""
    if pack.get("native") == "playwright" or kind == "web-ui":
        native = os.path.join(d, "results", "results.json")
        if os.path.isfile(native) and os.path.getsize(native) > 0:
            doc, errs = adapt_playwright(native, d)
            return doc, "\n".join(errs)
    junit = os.path.join(d, pack.get("junit") or "results/junit.xml")
    if os.path.isfile(junit):
        with open(junit, encoding="utf-8") as fh:
            return {"junit": fh.read()}, ""
    return None, ""


def junit_to_doc(xml_text, kind):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_text)
    out = []
    for suite in ([root] if root.tag == "testsuite" else root.iter("testsuite")):
        for tc in suite.findall("testcase"):
            failure = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
            status = "skipped" if tc.find("skipped") is not None else "failed" if failure is not None else "passed"
            msg = ((failure.get("message") or "") + "\n" + (failure.text or "")).strip() if failure is not None else ""
            out.append({"title": tc.get("name") or "", "file": tc.get("file") or tc.get("classname") or "", "suite": suite.get("name") or "", "status": status,
                        "duration_ms": int(float(tc.get("time") or 0) * 1000), "error": {"message": clean(msg)}})
    return {"schema": "zhice.result/v1", "kind": kind, "tool": {"name": "junit"}, "results": out}


# --------------------------------------------------------------------------- 执行一个任务
def safe_extract(blob, dest):
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar.getmembers():
            name = m.name.replace("\\", "/")
            if not m.isfile() or name.startswith("/") or ".." in name.split("/"):
                continue
            target = os.path.join(dest, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(tar.extractfile(m).read())
            if name.endswith(".sh"):
                os.chmod(target, 0o755)


def execute(run):
    rid = run["id"]
    root = os.path.join(WORK, rid)
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    state = {"cancel": False, "proc": None, "watch_until": 0.0}
    done = threading.Event()

    def beat():
        # 手机上的执行 3 秒一次：执行页上的进度、日志和「要不要传画面」都靠这个心跳，间隔短一点看着才是实时的
        while not done.wait(BEAT or (3 if run.get("kind") in ("mobile", "web-ui") else min(8, max(5, run.get("lease_sec", 120) / 4)))):
            try:
                r = call("POST", f"/node/runs/{rid}/heartbeat", body=live_progress(os.path.join(root, "run.log")), timeout=20)
                if r and r.get("screen"):
                    state["watch_until"] = time.time() + 20       # 有人开着执行页在看：开始（或继续）传设备画面
                if r and r.get("cancel"):
                    state["cancel"] = True
                    p = state["proc"]
                    if p and p.poll() is None:
                        kill_tree(p)
            except Exception as exc:   # noqa: BLE001  下个周期再试；租约过期后平台会重新排队
                log("  心跳失败：", exc)
    threading.Thread(target=beat, daemon=True).start()

    def watch_screen():
        """执行页上的实时画面（1.5.6）：只在平台说「有人在看」时才截，截一张传一张，只留最新的；没人看就停，不占手机和网络。
        用 adb 截图，和 Maestro 各走各的通道，不打断正在跑的流程。"""
        serial, warned = (run.get("device") or {}).get("serial") or "", False
        while not done.wait(1.0):
            if time.time() > state["watch_until"]:
                continue
            if not serial:                  # 平台没有指定设备时，执行器自己挑了一台，写在日志第一行
                try:
                    with open(os.path.join(root, "run.log"), encoding="utf-8", errors="replace") as fh:
                        m = DEVICE_RE.search(fh.read(4000))
                    serial = m.group(1) if m else ""
                except OSError:
                    pass
                if not serial:
                    continue
            t0 = time.time()
            try:
                r = subprocess.run([shutil.which("adb") or "adb", "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
                if r.returncode == 0 and r.stdout[:4] == b"\x89PNG":
                    got = call("POST", f"/node/runs/{rid}/screen", raw=r.stdout, timeout=30)
                    state["watch_until"] = time.time() + 20 if (got or {}).get("screen") else 0.0
            except Exception as exc:   # noqa: BLE001  画面传不上去不影响执行
                if not warned:
                    log("  实时画面：", exc)
                    warned = True
            done.wait(max(0.0, 1.2 - (time.time() - t0)))
    def watch_page():
        """网页执行的实时画面（1.5.7）：浏览器（无头也一样）边跑边出画面帧，这里只在有人看的时候把最新的一帧传上去。"""
        page, sent, warned = "", "", False
        while not done.wait(0.7):
            if time.time() > state["watch_until"] or not state.get("frames"):
                continue
            try:
                path, page = newest_frame(state["frames"], page)
                if not path or path == sent:
                    continue
                with open(path, "rb") as fh:
                    raw = fh.read()
                if raw[:2] != b"\xff\xd8" or raw[-2:] != b"\xff\xd9":      # 还没写完，下一轮再取
                    continue
                got = call("POST", f"/node/runs/{rid}/screen", raw=raw, timeout=30)
                sent = path
                state["watch_until"] = time.time() + 20 if (got or {}).get("screen") else 0.0
            except Exception as exc:   # noqa: BLE001  画面传不上去不影响执行
                if not warned:
                    log("  实时画面：", exc)
                    warned = True
    options = run.get("options") if isinstance(run.get("options"), dict) else {}
    if run.get("kind") == "mobile":
        threading.Thread(target=watch_screen, daemon=True).start()
    elif run.get("kind") == "web-ui" and options.get("live_screen"):
        threading.Thread(target=watch_page, daemon=True).start()
    log_tail, error, doc, status, evidence = "", "", None, "", {}
    try:
        safe_extract(call("GET", f"/node/runs/{rid}/archive", binary=True, timeout=300), root)
        pack = load_pack(run["kind"], root)
        prepare(run["kind"], pack)
        cmd = build_command(pack, run.get("selector") or {})
        env = {**os.environ, **{k: str(v) for k, v in (run.get("env") or {}).items()}, "CI": "1", "DT_RUN_ID": rid, "DT_RESULT_FILE": os.path.join(pack["dir"], pack.get("result") or "results/zhice-result.json")}
        env.pop("DT_NODE_TOKEN", None)                    # 测试脚本拿不到节点令牌
        if run.get("base_url"):
            env["BASE_URL"] = run["base_url"]
        # 这次执行带来的变量名（Maestro 执行器据此把它们作为参数传给脚本）；平台指定了设备时带上序列号
        env["DT_ENV_KEYS"] = ",".join(list((run.get("env") or {}).keys()) + (["BASE_URL"] if run.get("base_url") else []))
        if (run.get("device") or {}).get("serial"):
            env["DT_DEVICE_SERIAL"] = run["device"]["serial"]
        if run["kind"] == "web-ui":
            cmd, notes, frames = playwright_live(pack, cmd, options, env)
            for note in notes:
                log("  " + note)
            if frames:
                state["frames"] = pack["dir"]
        log(f"  执行：{' '.join(cmd)}（目录 {os.path.relpath(pack['dir'], root)}）")
        logf = os.path.join(root, "run.log")
        t0 = time.time()
        with open(logf, "wb") as out:
            try:
                proc = popen(cmd, cwd=pack["dir"], env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            except OSError as exc:
                raise RuntimeError(f"入口命令无法启动：{exc}")
            state["proc"] = proc
            try:
                code = proc.wait(timeout=run.get("timeout_sec", 2400))
            except subprocess.TimeoutExpired:
                kill_tree(proc)
                proc.wait()
                code, error = -9, f"执行超过 {run.get('timeout_sec', 2400)} 秒被中止，结果可能不完整"
        with open(logf, "rb") as fh:
            fh.seek(max(0, os.path.getsize(logf) - 16000))
            log_tail = clean(fh.read().decode("utf-8", "replace"), 16000)
        log(f"  命令退出码 {code}，用时 {int(time.time() - t0)} 秒")
        if state["cancel"]:
            status = "canceled"
        doc, hint = collect(run["kind"], pack)
        if doc and "junit" in doc:
            doc = junit_to_doc(doc["junit"], run["kind"])
        if doc is None:
            # 接口测试执行器以退出码 2 中止时，最后一行就是原因（缺少变量、套件读不出来…），直接显示出来
            last = next((ln.strip() for ln in reversed(log_tail.splitlines()) if ln.strip()), "")
            why = last[:600] if code == 2 and ("zhice_apitest" in str(pack.get("entry") or "") or pack.get("native") == "maestro") and last else ""
            status, error = status or "error", error or why or "入口命令没有产出结果文件（脚本编译错误、配置错误，或命令本身失败）。见日志。"
        elif hint and not doc.get("results"):
            status, error = status or "error", error or hint[:1500]
        # 执行器给出的提示（例如「有 3 条用例因为缺少凭据没有执行」）：执行照常算通过或失败，提示显示在这次执行的顶部
        if doc and isinstance(doc.get("notice"), str) and doc["notice"].strip() and not error:
            error = doc["notice"].strip()[:1500]
        # 上传证据
        total = 0
        for r in (doc or {}).get("results") or []:
            for ev in r.get("evidence") or []:
                p = os.path.realpath(os.path.join(pack["dir"], ev.get("path") or ""))
                if not p.startswith(os.path.realpath(root)) or not os.path.isfile(p) or ev["path"] in evidence:
                    continue
                size = os.path.getsize(p)
                if size > MAX_EVIDENCE_FILE or total + size > MAX_EVIDENCE_RUN:
                    continue
                with open(p, "rb") as fh:
                    try:
                        evidence[ev["path"]] = call_retry("POST", f"/node/runs/{rid}/evidence", raw=fh.read(), query={"name": ev.get("name") or os.path.basename(p)}, timeout=120, tries=3)
                        total += size
                    except Exception as exc:   # noqa: BLE001  证据传不上去不影响结果
                        log("  证据上传失败：", ev["path"], exc)
    except Exception as exc:   # noqa: BLE001
        status, error = "error", f"{exc}"[:1500]
        log("  执行出错：", exc)
    finally:
        done.set()
    try:
        res = call_retry("POST", f"/node/runs/{rid}/complete", timeout=120,
                         body={"result": doc or {"results": []}, "evidence": {k: {"key": v["key"], "size": v["size"]} for k, v in evidence.items()},
                               "status": status, "error": error, "log_tail": log_tail})
        log(f"  已交回结果：{(res or {}).get('status')}")
    except Exception as exc:   # noqa: BLE001
        log("  交回结果失败（平台会在租约过期后重新排队）：", exc)
    shutil.rmtree(root, ignore_errors=True)


# --------------------------------------------------------------------------- 移动端：设备
# 国内这些品牌的系统在开发者选项里另有开关（「USB 调试（安全设置）」「USB 安装」等），不打开时模拟点击或装驱动会被系统拒绝
STRICT_BRANDS = ("xiaomi", "redmi", "poco", "vivo", "iqoo", "oppo", "realme", "oneplus")
_dev_cache = {"at": 0.0, "list": [], "props": {}}


def adb(*args, serial="", timeout=20):
    """执行一条 adb 命令，返回 (退出码, 输出)。adb 不在或卡住时退出码是 -1。"""
    cmd = [shutil.which("adb") or "adb"] + (["-s", serial] if serial else []) + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        out = (r.stdout + r.stderr).decode("utf-8", "replace").replace("\r", "")
        m = re.search(r"adb server version \((\d+)\) doesn't match this client \((\d+)\)", out)
        if m:       # 这台电脑上还有另一个版本的 adb 在用：两边会轮流把对方的服务关掉，设备时有时无
            if time.time() - _adb_clash["at"] > 600:
                log(f"发现另一个版本的 adb 在运行（它是 {m.group(1)}，助手用的是 {m.group(2)}）：", cmd[0])
            _adb_clash.update(at=time.time(), server=m.group(1), client=m.group(2))
        return r.returncode, out
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


_adb_clash = {"at": 0.0, "server": "", "client": ""}


def device_props(serial):
    """设备的固定信息（品牌、型号、系统版本、分辨率）。同一台设备只查一次。"""
    if serial in _dev_cache["props"]:
        return _dev_cache["props"][serial]
    code, out = adb("shell", "getprop", serial=serial)
    kv = dict(re.findall(r"^\[([^\]]+)\]: \[([^\]]*)\]", out, re.M)) if code == 0 else {}
    code2, size = adb("shell", "wm", "size", serial=serial, timeout=10)
    m = re.search(r"(\d{3,5})x(\d{3,5})", size if code2 == 0 else "")
    props = {"brand": (kv.get("ro.product.brand") or kv.get("ro.product.manufacturer") or "")[:40], "model": (kv.get("ro.product.model") or "")[:60],
             "os_version": (kv.get("ro.build.version.release") or "")[:20], "sdk": (kv.get("ro.build.version.sdk") or "")[:6],
             "screen": f"{m.group(1)}x{m.group(2)}" if m else "", "emulator": serial.startswith("emulator-") or kv.get("ro.kernel.qemu") == "1" or kv.get("ro.boot.qemu") == "1"}
    if kv:
        _dev_cache["props"][serial] = props
    return props


def list_devices(fresh=False):
    """这台机器上 adb 看得到的设备。state：online（可用）/ unauthorized（手机上还没点允许）/ offline。结果缓存 20 秒。"""
    if not have("adb"):
        return []
    if not fresh and time.time() - _dev_cache["at"] < 20:
        return _dev_cache["list"]
    code, out = adb("devices", "-l", timeout=15)
    found = []
    for line in out.splitlines() if code == 0 else []:
        m = re.match(r"^(\S+)\s+(device|unauthorized|offline|no permissions|authorizing|connecting)\b(.*)$", line.strip())
        if not m or line.startswith("List of"):
            continue
        serial, raw = m.group(1), m.group(2)
        d = {"serial": serial[:80], "platform": "android", "state": "online" if raw == "device" else "unauthorized" if raw in ("unauthorized", "authorizing") else "offline"}
        if d["state"] == "online":
            d.update(device_props(serial))
        else:
            d["emulator"] = serial.startswith("emulator-")
        found.append(d)
    _dev_cache.update(at=time.time(), list=found[:20])
    return _dev_cache["list"]


_VERSIONS = {}


def tool_version(cmd, *args):
    path = shutil.which(cmd) or cmd
    key = (path, args, os.environ.get("JAVA_HOME", ""))
    hit = _VERSIONS.get(key)
    if hit and hit[0] > time.time() - 600:
        return hit[1]
    try:
        r = subprocess.run([path] + list(args or ["--version"]), capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    text = clean((r.stdout + r.stderr).decode("utf-8", "replace"))
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", text)
    out = m.group(1) if m else text.strip().splitlines()[-1][:40] if text.strip() else ""
    if out:
        _VERSIONS[key] = (time.time(), out)
    return out


def java_major():
    """系统（或助手自己装的）Java 的主版本号；没有就是空串。"""
    if not have("java"):
        return ""
    key = ("java-major", shutil.which("java"))
    hit = _VERSIONS.get(key)
    if hit and hit[0] > time.time() - 600:
        return hit[1]
    try:
        r = subprocess.run([shutil.which("java"), "-version"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        m = re.search(r'version "(\d+)(?:\.(\d+))?', (r.stdout + r.stderr).decode("utf-8", "replace"))
        jv = (m.group(2) if m and m.group(1) == "1" else m.group(1)) if m else ""
    except (OSError, subprocess.SubprocessError):
        jv = ""
    if jv:
        _VERSIONS[key] = (time.time(), jv)
    return jv


# --------------------------------------------------------------------------- 移动端：Maestro 执行器
# 以 `python3 deeptutor_node.py maestro-run [--grep 表达式] [脚本…]` 运行，当前目录是工程的 mobile/（或工程根目录）。
#
# 一条流程（flow）= 一条用例，逐条运行：这样每条用例的截图、日志归属明确，执行页能看到「第几条 / 共几条」，取消也能及时停下。
# 回归执行不调用任何模型：脚本里写的是控件定位，Maestro 照着执行。
#
# 约定（都可以不写，写了就生效）：
#   flows/            放流程脚本；名字以 _ 开头的、放在 subflows/ common/ 里的是给别的流程引用的，不单独执行
#   app.json          {"appId": "com.example.app", "apk": "安装包的地址或节点上的路径", "sha256": "校验值"}；给了 apk 就在执行前安装
#   流程标题带用例编号（name: TC-001 登录成功，或文件名 TC-001-login.yaml）时，结果会对到用例台账
#
# 退出码：0 全部通过，1 有用例失败，2 没法执行（最后一行输出就是原因）。
FLOW_SKIP_DIRS = ("subflows", "common", "shared", "scripts", "results", "node_modules")
MAESTRO_FLOW_TIMEOUT = int(os.environ.get("DT_MAESTRO_FLOW_TIMEOUT", "600"))


def _abort(msg):
    print(msg, flush=True)
    return 2


def find_flows(root, wanted, grep):
    flows = []
    if wanted:
        for w in wanted:
            p = os.path.realpath(os.path.join(root, w))
            if not p.startswith(os.path.realpath(root)):
                continue
            if os.path.isdir(p):
                flows += sorted(os.path.join(p, f) for f in os.listdir(p) if f.endswith((".yaml", ".yml")) and not f.startswith("_") and f != "config.yaml")
            elif os.path.isfile(p):
                flows.append(p)
    else:
        base = os.path.join(root, "flows") if os.path.isdir(os.path.join(root, "flows")) else root
        for cur, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in FLOW_SKIP_DIRS and not d.startswith((".", "_")))
            flows += [os.path.join(cur, f) for f in sorted(files) if f.endswith((".yaml", ".yml")) and not f.startswith("_") and f not in ("config.yaml", "config.yml")]
    out = []
    for f in flows:
        meta = flow_meta(f, root)
        if meta and (not grep or re.search(grep, meta["title"]) or re.search(grep, meta["file"])):
            out.append(meta)
    return out


def flow_meta(path, root):
    """读流程文件头（--- 之前的部分）里的 appId 和 name。没有 --- 分隔的不是流程文件，跳过。"""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read(20000)
    except (OSError, UnicodeDecodeError):
        return None
    if not re.search(r"^---\s*$", text, re.M):
        return None
    head = re.split(r"^---\s*$", text, maxsplit=1, flags=re.M)[0]
    pick = lambda k: (re.search(rf"^{k}:\s*[\"']?(.+?)[\"']?\s*$", head, re.M) or [None, ""])[1].strip()
    rel = os.path.relpath(path, root).replace("\\", "/")
    stem = os.path.splitext(os.path.basename(path))[0]
    name = pick("name")
    # 标题里要带上用例编号：name 里有就用 name，否则把文件名放前面（TC-001-login → 能对上台账）
    title = name if name and re.search(r"\b[A-Z]{2,6}-\d{1,6}\b", name) else f"{stem} {name}".strip() if name else stem
    return {"path": path, "file": rel, "title": title, "app_id": pick("appId")}


def maestro_options():
    """当前这版 Maestro 认哪些输出参数（不同版本不一样，传了不认的参数会直接报错）。"""
    try:
        r = subprocess.run([shutil.which("maestro") or "maestro", "test", "--help"], capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        text = ""
    return {o for o in ("--test-output-dir", "--debug-output", "--flatten-debug-output") if o in text}


def install_app(serial, spec, workdir):
    """按 app.json / APP_APK 安装被测应用。返回 (错误信息, 说明)。安装包不经过平台：节点自己去下载或读本地路径。"""
    src = spec.get("apk") or ""
    if not src:
        return "", ""
    local = src
    if re.match(r"^https?://", src):
        local = os.path.join(workdir, "app-under-test.apk")
        try:
            req = urllib.request.Request(src, headers={"User-Agent": f"deeptutor-node/{VERSION}"})
            with urllib.request.urlopen(req, timeout=300) as resp, open(local, "wb") as fh:
                shutil.copyfileobj(resp, fh, 1 << 20)
        except (urllib.error.URLError, OSError) as exc:
            return f"安装包下载失败：{exc}", ""
    elif not os.path.isabs(local):
        local = os.path.join(os.getcwd(), local)
    if not os.path.isfile(local):
        return f"找不到安装包：{src}", ""
    import hashlib
    h = hashlib.sha256()
    with open(local, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    want = (spec.get("sha256") or "").strip().lower()
    if want and want != h.hexdigest():
        return f"安装包校验值不一致：期望 {want[:16]}…，实际 {h.hexdigest()[:16]}…（文件可能被换过或没下载完整）", ""
    code, out = adb("install", "-r", "-g", local, serial=serial, timeout=300)
    if code != 0 or "Success" not in out:
        tip = "（小米 / vivo / OPPO 等机型要在开发者选项里打开「USB 安装」，并在手机上点允许）" if "INSTALL_FAILED_USER_RESTRICTED" in out else ""
        return f"安装失败：{clean(out, 400).strip().splitlines()[-1] if out.strip() else code}{tip}", ""
    return "", f"已安装 {os.path.basename(src.split('?')[0])}（sha256 {h.hexdigest()[:12]}…，{os.path.getsize(local) // 1024} KB）"


def app_version(serial, app_id):
    if not app_id or not re.match(r"^[\w.]+$", app_id):
        return ""
    code, out = adb("shell", "dumpsys", "package", app_id, serial=serial, timeout=20)
    m = re.search(r"versionName=(\S+)", out) if code == 0 else None
    return m.group(1)[:40] if m else ""


def _step_hint(detail, depth=0):
    """一步操作的对象：点的是哪段文字、断言在等什么。Maestro 把它放在 selector 或 condition.visible / notVisible 里。"""
    if not isinstance(detail, dict) or depth > 3:
        return ""
    for key in ("textRegex", "idRegex", "text", "appId", "url", "path"):
        if isinstance(detail.get(key), str) and detail[key]:
            return detail[key]
    for key in ("selector", "condition", "visible", "notVisible", "element"):
        hint = _step_hint(detail.get(key), depth + 1)
        if hint:
            return ("不应出现：" if key == "notVisible" else "") + hint
    return ""


def read_steps(outdir):
    """从 Maestro 的 commands*.json 里取每一步的命令、状态和用时。格式随版本有变化，读不出来就返回空。"""
    steps = []
    for cur, _dirs, files in os.walk(outdir):
        for f in sorted(files):
            if not (f.startswith("commands") and f.endswith(".json")):
                continue
            try:
                with open(os.path.join(cur, f), encoding="utf-8") as fh:
                    items = json.load(fh)
            except (OSError, ValueError):
                continue
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict):
                    continue
                meta = it.get("metadata") if isinstance(it.get("metadata"), dict) else it
                cmd = it.get("command")
                if isinstance(cmd, dict) and len(cmd) == 1:        # {"tapOnElement": {...}} → tapOnElement
                    name, detail = next(iter(cmd.items()))
                    name, detail = name.replace("Command", ""), _step_hint(detail)
                    if name in ("defineVariables", "applyConfiguration"):     # Maestro 每条流程开头自己加的准备步骤，不是脚本里写的
                        continue
                else:
                    name, detail = str(cmd if isinstance(cmd, str) else it.get("description") or ""), ""
                err, state = meta.get("error"), str(meta.get("status") or "").upper()
                # 和接口测试的逐步记录用同一组字段（name / detail / ok / ms），执行页用同一块界面显示
                steps.append({"name": clean(name, 60), "detail": clean(detail, 200), "ok": state not in ("FAILED", "ERROR"), "ms": int(meta.get("duration") or 0),
                              **({"skipped": True} if state in ("SKIPPED", "PENDING") else {}),
                              **({"error": clean(err.get("message") if isinstance(err, dict) else err, 500)} if err else {})})
    return steps[:300]


def maestro_run(argv):
    grep, wanted = "", []
    it = iter(argv)
    for a in it:
        if a == "--grep":
            grep = next(it, "")
        elif not a.startswith("-"):
            wanted.append(a)
    root = os.getcwd()
    result_file = os.environ.get("DT_RESULT_FILE") or os.path.join(root, "results", "zhice-result.json")
    outroot = os.path.join(root, "results")
    os.makedirs(outroot, exist_ok=True)
    if not have("adb") or not have("maestro"):
        return _abort("这台节点上没有 " + ("adb" if not have("adb") else "Maestro") + "，不能执行移动端用例。在节点机器上运行 deeptutor_node.py --doctor 查看怎么装。")
    # ---- 选设备：平台指定了就用指定的；没指定且只有一台在线就用它
    devices = list_devices(fresh=True)
    online = [d for d in devices if d["state"] == "online"]
    serial = os.environ.get("DT_DEVICE_SERIAL", "")
    if serial and serial not in [d["serial"] for d in online]:
        state = next((d["state"] for d in devices if d["serial"] == serial), "")
        return _abort(f"指定的设备 {serial} " + ("在手机上还没有允许 USB 调试" if state == "unauthorized" else "当前不在线（数据线松了、模拟器没开，或者换了 USB 口）"))
    if not serial:
        if not online:
            return _abort("没有可用的设备：" + ("手机上还没有点「允许 USB 调试」" if any(d["state"] == "unauthorized" for d in devices) else "没有连接手机，也没有开着的模拟器"))
        serial = online[0]["serial"]
        if len(online) > 1:
            print(f"这台机器连着 {len(online)} 台设备，没有指定用哪一台，使用第一台 {serial}。要固定设备，在计划里选择设备。", flush=True)
    dev = next(d for d in online if d["serial"] == serial)
    print(f"设备：{dev.get('brand', '')} {dev.get('model', '')}（{serial}，Android {dev.get('os_version', '?')}，{dev.get('screen', '')}{'，模拟器' if dev.get('emulator') else ''}）", flush=True)
    # ---- 流程
    flows = find_flows(root, wanted, grep)
    if not flows:
        return _abort("没有找到要执行的流程脚本：" + ("选中的用例在这个版本里没有对应的脚本" if (wanted or grep) else "工程的 mobile/flows 目录下没有 Maestro 流程文件（.yaml，含 --- 分隔行）"))
    # ---- 被测应用
    spec = {}
    if os.path.isfile(os.path.join(root, "app.json")):
        try:
            with open(os.path.join(root, "app.json"), encoding="utf-8") as fh:
                spec = {k: str(v) for k, v in json.load(fh).items() if isinstance(v, (str, int))}
        except (OSError, ValueError, AttributeError) as exc:
            return _abort(f"app.json 读取失败：{exc}")
    if os.environ.get("APP_APK"):                   # 环境里给的优先：同一套脚本换一个安装包跑
        spec["apk"], spec["sha256"] = os.environ["APP_APK"], os.environ.get("APP_SHA256", "")
    app_id = spec.get("appId") or os.environ.get("APP_ID") or next((f["app_id"] for f in flows if f["app_id"] and "$" not in f["app_id"]), "")
    err, note = install_app(serial, spec, outroot)
    if err:
        return _abort(err)
    if note:
        print(note, flush=True)
    app = {"id": app_id, "version": app_version(serial, app_id)}
    if app_id and not app["version"]:
        print(f"提示：设备上没有查到应用 {app_id}（没有安装，或 appId 写错了）。流程里的 launchApp 会失败。", flush=True)
    elif app_id:
        print(f"被测应用：{app_id} {app['version']}", flush=True)
    # ---- 运行
    opts = maestro_options()
    mver = tool_version("maestro")
    keys = [k for k in (os.environ.get("DT_ENV_KEYS") or "").split(",") if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k) and k in os.environ]
    retry = max(0, min(3, int(os.environ.get("DT_MAESTRO_RETRY", "1") or 0)))
    results, t_all = [], time.time()
    for i, flow in enumerate(flows, 1):
        print(f"[{i}/{len(flows)}] {flow['file']} › {flow['title']}", flush=True)
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(flow["file"])[0])[:80] or f"flow{i}"
        attempt, status, message, dur, outdir = 0, "failed", "", 0, ""
        while True:
            outdir = os.path.join(outroot, slug + (f"-retry{attempt}" if attempt else ""))
            shutil.rmtree(outdir, ignore_errors=True)
            os.makedirs(outdir)
            adb("logcat", "-c", serial=serial, timeout=10)
            try:
                if flow["app_id"] and "$" not in flow["app_id"] and starts_clean(open(flow["path"], encoding="utf-8", errors="replace").read()):
                    stop_app(serial, flow["app_id"])          # 上一条流程把应用留在前台时，紧接着清数据启动有时起不来
            except OSError:
                pass
            cmd = ["maestro", "--device", serial, "test", "--format", "junit", "--output", os.path.join(outdir, "report.xml")]
            if "--test-output-dir" in opts:
                cmd += ["--test-output-dir", os.path.join(outdir, "artifacts")]
            if "--debug-output" in opts:
                cmd += ["--debug-output", os.path.join(outdir, "debug")] + (["--flatten-debug-output"] if "--flatten-debug-output" in opts else [])
            for k in keys:
                cmd += ["-e", f"{k}={os.environ[k]}"]
            cmd.append(flow["path"])
            t0 = time.time()
            with open(os.path.join(outdir, "maestro-output.txt"), "wb") as fh:
                proc = popen(cmd, cwd=root, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, "MAESTRO_CLI_NO_ANALYTICS": "1"})
                try:
                    code = proc.wait(timeout=MAESTRO_FLOW_TIMEOUT)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    kill_tree(proc)
                    proc.wait()
                    code, timed_out = -9, True
            dur = int((time.time() - t0) * 1000)
            with open(os.path.join(outdir, "maestro-output.txt"), encoding="utf-8", errors="replace") as fh:
                tail = clean(fh.read()[-3000:], 3000).strip()
            status, message = "failed", ""
            report = os.path.join(outdir, "report.xml")
            if os.path.isfile(report):
                try:
                    cases = junit_to_doc(open(report, encoding="utf-8").read(), "mobile")["results"]
                except Exception as exc:   # noqa: BLE001  报告读不出来按失败算，原因写清楚
                    cases, message = [], f"Maestro 的报告读不出来：{exc}"
                if cases:
                    status = "failed" if any(c["status"] == "failed" for c in cases) else "passed"
                    message = "\n".join(c["error"]["message"] for c in cases if c["error"]["message"])
            if timed_out:
                status, message = "failed", f"这条流程超过 {MAESTRO_FLOW_TIMEOUT} 秒没有跑完，已中止"
            elif status == "passed" and code != 0:
                status = "failed"
            if status == "failed" and not message:
                message = tail[-1500:] or f"maestro 退出码 {code}，没有输出"
            if status == "passed" or attempt >= retry:
                break
            attempt += 1
            print(f"  失败，重试第 {attempt} 次：{message.splitlines()[0][:200] if message else ''}", flush=True)
        if status == "passed" and attempt:
            status = "flaky"
        # ---- 证据：Maestro 自己的截图和每步记录；失败时再补一张当前屏幕和设备日志
        evidence, rel = [], lambda p: os.path.relpath(p, root).replace("\\", "/")
        shots = []
        for cur, _d, files in os.walk(outdir):
            shots += [os.path.join(cur, f) for f in files if f.lower().endswith((".png", ".jpg", ".jpeg"))]
            evidence += [{"kind": "video", "name": f, "path": rel(os.path.join(cur, f))} for f in files if f.lower().endswith(".mp4")][:2]
        shots.sort(key=lambda p: (0 if ("❌" in p or "fail" in p.lower()) else 1, -os.path.getmtime(p)))
        if status != "passed":
            if not shots:
                try:
                    r = subprocess.run([shutil.which("adb") or "adb", "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
                    if r.returncode == 0 and r.stdout[:4] == b"\x89PNG":
                        with open(os.path.join(outdir, "screen-at-failure.png"), "wb") as fh:
                            fh.write(r.stdout)
                        shots.append(os.path.join(outdir, "screen-at-failure.png"))
                except (OSError, subprocess.SubprocessError):
                    pass
            code_l, logcat = adb("logcat", "-d", "-v", "time", "-t", "3000", serial=serial, timeout=30)
            if code_l == 0 and logcat.strip():
                with open(os.path.join(outdir, "device-logcat.txt"), "w", encoding="utf-8") as fh:
                    fh.write(logcat[-2_000_000:])
                evidence.append({"kind": "log", "name": "设备日志 logcat", "path": rel(os.path.join(outdir, "device-logcat.txt"))})
            evidence.append({"kind": "log", "name": "Maestro 输出", "path": rel(os.path.join(outdir, "maestro-output.txt"))})
            for cur, _d, files in os.walk(outdir):
                evidence += [{"kind": "log", "name": "界面结构（失败那一步）", "path": rel(os.path.join(cur, f))} for f in files if "hierarchy" in cur.replace("\\", "/").split("/")[-1] and f.endswith(".json")][:1]
        evidence = [{"kind": "screenshot", "name": os.path.basename(p), "path": rel(p)} for p in shots[:6 if status != "passed" else 3]] + evidence
        steps = read_steps(outdir)
        failed_step = next((s for s in steps if not s["ok"]), None)
        results.append({"title": flow["title"], "file": flow["file"], "suite": os.path.dirname(flow["file"]) or "flows", "status": status, "duration_ms": dur, "retries": attempt,
                        "error": {"message": message, "location": f"{flow['file']} › {(failed_step['name'] + ' ' + failed_step['detail']).strip()}" if failed_step else flow["file"]} if status != "passed" else {},
                        "evidence": evidence, "ext": {"device": {k: dev.get(k) for k in ("serial", "brand", "model", "os_version", "sdk", "screen", "emulator")}, "app": app, "steps": steps}})
        print(f"  {'通过' if status == 'passed' else '重试后通过' if status == 'flaky' else '失败'}，{dur // 1000} 秒", flush=True)
    doc = {"schema": "zhice.result/v1", "kind": "mobile", "tool": {"name": "maestro", "version": mver}, "duration_ms": int((time.time() - t_all) * 1000), "results": results}
    os.makedirs(os.path.dirname(result_file), exist_ok=True)
    with open(result_file, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    bad = sum(1 for r in results if r["status"] == "failed")
    print(f"共 {len(results)} 条，失败 {bad} 条", flush=True)
    return 1 if bad else 0


# --------------------------------------------------------------------------- 示例工程
SAMPLE_FLOWS = {
    "app.json": '{"appId": "com.android.settings"}\n',
    "flows/TC-001-open-settings.yaml": "appId: com.android.settings\nname: TC-001 打开系统设置\n---\n- launchApp\n- takeScreenshot: settings-home\n",
    "flows/TC-002-expected-failure.yaml": "appId: com.android.settings\nname: TC-002 故意失败（检查截图和日志有没有传上来）\n---\n- launchApp\n- assertVisible: \"这段文字不会出现-ZHICE\"\n",
    "flows/TC-003-back.yaml": "appId: com.android.settings\nname: TC-003 打开后返回\n---\n- launchApp\n- back\n",
}


def sample(argv):
    """写一个最小的示例工程（3 条流程，被测应用是每台 Android 设备都有的「设置」）：python3 deeptutor_node.py sample [目录]
    用来验证「节点 → 设备 → 结果 → 证据」整条链路；TC-002 是故意失败的。"""
    dest = os.path.abspath(argv[0] if argv else "zhice-mobile-sample")
    for name, content in SAMPLE_FLOWS.items():
        path = os.path.join(dest, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
    print(f"示例工程已写到 {dest}（3 条流程）。上传：python3 {os.path.basename(SELF)} push \"{dest}\" --name 真机验证")
    return 0


# --------------------------------------------------------------------------- 上传移动端工程
def push(argv):
    """把本机的一个目录作为移动端工程的新版本传到平台：python3 deeptutor_node.py push <目录> --name 工程名 [--message 说明]
    用的是个人的访问令牌（环境变量或 deeptutor-node.env 里的 DT_TOKEN，在平台「集成 → 访问令牌」里创建），不是节点令牌。
    目录里直接是 flows/ 时，会放到工程的 mobile/ 下面。安装包（.apk / .ipa / .aab）和执行结果不上传。"""
    import argparse
    ap = argparse.ArgumentParser(prog="deeptutor_node.py push")
    ap.add_argument("dir")
    ap.add_argument("--name", required=True, help="工程名称；同名的移动端工程已存在时就在它上面加一个版本")
    ap.add_argument("--message", default="", help="这个版本的说明")
    a = ap.parse_args(argv)
    token = os.environ.get("DT_TOKEN", "")
    if not API or not token:
        print("请设置 DT_API_URL 和 DT_TOKEN（个人访问令牌）", file=sys.stderr)
        return 2
    src = os.path.abspath(a.dir)
    if not os.path.isdir(src):
        print(f"目录不存在：{src}", file=sys.stderr)
        return 2
    prefix = "" if os.path.isdir(os.path.join(src, "mobile")) else "mobile/"
    buf, count = io.BytesIO(), 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for cur, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in ("results", "node_modules", "__pycache__") and not d.startswith("."))
            for f in sorted(files):
                full = os.path.join(cur, f)
                if f.startswith(".") or f.lower().endswith((".apk", ".ipa", ".aab", ".mp4")) or os.path.getsize(full) > 5 * 1024 * 1024:
                    continue
                tar.add(full, arcname=prefix + os.path.relpath(full, src).replace("\\", "/"), recursive=False)
                count += 1
    if not count:
        print("目录里没有可上传的文件", file=sys.stderr)
        return 2

    def req(method, path, body=None, raw=None, query=None):
        url = f"{API}/v1{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": f"Bearer {token}", "User-Agent": f"deeptutor-node/{VERSION}", "Content-Type": "application/gzip" if raw is not None else "application/json"}
        r = urllib.request.Request(url, data=raw if raw is not None else json.dumps(body).encode(), method=method, headers=headers)
        with urllib.request.urlopen(r, timeout=120) as resp:
            return json.loads(resp.read()).get("data")
    try:
        proj = req("POST", "/projects", {"kind": "mobile", "name": a.name})
        ver = req("POST", f"/projects/{proj['id']}/versions", raw=buf.getvalue(), query={"message": a.message or "从本机上传", "source": "manual"})
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        print(f"上传失败（HTTP {e.code}）：{detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as e:
        print(f"连不上平台：{e}", file=sys.stderr)
        return 1
    print(f"工程「{proj['name']}」{'（新建）' if proj.get('created') else ''}：" + ("内容和上一版相同，没有产生新版本" if ver.get("unchanged") else f"已保存第 {ver['seq']} 版，{count} 个文件"))
    print(f"工程 ID：{proj['id']}")
    return 0


# --------------------------------------------------------------------------- 自检
def diagnose(fix=False, online=True):
    """逐项检查这台机器能不能做移动端执行。结论三档：ready（可以用）/ degraded（能用，有隐患）/ blocked（现在用不了）。
    修复清单按依赖顺序排：前面的没解决，后面的做了也没用。「运行」是可以直接照抄的命令，「需要你」是只有人能做的事。
    online=False：调用方本身就在和平台通信（助手轮询时），不再单独测一次平台连接。"""
    checks, steps = [], []
    mac, linux = sys.platform == "darwin", sys.platform.startswith("linux")

    def add(cid, title, status, detail="", *fixes):
        checks.append({"id": cid, "title": title, "status": status, "detail": detail})
        if status != "ok":
            steps.extend({"for": cid, "kind": k, "text": t} for k, t in fixes)

    # 1 平台连接
    devices = list_devices(fresh=True)
    if not online:
        add("platform", "平台连接", "ok", API)
    elif not API or not TOKEN:
        add("platform", "平台连接", "fail", "没有设置 DT_API_URL / DT_NODE_TOKEN",
            ("guide", "在平台「设备与节点」里添加节点，把页面给出的地址和令牌写进脚本同目录的 deeptutor-node.env（两行：DT_API_URL=…、DT_NODE_TOKEN=…）"))
    else:
        try:
            call("POST", "/node/claim", body={"busy": True, "capabilities": capabilities(), "devices": devices,
                                              "info": {"version": VERSION, "host": platform.node(), "os": f"{platform.system()} {platform.machine()}", "python": platform.python_version()}}, timeout=20)
            add("platform", "平台连接", "ok", API)
        except urllib.error.HTTPError as e:
            add("platform", "平台连接", "fail", f"平台拒绝了这个节点（HTTP {e.code}）", ("guide", "令牌不对或节点已停用：在平台「设备与节点」里核对，或重新添加节点换一个令牌"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            add("platform", "平台连接", "fail", f"连不上 {API}：{e}", ("guide", "检查这台机器能不能访问平台地址（代理、防火墙、地址有没有写错；地址形如 http://DeepTutor地址/api/appauto）"))
    # 2 adb
    if not have("adb"):
        add("adb", "adb（Android 调试工具）", "fail", "没有找到 adb 命令",
            ("run", "brew install android-platform-tools") if mac else ("run", "sudo apt install -y android-sdk-platform-tools") if linux else
            ("guide", "下载 platform-tools 解压，把解压出的目录加进 PATH，然后重新打开终端"),
            ("docs", "https://developer.android.com/tools/releases/platform-tools"))
    else:
        if time.time() - _adb_clash["at"] < 900:
            add("adb", "adb（Android 调试工具）", "warn", f"这台电脑上还有另一个版本的 adb 在运行（它是 {_adb_clash['server']}，助手用的是 {_adb_clash['client']}），两边会轮流把对方的服务关掉，手机会时有时无",
                ("guide", f"助手用的是 {shutil.which('adb')}。把另一个带着 adb 的程序关掉（手机助手、模拟器自带的 adb、别的测试工具），或者让它改用同一个 adb；之后点「重新检查」"))
        else:
            add("adb", "adb（Android 调试工具）", "ok", tool_version("adb", "version"))
        # 3 设备
        online = [d for d in devices if d["state"] == "online"]
        if not online and fix and devices:
            adb("kill-server", timeout=20)
            adb("start-server", timeout=30)
            time.sleep(2)
            devices = list_devices(fresh=True)
            online = [d for d in devices if d["state"] == "online"]
        if online:
            add("device", "设备", "ok", "；".join(f"{d.get('brand', '')} {d.get('model', '')}（{d['serial']}，Android {d.get('os_version', '?')}{'，模拟器' if d.get('emulator') else ''}）" for d in online))
        elif any(d["state"] == "unauthorized" for d in devices):
            add("device", "设备", "fail", "手机已连接，但还没有允许这台电脑调试", ("guide", "解锁手机，在弹出的「允许 USB 调试吗？」里勾选「始终允许」并确定；没有弹窗就拔插一次数据线"))
        elif devices:
            add("device", "设备", "fail", "设备处于离线状态：" + "、".join(d["serial"] for d in devices), ("run", "adb kill-server && adb start-server && adb devices"), ("guide", "仍然离线就换一根数据线或 USB 口（有些线只能充电）"))
        else:
            add("device", "设备", "fail", "没有连接任何 Android 设备或模拟器",
                ("guide", "真机：设置 → 关于手机 → 连点 7 次版本号打开开发者选项 → 打开「USB 调试」→ 用数据线连接并在手机上点允许"),
                ("guide", "模拟器：在 Android Studio 的 Device Manager 里启动一个虚拟设备（或 maestro start-device --platform android）"))
        for d in online:
            name = f"{d.get('brand', '')} {d.get('model', '')}".strip() or d["serial"]
            code, out = adb("shell", "input", "keyevent", "0", serial=d["serial"], timeout=15)     # 0 = KEYCODE_UNKNOWN，不会产生任何操作
            if "INJECT_EVENTS" in out or "SecurityException" in out:
                add(f"inject:{d['serial']}", f"{name}：模拟操作权限", "fail", "系统拒绝了模拟点击（INJECT_EVENTS）",
                    ("guide", f"在 {name} 的开发者选项里打开「USB 调试（安全设置）」（小米 / Redmi 需要插着 SIM 卡并登录小米账号；vivo / OPPO 叫「USB 模拟点击」或「禁止权限监控」），然后重新插拔"))
            elif (d.get("brand") or "").lower() in STRICT_BRANDS and not d.get("emulator"):
                add(f"brand:{d['serial']}", f"{name}：厂商额外开关", "warn", "这个品牌的系统在开发者选项里另有安装和模拟点击的开关",
                    ("guide", f"在 {name} 的开发者选项里确认已打开「USB 安装」和「USB 调试（安全设置）」。Maestro 第一次运行要往手机上装两个驱动应用，没开「USB 安装」会装不上"))
            code, out = adb("shell", "dumpsys", "power", serial=d["serial"], timeout=15)
            if code == 0 and re.search(r"mWakefulness=(Asleep|Dozing)", out):
                add(f"screen:{d['serial']}", f"{name}：屏幕", "warn", "屏幕是息屏状态", ("guide", f"点亮并解锁 {name}；在开发者选项里打开「充电时保持唤醒」，并去掉锁屏密码（测试机）"))
    # 4 Java
    jv = java_major()
    java_fix = (("run", "brew install --cask temurin@17") if mac else ("run", "sudo apt install -y openjdk-17-jdk") if linux else ("guide", "安装 JDK 17 或更高版本（Temurin 即可），并让 JAVA_HOME 指向它"),
                ("docs", "https://adoptium.net/zh-CN/temurin/releases"))
    if not jv:
        add("java", "Java（Maestro 需要 17 或更高）", "fail", "没有找到 java 命令", *java_fix)
    elif int(jv) < 17:
        add("java", "Java（Maestro 需要 17 或更高）", "fail", f"当前是 Java {jv}", *java_fix)
    else:
        add("java", "Java（Maestro 需要 17 或更高）", "ok", f"Java {jv}")
    # 5 Maestro
    if not have("maestro") and _diag.get("path_logged") != os.environ.get("PATH"):
        _diag["path_logged"] = os.environ.get("PATH")      # 留个底：下次再说「明明配了却找不到」，看日志就知道助手查了哪些目录
        log("没有找到 maestro。查找过的目录：", os.environ.get("PATH", "").replace(os.pathsep, " | "))
    if not have("maestro"):
        add("maestro", "Maestro", "fail", "没有找到 maestro 命令",
            ("guide", "下载 https://github.com/mobile-dev-inc/maestro/releases/latest/download/maestro.zip 解压到固定位置（例如 C:\\maestro），把其中的 bin 目录加进 PATH，重新打开终端") if WIN
            else ("run", 'curl -fsSL "https://get.maestro.mobile.dev" | bash'),
            ("docs", "https://docs.maestro.dev/maestro-cli/how-to-install-maestro-cli"))
    else:
        mv = tool_version("maestro") if jv and int(jv) >= 17 else ""
        add("maestro", "Maestro", "ok" if mv else "warn", mv or "已安装，但读不出版本（多半是 Java 的问题，先解决上一项）")
    # 6 工作目录
    try:
        os.makedirs(WORK, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=WORK):
            pass
        add("work", "工作目录", "ok", WORK)
    except OSError as e:
        add("work", "工作目录", "fail", f"{WORK} 不能写：{e}", ("guide", "用 DT_NODE_WORK 指定一个能写的目录"))

    verdict = "blocked" if any(c["status"] == "fail" for c in checks) else "degraded" if any(c["status"] == "warn" for c in checks) else "ready"
    if ASSIST:      # 助手会自己装这三样：不让人去照抄安装命令
        missing = [c["title"].split("（")[0] for c in checks if c["id"] in ("adb", "java", "maestro") and c["status"] == "fail"]
        if missing:
            first = next(i for i, x in enumerate(steps) if x["for"] in ("adb", "java", "maestro"))
            steps = [x for x in steps if x["for"] not in ("adb", "java", "maestro")]
            steps.insert(min(first, len(steps)), {"for": "tools", "kind": "guide", "text": f"缺少 {'、'.join(missing)}：在平台页面的这台电脑上点「安装缺少的工具」，助手会自己下载装好（只装在助手自己的目录里，不改系统设置）"})
    private = {k: v for k, v in (("java", shutil.which("java")), ("adb", shutil.which("adb")), ("maestro", shutil.which("maestro"))) if v and os.path.abspath(v).startswith(os.path.abspath(TOOLS))}
    return {"verdict": verdict, "version": VERSION, "capabilities": capabilities(), "devices": devices, "checks": checks, "next_steps": steps,
            "tools": {k: "助手自己装的" for k in private}}


def doctor(fix=False, as_json=False):
    report = diagnose(fix=fix)
    verdict, checks, steps = report["verdict"], report["checks"], report["next_steps"]
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mark, kinds = {"ok": "[ 正常 ]", "warn": "[ 注意 ]", "fail": "[不可用]"}, {"run": "运行", "guide": "需要你", "docs": "文档"}
        print(f"DeepTutor App 自动化执行节点 {VERSION} 自检（移动端）\n")
        for c in checks:
            print(f"{mark[c['status']]} {c['title']}：{c['detail']}")
        print("\n结论：" + {"ready": "可以执行移动端用例。", "degraded": "可以执行，但有隐患，建议先处理下面的事项。", "blocked": "现在还不能执行移动端用例。按下面的顺序处理："}[verdict])
        for n, st in enumerate(steps, 1):
            print(f"  {n}. {kinds[st['kind']]}：{st['text']}")
        if verdict == "ready":
            print("\n启动节点：python3 " + os.path.basename(SELF))
    return {"ready": 0, "degraded": 1, "blocked": 2}[verdict]


# --------------------------------------------------------------------------- 助手（1.3.0）：配对、后台运行、自启、动作、自更新
# 本地要做的事只有三件：有一个程序在后台跑着、它有一份自己领来的令牌、它开机会自己起来。其余都在平台页面上。
#   deeptutor_node.py setup --code 接入码     用接入码报到 → 本机确认「接入哪个空间」→ 登记自启 → 在后台启动
#   deeptutor_node.py --service              后台运行（setup 和开机自启用的就是它）
#   deeptutor_node.py stop | open | uninstall
import hashlib

_lock_fh = None
_restart = threading.Event()


class PairError(Exception):
    def __init__(self, message, final=False):
        super().__init__(message)
        self.final = final


def machine_info():
    try:
        import getpass
        user = getpass.getuser()
    except Exception:   # noqa: BLE001
        user = ""
    return {"host": platform.node(), "os": f"{platform.system()} {platform.release()} {platform.machine()}".strip(), "version": VERSION, "user": user}


def pair_call(api, body):
    """助手这一侧的配对请求（凭接入码，没有令牌）。"""
    req = urllib.request.Request(f"{api}/v1/node/pair", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": f"deeptutor-node/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read()).get("data") or {}
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read().decode("utf-8", "replace"))
            msg = d.get("detail") or d.get("message") or d.get("error") or ""
        except ValueError:
            msg = ""
        raise PairError(str(msg) or f"平台返回 HTTP {e.code}", final=e.code in (400, 404, 409, 410))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PairError(f"连不上平台 {api}：{e}")


def _has_console():
    """这个进程有没有一个用户看得见的终端。没有时，要说的话、要问的事都得用对话框。

    Windows 上不能只看 isatty()：空设备 NUL 也算「终端」。托盘图标启动子命令时把输入输出都接到了 NUL，
    1.5.7 及以前因此以为自己在终端里——该弹的输入框、确认框都没弹，往 NUL 里打印一行、读到文件尾就退出了
    （「输入接入码」点了没反应的原因）。所以这里另外确认两件事：进程有控制台窗口，而且标准输出真的是控制台。"""
    try:
        if not (sys.stdout and sys.stdout.isatty()):
            return False
    except (AttributeError, ValueError):
        return False
    if not WIN:
        return True
    try:
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetConsoleWindow.restype = ctypes.c_void_p
        if not k32.GetConsoleWindow():          # pythonw，或者被隐藏着启动的：没有窗口
            return False
        k32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        mode = ctypes.c_ulong(0)
        return bool(k32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdout.fileno()), ctypes.byref(mode)))     # NUL 在这里通不过
    except Exception:   # noqa: BLE001  判断不了就当没有：弹对话框总比什么都不发生好
        return False


def ui_say(text, error=False):
    """告诉用户一句话：双击安装时没有终端，用系统对话框；在终端里就直接打印。"""
    if WIN and not _has_console():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "DeepTutor 助手", (0x10 if error else 0x40) | 0x10000 | 0x40000)
            return
        except Exception:   # noqa: BLE001
            pass
    try:
        print(text, file=sys.stderr if error else sys.stdout, flush=True)
    except Exception:   # noqa: BLE001
        pass


def ui_confirm(text):
    if WIN and not _has_console():
        try:
            import ctypes
            return ctypes.windll.user32.MessageBoxW(None, text, "DeepTutor 助手", 0x04 | 0x20 | 0x10000 | 0x40000) == 6      # 是 / 否
        except Exception:   # noqa: BLE001
            return False
    print(text, flush=True)
    try:
        if sys.stdin and sys.stdin.isatty():
            return input("继续吗？[y/N] ").strip().lower() in ("y", "yes", "是")
    except (EOFError, OSError, ValueError):
        pass
    return True         # 一行命令安装（命令是从自己的页面上复制的）：不再多问一次


def page_of(api, node_id=""):
    """平台上和这台电脑有关的页面：已经接入的，直接打开这台电脑的状态；还没接入的，打开「接入我的电脑」。"""
    return api.split("/api/")[0] + "/app-automation/devices?" + (f"node={urllib.parse.quote(node_id)}" if node_id else "assist=1")


def service_cmd():
    exe = sys.executable
    if WIN:
        alt = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = alt if os.path.isfile(alt) else exe
    return [exe, SELF, "--service"]


def start_service():
    """在后台启动助手（和当前这个进程脱钩）。"""
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if WIN:
        kw["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    os.makedirs(HOME, exist_ok=True)
    return (globals().get("_RealPopen") or subprocess.Popen)(service_cmd(), cwd=HOME, **kw)


def autostart(on):
    """登记 / 取消「登录后自动启动」。都在当前用户名下，不需要管理员权限。返回是否成功。"""
    cmd = service_cmd()
    try:
        if WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
                if on:
                    winreg.SetValueEx(key, "DeepTutorNode", 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
                else:
                    try:
                        winreg.DeleteValue(key, "DeepTutorNode")
                    except FileNotFoundError:
                        pass
            return True
        if sys.platform == "darwin":
            plist = os.path.expanduser("~/Library/LaunchAgents/com.deeptutor.node.plist")
            if on:
                os.makedirs(os.path.dirname(plist), exist_ok=True)
                args = "".join(f"<string>{a.replace('&', '&amp;').replace('<', '&lt;')}</string>" for a in cmd)
                with open(plist, "w", encoding="utf-8") as fh:
                    fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                             f'<plist version="1.0"><dict><key>Label</key><string>com.deeptutor.node</string><key>ProgramArguments</key><array>{args}</array>'
                             '<key>RunAtLoad</key><true/><key>ProcessType</key><string>Background</string></dict></plist>\n')
            elif os.path.exists(plist):
                os.remove(plist)
            return True
        unit = os.path.expanduser("~/.config/systemd/user/deeptutor-node.service")
        if on:
            if not shutil.which("systemctl"):
                return False
            os.makedirs(os.path.dirname(unit), exist_ok=True)
            with open(unit, "w", encoding="utf-8") as fh:
                fh.write("[Unit]\nDescription=DeepTutor 助手\nAfter=network-online.target\n\n[Service]\nExecStart=" + " ".join(shlex.quote(a) for a in cmd)
                         + "\nRestart=on-failure\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n")
            if subprocess.run(["systemctl", "--user", "enable", "deeptutor-node.service"], capture_output=True, timeout=30).returncode == 0:
                return True
            os.remove(unit)         # 这台机器没有用户级的 systemd 会话（容器、精简系统）：不留一个不起作用的文件
            return False
        if os.path.exists(unit):
            subprocess.run(["systemctl", "--user", "disable", "deeptutor-node.service"], capture_output=True, timeout=30)
            os.remove(unit)
        return True
    except Exception as exc:   # noqa: BLE001
        log("登记自启失败：", exc)
        return False


def acquire_lock(wait=0, probe=False):
    """同一个用户名下只跑一个助手。wait：等上一个退出的秒数（自更新后重启时用）。probe：只是看看有没有助手在跑，不留痕迹。"""
    global _lock_fh
    os.makedirs(HOME, exist_ok=True)
    end = time.time() + (wait if probe else max(wait, 1.2))      # 托盘图标每两秒会来探一下这把锁（一瞬间）：碰上了就再试一次
    while True:
        fh = open(os.path.join(HOME, "node.lock"), "a+")
        try:
            if WIN:
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _lock_fh = fh
            if not probe:
                with open(os.path.join(HOME, "node.pid"), "w") as pf:
                    pf.write(str(os.getpid()))
            return True
        except OSError:
            fh.close()
            if time.time() >= end:
                return False
            time.sleep(0.5)


def running_pid():
    try:
        with open(os.path.join(HOME, "node.pid")) as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        return 0
    if acquire_lock(probe=True):          # 拿得到锁 = 没有助手在跑（pid 文件是上次留下的）
        release_lock()
        return 0
    return pid


def release_lock():
    global _lock_fh
    if _lock_fh:
        try:
            _lock_fh.close()
        except OSError:
            pass
        _lock_fh = None


STOP_FLAG = os.path.join(HOME, "stop.request")


def stop_service():
    pid = running_pid()
    if not pid:
        return False
    try:        # 先请它自己退出（空闲时一两秒内就退，托盘图标也能跟着收掉）；正在执行任务或没反应，再强制结束
        with open(STOP_FLAG, "w") as fh:
            fh.write(str(pid))
        for _ in range(8):
            time.sleep(0.5)
            if not running_pid():
                return True
    except OSError:
        pass
    try:
        if WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30)
        else:
            os.kill(pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        pass
    for _ in range(40):
        if not running_pid():
            break
        time.sleep(0.5)
    try:
        os.remove(STOP_FLAG)
    except OSError:
        pass
    return not running_pid()


def watch_stop_flag():
    """后台运行时每秒看一眼有没有「请退出」的记号（「退出助手」、托盘菜单、重新安装时写的）。"""
    try:
        os.remove(STOP_FLAG)        # 上次留下的
    except OSError:
        pass

    def loop():
        while not _stop.is_set():
            if os.path.exists(STOP_FLAG):
                try:
                    os.remove(STOP_FLAG)
                except OSError:
                    pass
                log("收到退出请求")
                _stop.set()
                return
            time.sleep(1)
    threading.Thread(target=loop, daemon=True).start()


def write_status(state, **more):
    """给托盘图标看的状态。"""
    try:
        tmp = os.path.join(HOME, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"state": state, "at": int(time.time()), "version": VERSION, "node": CONF.get("node_name", ""), **more}, fh, ensure_ascii=False)
        os.replace(tmp, os.path.join(HOME, "status.json"))
    except OSError:
        pass


SELF_IS_INSTALLED = os.path.isfile(os.path.join(os.path.dirname(SELF), "installer.json"))      # 是安装包装的（不是手工下载的脚本）


def start_tray():
    """Windows：在通知区域放一个图标。它是单独的进程，出任何问题都不影响助手本身。"""
    if not WIN or os.environ.get("DT_NO_TRAY") == "1" or CONF.get("tray") is False:
        return
    try:
        subprocess.Popen([service_cmd()[0], SELF, "tray"], cwd=HOME, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=0x08000000 | 0x00000200)      # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    except Exception as exc:   # noqa: BLE001
        log("托盘图标没有启动：", exc)


def tray_main():
    """通知区域（托盘）图标：悬停看状态；左键打开网页；右键菜单：打开 DeepTutor / 查看日志 / 退出助手。
    助手退出后它自己跟着退出。只用系统自带的接口（ctypes），不依赖第三方库。"""
    if not WIN:
        return 0
    import ctypes
    import msvcrt
    from ctypes import wintypes as w
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    sys.stdout = sys.stderr = open(os.path.join(os.path.dirname(LOG_FILE), "tray.log"), "a", encoding="utf-8", buffering=1)
    lock = open(os.path.join(HOME, "tray.lock"), "a+")
    for _ in range(20):         # 同时只留一个图标；助手更新后重启时，等上一个退掉
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.5)
    else:
        log("托盘：已经有一个图标在运行，这一个退出")
        return 0
    log(f"托盘：启动（助手 {VERSION}，进程 {os.getpid()}）")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE),
                    ("hIcon", w.HANDLE), ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE), ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT), ("uCallbackMessage", w.UINT), ("hIcon", w.HANDLE),
                    ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT),
                    ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD), ("guidItem", GUID), ("hBalloonIcon", w.HANDLE)]

    def proto(fn, restype, *argtypes):       # 64 位下句柄和指针必须声明类型，否则会被截成 32 位
        fn.restype, fn.argtypes = restype, list(argtypes)
        return fn
    GetModuleHandleW = proto(kernel32.GetModuleHandleW, w.HMODULE, w.LPCWSTR)
    DefWindowProcW = proto(user32.DefWindowProcW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    RegisterClassW = proto(user32.RegisterClassW, w.ATOM, ctypes.POINTER(WNDCLASSW))
    CreateWindowExW = proto(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            w.HWND, w.HANDLE, w.HINSTANCE, w.LPVOID)
    LoadImageW = proto(user32.LoadImageW, w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
    LoadIconW = proto(user32.LoadIconW, w.HANDLE, w.HINSTANCE, ctypes.c_void_p)
    GetSystemMetrics = proto(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
    Shell_NotifyIconW = proto(shell32.Shell_NotifyIconW, w.BOOL, w.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
    CreatePopupMenu = proto(user32.CreatePopupMenu, w.HANDLE)
    AppendMenuW = proto(user32.AppendMenuW, w.BOOL, w.HANDLE, w.UINT, ctypes.c_size_t, w.LPCWSTR)
    TrackPopupMenu = proto(user32.TrackPopupMenu, ctypes.c_int, w.HANDLE, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, ctypes.c_void_p)
    DestroyMenu = proto(user32.DestroyMenu, w.BOOL, w.HANDLE)
    GetCursorPos = proto(user32.GetCursorPos, w.BOOL, ctypes.POINTER(w.POINT))
    SetForegroundWindow = proto(user32.SetForegroundWindow, w.BOOL, w.HWND)
    PostMessageW = proto(user32.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    DestroyWindow = proto(user32.DestroyWindow, w.BOOL, w.HWND)
    PostQuitMessage = proto(user32.PostQuitMessage, None, ctypes.c_int)
    SetTimer = proto(user32.SetTimer, ctypes.c_size_t, w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p)
    RegisterWindowMessageW = proto(user32.RegisterWindowMessageW, w.UINT, w.LPCWSTR)
    GetMessageW = proto(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    TranslateMessage = proto(user32.TranslateMessage, w.BOOL, ctypes.POINTER(w.MSG))
    DispatchMessageW = proto(user32.DispatchMessageW, LRESULT, ctypes.POINTER(w.MSG))

    WM_DESTROY, WM_TIMER, WM_NULL, WM_TRAY = 0x0002, 0x0113, 0x0000, 0x8000 + 1
    WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0205, 0x007B
    NIM_ADD, NIM_MODIFY, NIM_DELETE, NIF_MESSAGE, NIF_ICON, NIF_TIP = 0, 1, 2, 1, 2, 4
    taskbar_created = RegisterWindowMessageW("TaskbarCreated")       # 资源管理器重启后要重新放一次图标
    hinst = GetModuleHandleW(None)
    small = GetSystemMetrics(49) or 16
    own_icon = LoadImageW(None, os.path.join(os.path.dirname(SELF), "app.ico"), 1, small, small, 0x10)
    icon = own_icon or LoadIconW(None, ctypes.c_void_p(32512))          # 自己的图标加载不了就用系统默认的
    nid = NOTIFYICONDATAW()
    state = {"tip": "", "missing": 0}

    def tip():
        try:
            with open(os.path.join(HOME, "status.json"), encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            st = {}
        text = {"connected": "已连接", "running": "正在执行测试", "offline": "连不上平台", "pairing": "等待在网页上确认接入", "rejected": "平台不认这台电脑（节点被删除或停用）"}.get(st.get("state"), "正在启动")
        return ("DeepTutor 助手 · " + text + (f"（{st['node']}）" if st.get("node") else ""))[:120]

    def show(action):
        nid.cbSize, nid.uID, nid.uFlags, nid.uCallbackMessage, nid.hIcon = ctypes.sizeof(NOTIFYICONDATAW), 1, NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, icon
        nid.szTip = state["tip"] = tip()
        return Shell_NotifyIconW(action, ctypes.byref(nid))

    def run_self(*args):
        try:
            user32.AllowSetForegroundWindow(0xFFFFFFFF)     # 刚点过菜单，这一刻托盘有权把「最前」让给它启动的窗口
        except Exception:   # noqa: BLE001
            pass
        subprocess.Popen([sys.executable, SELF, *args], cwd=HOME, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=0x08000000)

    def menu(hwnd):
        m = CreatePopupMenu()
        AppendMenuW(m, 0x1, 0, state["tip"])                 # 第一行是状态（灰色，点不了）
        AppendMenuW(m, 0x800, 0, None)
        AppendMenuW(m, 0, 1, "打开 DeepTutor")
        AppendMenuW(m, 0, 4, "输入接入码…")                   # 换一个空间接入，或上一次接入没走完
        AppendMenuW(m, 0, 2, "查看日志")
        AppendMenuW(m, 0x800, 0, None)
        AppendMenuW(m, 0, 3, "退出助手")
        pt = w.POINT()
        GetCursorPos(ctypes.byref(pt))
        SetForegroundWindow(hwnd)                           # 不这样做，点菜单外面时菜单不会消失
        cmd = TrackPopupMenu(m, 0x0002 | 0x0100 | 0x0080, pt.x, pt.y, 0, hwnd, None)
        PostMessageW(hwnd, WM_NULL, 0, 0)
        DestroyMenu(m)
        if cmd == 1:
            run_self("open")
        elif cmd == 4:
            run_self("pair")
        elif cmd == 2:
            os.startfile(LOG_FILE)                           # noqa: S606  用系统默认的文本编辑器打开
        elif cmd == 3:
            Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            run_self("stop", "--quiet")
            DestroyWindow(hwnd)

    def wndproc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == WM_LBUTTONUP:
                    run_self("open")
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    menu(hwnd)
                return 0
            if msg == WM_TIMER:
                state["missing"] = 0 if running_pid() else state["missing"] + 1
                if state["missing"] >= 3:                   # 助手已经退出（留一点时间给「更新后重启」）
                    log("托盘：助手已经不在运行，图标收起")
                    DestroyWindow(hwnd)
                elif tip() != state["tip"]:
                    show(NIM_MODIFY)
                return 0
            if msg == taskbar_created:
                show(NIM_ADD)
                return 0
            if msg == WM_DESTROY:
                Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                PostQuitMessage(0)
                return 0
        except Exception as exc:   # noqa: BLE001
            log("托盘：", exc)
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)             # 要一直留着引用，不然会被回收
    wc = WNDCLASSW()
    wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = proc, hinst, "DeepTutorNodeTray"
    if not RegisterClassW(ctypes.byref(wc)):
        log("托盘：窗口类注册失败", ctypes.get_last_error())
        return 1
    hwnd = CreateWindowExW(0, "DeepTutorNodeTray", "DeepTutor 助手", 0, 0, 0, 0, 0, None, None, hinst, None)
    if not hwnd:
        log("托盘：窗口创建失败", ctypes.get_last_error())
        return 1
    nid.hWnd = hwnd
    shown = False
    for _ in range(15):                 # 刚登录时任务栏可能还没准备好
        shown = bool(show(NIM_ADD))
        if shown:
            break
        time.sleep(2)
    SetTimer(hwnd, 1, 2000, None)
    log("托盘图标已显示" if shown else f"托盘：图标没有放上去（错误码 {ctypes.get_last_error()}），等任务栏准备好以后会再试", "｜图标文件", "已加载" if own_icon else "没有加载到，用的是系统默认图标")
    msg = w.MSG()
    while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        TranslateMessage(ctypes.byref(msg))
        DispatchMessageW(ctypes.byref(msg))
    return 0


def enter_service():
    """后台运行：输出写到日志文件（超过 5 MB 换一个，留一份旧的）。"""
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    try:
        if os.path.getsize(LOG_FILE) > 5 * 1024 * 1024:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass
    fh = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = fh
    register_link(True)         # 自动更新上来的旧安装也能用网页上的「打开助手并接入」


def tail_log(lines=500, path=""):
    try:
        with open(path or LOG_FILE, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 200_000))
            return "\n".join(fh.read().decode("utf-8", "replace").splitlines()[-lines:])
    except OSError:
        return ""


LINK_SCHEME = "deeptutor-node"       # 网页上的「打开助手并接入」用的链接：deeptutor-node://pair/K7Q2M9XD


def code_from_text(text):
    """从一段文字里认出接入码：可以是链接（deeptutor-node://pair/K7Q2M9XD）、带空格或短横线的码（K7Q2 M9XD）。认不出返回空串。
    链接里只取接入码，不取平台地址：平台地址只认安装包里写的那个，别的网页拿这个链接也不能把助手指到别处去。"""
    text = str(text or "").strip()
    if text.lower().startswith(LINK_SCHEME + ":"):
        m = re.search(r"pair[/?](?:code=)?([A-Za-z0-9 \-]{8,12})", text, re.I)
        text = m.group(1) if m else ""
    code = re.sub(r"[\s\-]", "", text).upper()
    return code if re.fullmatch(r"[A-Z0-9]{8}", code) else ""


def pair_note(*a):
    """「输入接入码」是从托盘或开始菜单点出来的，没有终端也不写主日志：出了什么事记在 logs/pair.log 里，方便事后查。"""
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(os.path.join(os.path.dirname(LOG_FILE), "pair.log"), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a) + "\n")
    except OSError:
        pass


def win_input_box(title, tip, limit=40):
    """Windows 上的输入框：直接用系统接口画一个小窗口（一行说明、一个输入框、确定 / 取消），置顶显示并出现在任务栏上。
    返回输入的文字；点取消、关窗口返回空串；窗口建不起来抛 OSError（调用方换别的办法）。

    1.5.6 及以前是让 PowerShell 弹一个输入框，它在后台进程里弹出来时会被别的窗口挡住，任务栏上也没有它，看起来就是「点了没反应」。"""
    import ctypes
    from ctypes import wintypes as w
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE),
                    ("hIcon", w.HANDLE), ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE), ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]

    def proto(fn, restype, *argtypes):       # 64 位下句柄和指针必须声明类型，否则会被截成 32 位
        fn.restype, fn.argtypes = restype, list(argtypes)
        return fn
    GetModuleHandleW = proto(kernel32.GetModuleHandleW, w.HMODULE, w.LPCWSTR)
    DefWindowProcW = proto(user32.DefWindowProcW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    RegisterClassW = proto(user32.RegisterClassW, w.ATOM, ctypes.POINTER(WNDCLASSW))
    CreateWindowExW = proto(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            w.HWND, w.HANDLE, w.HINSTANCE, w.LPVOID)
    DestroyWindow = proto(user32.DestroyWindow, w.BOOL, w.HWND)
    ShowWindow = proto(user32.ShowWindow, w.BOOL, w.HWND, ctypes.c_int)
    UpdateWindow = proto(user32.UpdateWindow, w.BOOL, w.HWND)
    SetForegroundWindow = proto(user32.SetForegroundWindow, w.BOOL, w.HWND)
    SetFocus = proto(user32.SetFocus, w.HWND, w.HWND)
    SetWindowPos = proto(user32.SetWindowPos, w.BOOL, w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
    GetSystemMetrics = proto(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
    AdjustWindowRectEx = proto(user32.AdjustWindowRectEx, w.BOOL, ctypes.POINTER(w.RECT), w.DWORD, w.BOOL, w.DWORD)
    SendMessageW = proto(user32.SendMessageW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    GetWindowTextW = proto(user32.GetWindowTextW, ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
    PostQuitMessage = proto(user32.PostQuitMessage, None, ctypes.c_int)
    GetMessageW = proto(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    IsDialogMessageW = proto(user32.IsDialogMessageW, w.BOOL, w.HWND, ctypes.POINTER(w.MSG))
    TranslateMessage = proto(user32.TranslateMessage, w.BOOL, ctypes.POINTER(w.MSG))
    DispatchMessageW = proto(user32.DispatchMessageW, LRESULT, ctypes.POINTER(w.MSG))
    LoadCursorW = proto(user32.LoadCursorW, w.HANDLE, w.HINSTANCE, ctypes.c_void_p)
    LoadImageW = proto(user32.LoadImageW, w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
    GetStockObject = proto(gdi32.GetStockObject, w.HANDLE, ctypes.c_int)
    FlashWindow = proto(user32.FlashWindow, w.BOOL, w.HWND, w.BOOL)
    GetDC = proto(user32.GetDC, w.HDC, w.HWND)
    ReleaseDC = proto(user32.ReleaseDC, ctypes.c_int, w.HWND, w.HDC)
    GetDeviceCaps = proto(gdi32.GetDeviceCaps, ctypes.c_int, w.HDC, ctypes.c_int)

    WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_SETFONT, EM_SETLIMITTEXT = 0x0002, 0x0010, 0x0111, 0x0030, 0x00C5
    WS_CAPTION, WS_SYSMENU, WS_VISIBLE, WS_CHILD, WS_TABSTOP = 0x00C00000, 0x00080000, 0x10000000, 0x40000000, 0x00010000
    WS_EX_TOPMOST, WS_EX_DLGMODALFRAME, WS_EX_CONTROLPARENT, WS_EX_APPWINDOW, WS_EX_CLIENTEDGE = 0x8, 0x1, 0x10000, 0x40000, 0x200
    ES_AUTOHSCROLL, ES_UPPERCASE, BS_DEFPUSHBUTTON = 0x80, 0x8, 0x1
    IDOK, IDCANCEL, CLS = 1, 2, "DeepTutorNodeInput"
    hinst = GetModuleHandleW(None)
    box = {"text": "", "edit": None}

    def wndproc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_COMMAND:
                cid = wparam & 0xFFFF
                if cid == IDOK:
                    buf = ctypes.create_unicode_buffer(limit + 2)
                    GetWindowTextW(box["edit"], buf, limit + 1)
                    box["text"] = buf.value.strip()
                    DestroyWindow(hwnd)
                    return 0
                if cid == IDCANCEL:
                    DestroyWindow(hwnd)
                    return 0
            elif msg == WM_CLOSE:
                DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                PostQuitMessage(0)
                return 0
        except Exception as exc:   # noqa: BLE001
            pair_note("输入框：", exc)
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)             # 要一直留着引用，不然会被回收
    wc = WNDCLASSW()
    wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = proc, hinst, CLS
    wc.hCursor, wc.hbrBackground = LoadCursorW(None, ctypes.c_void_p(32512)), 16        # 箭头光标；对话框的底色（COLOR_BTNFACE + 1）
    wc.hIcon = LoadImageW(None, os.path.join(os.path.dirname(SELF), "app.ico"), 1, 0, 0, 0x10 | 0x40)
    if not RegisterClassW(ctypes.byref(wc)) and ctypes.get_last_error() != 1410:       # 1410：这个类已经登记过
        raise OSError(f"窗口类登记失败（错误码 {ctypes.get_last_error()}）")
    style, ex = WS_CAPTION | WS_SYSMENU, WS_EX_TOPMOST | WS_EX_DLGMODALFRAME | WS_EX_CONTROLPARENT | WS_EX_APPWINDOW
    hdc = GetDC(None)
    dpi = (GetDeviceCaps(hdc, 88) if hdc else 0) or 96       # 屏幕放大到 125% / 150% 时，尺寸跟着字体一起放大
    if hdc:
        ReleaseDC(None, hdc)

    def px(v):
        return v * dpi // 96
    rc = w.RECT(0, 0, px(440), px(150))         # 内容区的大小；窗口整体再加上标题栏和边框
    AdjustWindowRectEx(ctypes.byref(rc), style, False, ex)
    width, height = rc.right - rc.left, rc.bottom - rc.top
    x, y = max(0, (GetSystemMetrics(0) - width) // 2), max(0, (GetSystemMetrics(1) - height) // 3)
    hwnd = CreateWindowExW(ex, CLS, title, style, x, y, width, height, None, None, hinst, None)
    if not hwnd:
        raise OSError(f"窗口创建失败（错误码 {ctypes.get_last_error()}）")
    font = GetStockObject(17)           # 系统的界面字体
    kids = [
        CreateWindowExW(0, "STATIC", tip, WS_CHILD | WS_VISIBLE, px(16), px(14), px(408), px(40), hwnd, None, hinst, None),
        CreateWindowExW(WS_EX_CLIENTEDGE, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL | ES_UPPERCASE, px(16), px(60), px(408), px(26), hwnd, 100, hinst, None),
        CreateWindowExW(0, "BUTTON", "确定", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, px(236), px(106), px(88), px(30), hwnd, IDOK, hinst, None),
        CreateWindowExW(0, "BUTTON", "取消", WS_CHILD | WS_VISIBLE | WS_TABSTOP, px(336), px(106), px(88), px(30), hwnd, IDCANCEL, hinst, None),
    ]
    if not all(kids):
        DestroyWindow(hwnd)
        raise OSError(f"输入框的控件创建失败（错误码 {ctypes.get_last_error()}）")
    box["edit"] = kids[1]
    for k in kids:
        SendMessageW(k, WM_SETFONT, font or 0, 1)
    SendMessageW(kids[1], EM_SETLIMITTEXT, limit, 0)
    ShowWindow(hwnd, 5)
    UpdateWindow(hwnd)
    SetWindowPos(hwnd, w.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)       # 置顶；不动位置和大小
    if not SetForegroundWindow(hwnd):       # 系统不让抢到最前（别的程序正在用键盘）：窗口仍然置顶可见，让任务栏上的按钮闪一下
        FlashWindow(hwnd, True)
    SetFocus(kids[1])
    msg = w.MSG()
    while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if not IsDialogMessageW(hwnd, ctypes.byref(msg)):       # 回车 = 确定，Esc = 取消，Tab 换焦点
            TranslateMessage(ctypes.byref(msg))
            DispatchMessageW(ctypes.byref(msg))
    return box["text"]


def ask_code():
    """让用户输入网页上显示的接入码。没有终端时（从托盘、开始菜单点的）弹一个输入框；取消返回空串。
    输入框打不开时不再什么都不做：告诉用户另外两个不用输入框的办法。"""
    tip = "请输入网页上显示的接入码（8 位，在「设备与节点 → 接入我的电脑」里）："
    if WIN and not _has_console():
        try:
            code = win_input_box("DeepTutor 助手 · 输入接入码", tip)
            pair_note("输入框：", "已输入" if code else "取消")
            return code
        except Exception as exc:   # noqa: BLE001
            pair_note("输入框打不开：", repr(exc))
            ui_say("没能打开输入接入码的窗口。\n\n换一个办法：在网页的「设备与节点 → 接入我的电脑」里点「打开助手并接入」，不用手工输入。\n"
                   f"（原因：{str(exc)[:200]}；也记在了助手的 logs\\pair.log 里。）", error=True)
            return ""
    try:
        if sys.stdin and sys.stdin.isatty():
            return input(tip + " ").strip()
    except (EOFError, OSError, ValueError):
        pass
    return ""


def pair(argv):
    """已经装好的助手接入（或换一个空间接入）：deeptutor_node.py pair [接入码 | deeptutor-node://pair/接入码]。不带参数时让用户输入。
    之后和安装包走的是同一条路：报到 → 本机确认接入哪个空间 → 回到网页点「确认接入」。"""
    import argparse
    ap = argparse.ArgumentParser(prog="deeptutor_node.py pair")
    ap.add_argument("code", nargs="*")
    ap.add_argument("--api", default="")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--no-autostart", action="store_true")
    ap.add_argument("--no-start", action="store_true")
    a = ap.parse_args(argv)
    given = " ".join(a.code)
    from_link = any(x.lower().startswith(LINK_SCHEME + ":") for x in argv)
    if from_link:
        # 链接是网页交过来的，里面的内容不可信：只取接入码。平台地址仍用安装时的那个，本机的「是 / 否」确认也不能被跳过
        # （即使有人在链接里夹带引号拼出 --api、--yes 这样的参数）。
        given = next(x for x in argv if x.lower().startswith(LINK_SCHEME + ":"))
        a.api, a.yes = "", False
    flags = (["--api", a.api] if a.api else []) + [f for f, on in (("--yes", a.yes), ("--no-autostart", a.no_autostart), ("--no-start", a.no_start)) if on]
    code = code_from_text(given) if given else ""
    if given and not code:
        ui_say("这不是一个有效的接入码。接入码是 8 位字母和数字，显示在网页的「设备与节点 → 接入我的电脑」里。", error=True)
        return 3
    if not code:
        typed = ask_code()
        if not typed:
            return 4
        code = code_from_text(typed)
        if not code:
            ui_say(f"「{typed[:20]}」不是一个有效的接入码。接入码是 8 位字母和数字，请对照网页再输入一次。", error=True)
            return 3
    return setup(["--code", code, *flags])


def register_link(on=True):
    """登记（或去掉）deeptutor-node:// 链接：网页上点「打开助手并接入」，系统就把接入码交给这台电脑上的助手。只写当前用户，不需要管理员权限。"""
    if not (WIN and SELF_IS_INSTALLED):
        return False
    try:
        import winreg
        base = "Software\\Classes\\" + LINK_SCHEME
        if not on:
            for sub in (base + "\\shell\\open\\command", base + "\\shell\\open", base + "\\shell", base):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass
            return True
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        cmd = subprocess.list2cmdline([exe if os.path.isfile(exe) else sys.executable, SELF, "pair"]) + ' "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:DeepTutor 助手")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + "\\shell\\open\\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, cmd)
        return True
    except Exception as exc:   # noqa: BLE001  登记不上只是少一种接入方式，托盘菜单里的「输入接入码」还能用
        log("登记接入链接：", exc)
        return False


def code_from_name(path):
    """安装包的文件名里带着接入码：DeepTutorNode-Setup-K7Q2M9XD.exe（浏览器加了「 (1)」也认得）。"""
    m = re.search(r"Setup-([A-Za-z0-9]{8})(?![A-Za-z0-9])", os.path.basename(path or ""))
    return m.group(1).upper() if m else ""


def setup(argv):
    """安装的最后一步：用接入码报到，本机确认，登记自启，在后台启动。之后回到网页点「确认接入」。"""
    import argparse
    ap = argparse.ArgumentParser(prog="deeptutor_node.py setup")
    ap.add_argument("--code", default="")
    ap.add_argument("--exe", default="", help="安装包的路径（从文件名里读接入码）")
    ap.add_argument("--api", default="")
    ap.add_argument("--yes", action="store_true", help="不弹确认（自动化测试用）")
    ap.add_argument("--no-autostart", action="store_true")
    ap.add_argument("--no-start", action="store_true")
    a = ap.parse_args(argv)
    api = (a.api or API or _installer_api()).rstrip("/")
    code = (a.code.strip().upper() or code_from_name(a.exe))
    conf = load_conf()
    register_link(True)         # 装好就登记接入链接：即使这次没接入成，之后在网页上点「打开助手并接入」也能用
    if not api:
        ui_say("没有平台地址。请从平台页面的「接入我的电脑」重新下载安装包。", error=True)
        return 2
    if not code:
        if conf.get("token"):       # 重新安装或升级：沿用原来的接入
            stop_service()
            if not a.no_autostart:
                autostart(True)
            if not a.no_start:
                start_service()
            ui_say("DeepTutor 助手已更新，继续使用原来的接入。")
            return 0
        try:
            import webbrowser
            webbrowser.open(page_of(api))
        except Exception:   # noqa: BLE001
            pass
        ui_say("安装包的文件名里没有接入码（可能被改过名）。助手已经装好，不用重新下载：\n\n已为你打开平台页面，请在「接入我的电脑」里点「打开助手并接入」；"
               "或者在屏幕右下角的助手图标上点右键，选「输入接入码…」，输入网页上显示的接入码。", error=True)
        return 3
    secret = hashlib.sha256(os.urandom(32)).hexdigest()
    body = {"code": code, "secret": secret, "machine": machine_info()}
    if conf.get("token") and (conf.get("api") or "").rstrip("/") == api:
        body["prev_token"] = conf["token"]        # 这台电脑接入过同一个平台：让平台沿用原来的节点，不多出一个（只发给原来的平台）
    try:
        d = pair_call(api, body)
    except PairError as e:
        ui_say(f"接入失败：{e}", error=True)
        return 3
    host = urllib.parse.urlparse(api).netloc
    text = (f"这台电脑将接入DeepTutor：\n\n    空间：{d.get('space', '')}\n    发起人：{d.get('by', '')}\n    平台：{host}\n"
            + (f"    沿用原来的节点：{d['prev_name']}\n" if d.get("prev_name") else "") + "\n"
            "接入以后，这个空间的成员可以在这台电脑连接的手机上执行测试。\n不是你本人在网页上发起的，请选「否」。")
    if not a.yes and not ui_confirm(text):
        try:
            pair_call(api, {"code": code, "secret": secret, "cancel": True})
        except PairError:
            pass
        return 4
    stop_service()
    note = ""
    done = {}
    if d.get("known"):      # 这台电脑本来就是这个空间的节点：电脑上点了「是」就算数，不用再到网页上确认
        try:
            done = pair_call(api, {**body, "confirm": True})
        except PairError:
            done = {}
    if done.get("token"):
        save_conf({"api": api, "token": done["token"], "node_id": done.get("node_id", ""), "node_name": done.get("node_name", ""),
                   "builtin_only": bool((done.get("settings") or {}).get("builtin_only", True))})
        note = f"已重新接入，沿用原来的节点「{done.get('node_name', '')}」。不需要再到网页上确认。"
    else:
        conf2 = {"api": api, "pairing": {"code": code, "secret": secret, "at": int(time.time())}, "builtin_only": True}
        if body.get("prev_token"):      # 这次接入没走完（没人确认、超时、被拒绝）就继续用原来的，不能因为重装了一次就掉线
            conf2["prev"] = {k: conf.get(k) for k in ("token", "node_id", "node_name", "builtin_only")}
        save_conf(conf2)
        note = "这台电脑已经报到。请回到网页，点「确认接入」。\n\n网页已经关掉的话：在「开始」菜单里点「打开 DeepTutor」。"
    auto = True if a.no_autostart else autostart(True)
    if not a.no_start:
        start_service()
    ui_say(note + ("" if auto else "\n（这台电脑上没能登记开机自启，重启后需要手工启动。）"))
    return 0


def wait_pairing():
    """后台进程启动时还没有令牌：等网页上点「确认接入」，然后取走令牌存到本机。"""
    global TOKEN, CONF
    p = CONF.get("pairing") or {}
    deadline = (p.get("at") or time.time()) + 20 * 60
    log("等待在网页上确认接入…")
    why = "20 分钟内没有在网页上点「确认接入」"
    while time.time() < deadline and not _stop.is_set():
        try:
            d = pair_call(API, {"code": p.get("code", ""), "secret": p.get("secret", ""), "machine": machine_info(), "confirm": True})
        except PairError as e:
            if e.final:
                why = str(e)
                log("接入没有完成：", e)
                break
            d = {}
        if d.get("token"):
            CONF = {"api": API, "token": d["token"], "node_id": d.get("node_id", ""), "node_name": d.get("node_name", ""),
                    "builtin_only": bool((d.get("settings") or {}).get("builtin_only", True))}
            save_conf(CONF)
            TOKEN = d["token"]
            log(f"已接入：{d.get('space', '')}，节点「{d.get('node_name', '')}」")
            return True
        if d.get("status") == "canceled":
            why = "这次接入已取消"
            break
        _stop.wait(2)
    prev = CONF.get("prev") or {}
    if prev.get("token") and not _stop.is_set():       # 这台电脑原来就接入着：新的这次没走完，继续用原来的
        CONF = {"api": API, **{k: v for k, v in prev.items() if v is not None}}
        save_conf(CONF)
        TOKEN = prev["token"]
        log("这次接入没有完成（超时、被拒绝或已取消），继续使用原来的接入。")
        return True
    if not _stop.is_set():      # 只是被要求退出（重新安装、退出助手）时，接入还在等，下次启动接着等
        CONF.pop("pairing", None)
        save_conf(CONF)
        log("接入没有完成（超时、被拒绝或已取消）。请回到网页重新开始。")
        # 以前到这里就悄悄退出了：右下角没有图标，「打开 DeepTutor」只会打开网页，用户不知道发生了什么
        ui_say("DeepTutor 助手没有接入成功，现在没有在运行。\n\n原因：" + why.rstrip("。") + "。\n\n"
               "助手已经装好，不用重新下载：请回到网页，在「接入我的电脑」里点「打开助手并接入」，然后在网页上点「确认接入」。", error=True)
    return False


def uninstall():
    stop_service()
    autostart(False)
    register_link(False)
    retired = False
    if API and CONF.get("token") and not os.environ.get("DT_NODE_TOKEN"):
        try:        # 告诉平台这台电脑不用了：平台上的节点和它的设备一并删掉
            call("POST", "/node/retire", body={}, timeout=15)
            retired = True
        except Exception:   # noqa: BLE001  连不上就算了，节点会一直显示离线，可以在页面上删
            pass
    if have("adb") and os.path.abspath(shutil.which("adb")).startswith(os.path.abspath(TOOLS)):
        try:        # 助手自己装的 adb 还有一个后台服务进程在跑，不停掉它文件删不了
            subprocess.run([shutil.which("adb"), "kill-server"], capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
    for f in (CONF_FILE, os.path.join(HOME, "node.pid"), os.path.join(HOME, "node.lock"), os.path.join(HOME, "status.json"), os.path.join(HOME, "tray.lock"), STOP_FLAG):
        try:
            os.remove(f)
        except OSError:
            pass
    for d in (TOOLS, os.path.join(HOME, "work")):
        shutil.rmtree(d, ignore_errors=True)
    print("已停止助手、取消自启、删除本机保存的令牌和助手自己装的工具。" + ("平台上的节点也已删除。" if retired else "平台上的节点记录请在页面上删除。"))
    return 0


# ---- 自检结果随轮询上报
_diag = {"report": None, "at": 0.0, "key": None, "sent": ""}


def current_diag(force=False):
    if force or _diag["report"] is None or time.time() - _diag["at"] > 300:
        added = refresh_path()      # 系统里的 PATH 可能刚改过（装了 Maestro、Java…）
        if added:
            log("PATH 里补上了：", "；".join(added))
            _VERSIONS.clear()
    key = (tuple((d["serial"], d["state"]) for d in list_devices()) if have("adb") else (), shutil.which("adb"), shutil.which("maestro"), shutil.which("java"))
    if force or _diag["report"] is None or key != _diag["key"] or time.time() - _diag["at"] > 300:
        _diag.update(report=diagnose(online=False), at=time.time(), key=key)
    return _diag["report"]


def diag_fp(report):
    return hashlib.sha1(json.dumps([report["verdict"], report["checks"], report["next_steps"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


# ---- 自更新
def _ver(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def _swap_in(new, dest, raw):
    """用新文件换掉正在用的程序文件。Windows 上见过换不动（WinError 5 拒绝访问）：目标是只读的，或者正被杀毒软件、
    另一个助手进程开着。先去掉只读、隔一会儿再试几次；还不行就直接把内容写进去；都不行才报错，并说清楚怎么办。"""
    last = None
    for i in range(6):
        try:
            if os.path.exists(dest) and not os.access(dest, os.W_OK):
                os.chmod(dest, 0o644)
            os.replace(new, dest)
            return
        except OSError as exc:
            last = exc
            time.sleep(0.5 + i * 0.5)
    try:
        with open(dest, "wb") as fh:        # 换不了文件就原地改内容（文件被别的进程开着读时，改名不行但写入常常可以）
            fh.write(raw)
        try:
            os.remove(new)
        except OSError:
            pass
        return
    except OSError as exc:
        last = exc
    try:
        os.remove(new)
    except OSError:
        pass
    raise RuntimeError(f"新版本已经下载好，但换不掉正在用的程序文件（{last}）。" + ("请在「设备与节点」重新下载安装包安装一次（不用卸载，接入不会丢）。" if WIN else "请检查程序文件的权限后再试。"))


def self_update(force=False):
    """从平台取最新的节点程序，核对校验值，试运行一次，再替换自己。返回 {from, to, restart}。"""
    rel = call("GET", "/node/release", timeout=20) or {}
    new_v = rel.get("version") or ""
    if not new_v or new_v == VERSION or (not force and _ver(new_v) <= _ver(VERSION)):
        return {"from": VERSION, "to": VERSION, "restart": False}
    raw = call("GET", "/node/script", binary=True, timeout=120)
    if hashlib.sha256(raw).hexdigest() != rel.get("sha256"):
        raise RuntimeError("下载到的节点程序和平台给的校验值对不上，没有更新")
    new = SELF + ".new"
    with open(new, "wb") as fh:
        fh.write(raw)
    r = subprocess.run([PYEXE, new, "--version"], capture_output=True, timeout=60, stdin=subprocess.DEVNULL, env={**os.environ, "DT_SERVICE": ""})
    if r.returncode != 0 or r.stdout.decode("utf-8", "replace").strip() != new_v:
        os.remove(new)
        raise RuntimeError("新版本试运行失败，没有更新：" + clean((r.stdout + r.stderr).decode("utf-8", "replace"), 300))
    shutil.copyfile(SELF, SELF + ".bak")    # 留一份上一版，出问题时可以手工换回来（只拷内容，不带只读之类的属性）
    _swap_in(new, SELF, raw)
    log(f"节点程序已从 {VERSION} 更新到 {new_v}，马上重启")
    return {"from": VERSION, "to": new_v, "restart": True}


# ---- 自己准备 Java / adb / Maestro（装在 HOME/tools 下，不动系统设置）
def _download(sources, dest, progress):
    last = None
    for src in sources:
        try:
            url = src.get("url")
            if src.get("index"):        # 镜像站的目录页：从里面找出当前版本的文件名
                with urllib.request.urlopen(urllib.request.Request(src["index"], headers={"User-Agent": f"deeptutor-node/{VERSION}"}), timeout=30) as resp:
                    names = re.findall(src["match"], resp.read().decode("utf-8", "replace"))
                if not names:
                    raise RuntimeError("目录页里没有找到文件")
                url = src["index"].rstrip("/") + "/" + sorted(set(names))[-1]
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": f"deeptutor-node/{VERSION}"}), timeout=60) as resp, open(dest, "wb") as fh:
                total, got, t0 = int(resp.headers.get("Content-Length") or 0), 0, 0.0
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    if time.time() - t0 > 2:
                        t0 = time.time()
                        progress(got, total)
                if total and got != total:
                    raise RuntimeError(f"下载中断（{got} / {total} 字节）")
            return url
        except Exception as exc:   # noqa: BLE001  换下一个来源
            last = exc
            log(f"  下载失败，换下一个来源：{exc}")
    raise RuntimeError(f"下载失败：{last}")


def _unpack(archive, fmt, dest):
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    root = os.path.realpath(dest)
    if fmt == "zip":
        import zipfile
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                if not os.path.realpath(os.path.join(dest, m.filename)).startswith(root):
                    raise RuntimeError("压缩包里有越界的路径")
            z.extractall(dest)
            if not WIN:                 # zip 不保留可执行权限
                for m in z.infolist():
                    mode = (m.external_attr >> 16) & 0o777
                    path = os.path.join(dest, m.filename)
                    if os.path.isfile(path) and (mode & 0o111 or "/bin/" in "/" + m.filename or os.path.basename(m.filename) in ("adb", "fastboot")):
                        os.chmod(path, 0o755)
    else:
        with tarfile.open(archive) as tar:
            for m in tar.getmembers():
                if not os.path.realpath(os.path.join(dest, m.name)).startswith(root) or m.islnk() and not os.path.realpath(os.path.join(dest, m.linkname)).startswith(root):
                    raise RuntimeError("压缩包里有越界的路径")
            tar.extractall(dest)


def _find(root, names):
    for cur, dirs, files in os.walk(root):
        if cur[len(root):].count(os.sep) > 5:
            dirs[:] = []
        hit = next((f for f in files if f in names), None)
        if hit:
            return cur
    return ""


def prepare_tools(aid, args):
    """下载并解压 Java / adb / Maestro 的私有副本。在单独的线程里做，期间照常轮询；进度随时交回平台。"""
    done = []

    def report(status, text, **more):
        try:
            call("POST", f"/node/actions/{aid}/result", body={"status": status, "result": {"text": text, "done": done, **more}}, timeout=20)
        except Exception as exc:   # noqa: BLE001
            log("  交回进度失败：", exc)
    try:
        tools = [t for t in (args.get("tools") or []) if isinstance(t, dict) and t.get("name") in ("java", "adb", "maestro")]
        need = sum(int(t.get("size_mb") or 50) for t in tools) * 3 + 200
        os.makedirs(TOOLS, exist_ok=True)
        free = shutil.disk_usage(TOOLS).free // (1024 * 1024)
        if free < need:
            raise RuntimeError(f"磁盘空间不够：需要大约 {need} MB，{TOOLS} 所在的盘只剩 {free} MB")
        try:
            with open(os.path.join(TOOLS, "tools.json"), encoding="utf-8") as fh:
                found = json.load(fh)
        except (OSError, ValueError):
            found = {}
        for t in tools:
            name, title = t["name"], t.get("title") or t["name"]
            log(f"安装 {title} …")
            report("running", f"正在下载 {title}")
            archive = os.path.join(TOOLS, f".{name}.download")

            def progress(got, total, title=title):
                report("running", f"正在下载 {title}（{got // 1048576} / {total // 1048576 if total else '?'} MB）")
            url = _download(t.get("sources") or [], archive, progress)
            report("running", f"正在解压 {title}")
            tmp, final = os.path.join(TOOLS, f".{name}.new"), os.path.join(TOOLS, name)
            _unpack(archive, t.get("format") or "zip", tmp)
            os.remove(archive)
            if not _find(tmp, t.get("probe") or []):
                raise RuntimeError(f"{title} 解压出来的内容里没有找到 {' / '.join(t.get('probe') or [])}")
            for attempt in range(5):        # Windows 上杀毒软件刚扫完解压出来的文件时，改名可能要等一下
                try:
                    shutil.rmtree(final, ignore_errors=True)
                    os.replace(tmp, final)
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    time.sleep(2)
            found[name] = _find(final, t.get("probe") or [])
            with open(os.path.join(TOOLS, "tools.json"), "w", encoding="utf-8") as fh:
                json.dump(found, fh, ensure_ascii=False, indent=1)
            use_private_tools()
            _VERSIONS.clear()
            done.append({"name": name, "title": title, "from": url})
            log(f"  {title} 已装到 {final}")
        rep = current_diag(force=True)
        report("done", "已安装：" + "、".join(d["title"] for d in done), doctor=rep)
    except Exception as exc:   # noqa: BLE001
        log("安装工具失败：", exc)
        report("failed", f"没有装完：{exc}", error=str(exc))


# --------------------------------------------------------------------------- 设备探测（对话式自动化的技术验证）
# 目的：在这台电脑和这台设备上量清楚几件事，决定「对话里操作手机」走哪条技术路线。
#   1. Maestro 的常驻模式（maestro mcp）能不能启动、提供哪些指令
#   2. 读界面 / 截图 / 点击 / 执行一小段流程，各要多久（常驻模式、直接用 adb、每次重新启动 Maestro 三种做法对比）
#   3. 中文怎么输入才行
#   4. 「现在前台是哪个应用」能不能可靠地读到
# 只操作平台自带的靶场应用「但问商城」；中途会按一次主页键、打开一次系统设置页，用来检查第 4 项。不调用任何模型。
RANGE_APP = "chat.huice.shop"
PROBE_SETTLE = float(os.environ.get("DT_PROBE_SETTLE", "1.5"))      # 启动应用、切换页面后等多久再读界面（秒）


class McpError(Exception):
    pass


class Mcp:
    """和一个 MCP 服务进程对话：标准输入输出，每行一条 JSON-RPC 消息。"""

    def __init__(self, cmd, env=None):
        self.proc = popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self._id, self._replies, self._cv = 0, {}, threading.Condition()
        self.noise, self.err = [], []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        try:
            for raw in iter(self.proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    if len(self.noise) < 40:      # 不是协议消息的输出（有的版本会往标准输出打日志）
                        self.noise.append(line[:300])
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg and ("result" in msg or "error" in msg):
                    with self._cv:
                        self._replies[msg["id"]] = msg
                        self._cv.notify_all()
                elif "id" in msg and msg.get("method"):       # 服务端反过来问我们：只答 ping，其余说不支持
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}} if msg["method"] == "ping" else
                               {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}})
        except (OSError, ValueError):
            pass
        with self._cv:
            self._cv.notify_all()

    def _read_err(self):
        try:
            for raw in iter(self.proc.stderr.readline, b""):
                self.err.append(ANSI.sub("", raw.decode("utf-8", "replace")).rstrip()[:300])
                del self.err[:-60]
        except (OSError, ValueError):
            pass

    def _send(self, msg):
        try:
            self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise McpError(f"写不进去：{exc}") from None

    def request(self, method, params=None, timeout=60):
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        end = time.time() + timeout
        with self._cv:
            while rid not in self._replies:
                if self.proc.poll() is not None:
                    raise McpError(f"进程已退出（退出码 {self.proc.returncode}）")
                left = end - time.time()
                if left <= 0:
                    raise McpError(f"{method} 等了 {timeout} 秒没有回应")
                self._cv.wait(min(left, 1.0))
            msg = self._replies.pop(rid)
        if "error" in msg:
            e = msg["error"] if isinstance(msg["error"], dict) else {"message": str(msg["error"])}
            raise McpError(f"{e.get('message')}（{e.get('code')}）")
        return msg.get("result") or {}

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def tool(self, name, arguments, timeout=90):
        """调用一个工具，返回 (文字, 图片字节数, 是否出错)。"""
        text, images, bad = self.tool_full(name, arguments, timeout)
        return text, sum(len(d) * 3 // 4 for d, _ in images), bad

    def tool_full(self, name, arguments, timeout=90):
        """调用一个工具，返回 (文字, [(图片的 base64, 类型)], 是否出错)。"""
        res = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        text, images = [], []
        for c in res.get("content") or []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "text":
                text.append(str(c.get("text") or ""))
            elif c.get("type") == "image":
                images.append((c.get("data") or "", str(c.get("mimeType") or "")))
        return "\n".join(text), images, bool(res.get("isError"))

    def close(self):
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kill_tree(self.proc)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def _stats(times, errors, extra=None):
    ok = sorted(times)
    out = {"n": len(times) + len(errors), "ok": len(times), "ms": [int(t * 1000) for t in times]}
    if ok:
        out.update(min_ms=int(ok[0] * 1000), median_ms=int(ok[len(ok) // 2] * 1000), max_ms=int(ok[-1] * 1000))
    if errors:
        out["error"] = clean(errors[0], 600)
    out.update(extra or {})
    return out


def _measure(fn, n, budget=120.0):
    """把 fn 跑 n 次，记下每次用时。fn 返回 None 算成功，返回文字算失败。总用时超过 budget 秒就不再继续。"""
    times, errors, start = [], [], time.time()
    for _ in range(n):
        t0 = time.time()
        try:
            err = fn()
        except Exception as exc:   # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        if err:
            errors.append(str(err))
            if len(errors) >= 3 and not times:
                break
        else:
            times.append(time.time() - t0)
        if time.time() - start > budget:
            break
    return times, errors


def _ui_dump(serial):
    """用 adb 读当前界面结构（XML 文本）。读不到时返回空串。"""
    code, out = adb("exec-out", "uiautomator", "dump", "/dev/tty", serial=serial, timeout=40)
    i = out.find("<?xml")
    if code == 0 and i >= 0 and "<hierarchy" in out:
        return out[i:out.rfind(">") + 1]
    code, out = adb("shell", "uiautomator", "dump", "/sdcard/zhice_dump.xml", serial=serial, timeout=40)
    if code != 0:
        return ""
    code, out = adb("exec-out", "cat", "/sdcard/zhice_dump.xml", serial=serial, timeout=20)
    return out if code == 0 and "<hierarchy" in out else ""


def _ui_node(xml_text, res_id):
    """从界面结构里找出某个控件：返回 {text, bounds(中心点)}，找不到返回 None。"""
    m = re.search(r"<node\b[^>]*\bresource-id=\"" + re.escape(res_id) + r"\"[^>]*>", xml_text or "")
    if not m:
        return None
    tag = m.group(0)
    t = re.search(r"\btext=\"([^\"]*)\"", tag)
    b = re.search(r"\bbounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"", tag)
    import html as _html
    return {"text": _html.unescape(t.group(1)) if t else "", "xy": ((int(b.group(1)) + int(b.group(3))) // 2, (int(b.group(2)) + int(b.group(4))) // 2) if b else None}


def _foreground(serial):
    """前台应用的包名，两种读法：(dumpsys activity 的结果, dumpsys window 的结果, 原文片段)。"""
    code, out = adb("shell", "dumpsys", "activity", "activities", serial=serial, timeout=20)
    lines = [ln.strip() for ln in out.splitlines() if re.search(r"topResumedActivity|mResumedActivity|ResumedActivity:", ln)] if code == 0 else []
    m = re.search(r"\b([A-Za-z][\w.]*)/[\w.$]+", lines[0]) if lines else None
    code2, out2 = adb("shell", "dumpsys", "window", serial=serial, timeout=20)
    focus = [ln.strip() for ln in out2.splitlines() if "mCurrentFocus" in ln] if code2 == 0 else []
    m2 = re.search(r"\b([A-Za-z][\w.]*)/[\w.$]+", focus[0]) if focus else None
    return (m.group(1) if m else ""), (m2.group(1) if m2 else ""), {"activity": lines[:2], "window": focus[:2]}


def _arg_for(schema, *names):
    props = (schema or {}).get("properties") or {}
    return next((n for n in names if n in props), "")


def device_probe(aid, args):
    """见本节开头的说明。结果是一份可以直接读的报告；每一项失败了都记下原因，继续做后面的。"""
    started = time.time()
    rep = {"version": VERSION, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "notes": [], "timing": {}, "steps": []}
    state = {"text": "准备中", "last": 0.0}
    stop_beat = threading.Event()

    def report(status="running"):
        rep["took_s"] = round(time.time() - started, 1)
        try:
            (call_retry if status != "running" else call)("POST", f"/node/actions/{aid}/result", body={"status": status, "result": {"text": state["text"], "probe": rep}}, timeout=30)
        except Exception as exc:   # noqa: BLE001
            log("  交回探测进度失败：", exc)

    def step(text):
        state["text"] = text
        rep["steps"].append(f"{int(time.time() - started)}s {text}")
        log("  探测：", text)
        report()

    def beat():        # 探测要几分钟，期间不领任务；定时交一次进度，平台据此知道助手还在
        while not stop_beat.wait(20):
            report()
    threading.Thread(target=beat, daemon=True).start()
    mcp = None
    workdir = os.path.join(WORK, "probe")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir, exist_ok=True)
    try:
        # ---------------------------------------------------------------- 设备和工具
        step("检查设备和工具")
        devs = [d for d in list_devices(fresh=True) if d.get("state") == "online"]
        want = str(args.get("serial") or "")
        dev = next((d for d in devs if d["serial"] == want), None) if want else (devs[0] if devs else None)
        if not dev:
            raise RuntimeError("没有可用的设备：请先启动模拟器或连接手机，等这台电脑的状态里出现设备后再试")
        serial = dev["serial"]
        rep["device"] = {k: dev.get(k) for k in ("serial", "brand", "model", "os_version", "sdk", "screen", "emulator")}
        rep["tools"] = {"maestro": tool_version("maestro") if have("maestro") else "", "java": java_major(), "adb": (adb("version", timeout=15)[1].splitlines() or [""])[0][:80],
                        "os": f"{platform.system()} {platform.release()} {platform.machine()}", "python": platform.python_version()}
        if not have("maestro"):
            rep["notes"].append("没有找到 Maestro：只做 adb 部分")

        # ---------------------------------------------------------------- 安装靶场应用
        step("安装靶场应用「但问商城」")
        spec = args.get("apk") if isinstance(args.get("apk"), dict) else {}
        pkg = str(spec.get("package") or RANGE_APP)
        if not re.match(r"^[\w.]+$", pkg):
            raise RuntimeError("靶场应用的包名不对")
        path = str(spec.get("path") or "")
        if not re.match(r"^/range/mobile/[\w.]+$", path) or not spec.get("sha256"):       # 只从平台自己的靶场地址下载，并且必须带校验值
            raise RuntimeError("平台没有给出靶场应用的下载位置")
        err, note = install_app(serial, {"apk": f"{API}/v1{path}", "sha256": spec["sha256"]}, workdir)
        rep["app"] = {"package": pkg, "wanted": spec.get("version") or "", "installed": app_version(serial, pkg), "note": note, "error": err}
        if not rep["app"]["installed"]:
            raise RuntimeError(err or "靶场应用没有装上")

        def launch():
            adb("shell", "am", "force-stop", pkg, serial=serial, timeout=20)
            code, out = adb("shell", "am", "start", "-n", f"{pkg}/.MainActivity", "--es", "scene", "s0", "--es", "reset", "1", serial=serial, timeout=40)
            time.sleep(PROBE_SETTLE)
            return code, out
        code, out = launch()
        rep["app"]["launch"] = clean(out, 400)

        # ---------------------------------------------------------------- 前台应用
        step("检查能不能读到前台应用")
        fg = {"samples": []}

        def sample(label, expect):
            t0 = time.time()
            a, w, raw = _foreground(serial)
            fg["samples"].append({"when": label, "expect": expect, "activity": a, "window": w, "ms": int((time.time() - t0) * 1000), "raw": raw})
        sample("靶场应用在前台", pkg)
        adb("shell", "input", "keyevent", "3", serial=serial, timeout=20)       # 主页键
        time.sleep(PROBE_SETTLE)
        sample("按了主页键", "桌面")
        adb("shell", "am", "start", "-a", "android.settings.SETTINGS", serial=serial, timeout=30)
        time.sleep(PROBE_SETTLE)
        sample("打开了系统设置", "com.android.settings")
        launch()
        sample("回到靶场应用", pkg)
        s0, s1, s2, s3 = fg["samples"]
        for key in ("activity", "window"):
            fg[key + "_ok"] = bool(s0[key] == pkg and s3[key] == pkg and s1[key] and s1[key] != pkg and s2[key] and s2[key] != pkg)
        rep["foreground"] = fg

        # ---------------------------------------------------------------- 直接用 adb
        step("直接用 adb：读界面、截图、点击（各 10 次）")
        xml0 = _ui_dump(serial)
        rep["samples"] = {"adb_hierarchy_chars": len(xml0), "adb_hierarchy": xml0[:6000]}
        tab_sms, tab_pwd = _ui_node(xml0, f"{pkg}:id/tab_sms"), _ui_node(xml0, f"{pkg}:id/tab_password")
        rep["app"]["login_page_seen"] = bool(tab_sms and tab_pwd)
        timing = rep["timing"]
        t, e = _measure(lambda: None if _ui_dump(serial) else "读不到界面结构", 10)
        timing["adb_dump"] = _stats(t, e)
        shot = {"bytes": 0}

        def adb_shot():
            try:
                r = subprocess.run([shutil.which("adb") or "adb", "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=40, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as exc:
                return str(exc)
            shot["bytes"] = len(r.stdout)
            return None if r.returncode == 0 and r.stdout[:4] == b"\x89PNG" else "截图失败"
        t, e = _measure(adb_shot, 10)
        timing["adb_screenshot"] = _stats(t, e, {"bytes": shot["bytes"]})
        if tab_sms and tab_sms["xy"] and tab_pwd and tab_pwd["xy"]:
            flip = {"i": 0}

            def adb_tap():
                x, y = (tab_sms if flip["i"] % 2 == 0 else tab_pwd)["xy"]
                flip["i"] += 1
                code, out = adb("shell", "input", "tap", str(x), str(y), serial=serial, timeout=20)
                return None if code == 0 else out
            t, e = _measure(adb_tap, 10)
            timing["adb_tap"] = _stats(t, e)
        else:
            timing["adb_tap"] = {"n": 0, "ok": 0, "error": "界面结构里没有找到登录页的两个页签"}
        report()

        # ---------------------------------------------------------------- 中文输入
        def field_text():
            n = _ui_node(_ui_dump(serial), f"{pkg}:id/input_username")
            return n["text"] if n else None

        def focus_field():
            launch()
            n = _ui_node(_ui_dump(serial), f"{pkg}:id/input_username")
            if n and n["xy"]:
                adb("shell", "input", "tap", str(n["xy"][0]), str(n["xy"][1]), serial=serial, timeout=20)
                time.sleep(PROBE_SETTLE / 2)
            return bool(n)
        zh = "测试员小王"
        rep["chinese"] = {"wanted": zh, "methods": {}}
        step("中文输入：adb 的几种办法")
        if focus_field():
            code, out = adb("shell", "input", "text", "abc123", serial=serial, timeout=20)
            rep["chinese"]["methods"]["adb_input_ascii"] = {"got": field_text(), "ok": field_text() == "abc123", "output": clean(out, 300)}
            focus_field()
            code, out = adb("shell", "input", "text", zh, serial=serial, timeout=20)
            got = field_text()
            rep["chinese"]["methods"]["adb_input_text"] = {"got": got, "ok": got == zh, "output": clean(out, 300)}
            code, out = adb("shell", "cmd", "clipboard", "help", serial=serial, timeout=20)
            rep["chinese"]["clipboard_cmd"] = clean(out, 500)
        else:
            rep["chinese"]["error"] = "没有找到用户名输入框"

        # ---------------------------------------------------------------- Maestro：每次重新启动
        flow3 = f"appId: {pkg}\n---\n- tapOn:\n    id: \"tab_sms\"\n- tapOn:\n    id: \"tab_password\"\n- assertVisible: \"登录\"\n"
        flow1 = [f"appId: {pkg}\n---\n- tapOn:\n    id: \"tab_sms\"\n", f"appId: {pkg}\n---\n- tapOn:\n    id: \"tab_password\"\n"]
        flow_zh = f"appId: {pkg}\n---\n- tapOn:\n    id: \"input_username\"\n- inputText: \"{zh}\"\n"
        flow_paste = f"appId: {pkg}\n---\n- copyTextFrom:\n    id: \"app_title\"\n- tapOn:\n    id: \"input_username\"\n- pasteText\n"

        def cli_flow(text, name="probe.yaml", timeout=240):
            path = os.path.join(workdir, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            try:
                r = subprocess.run([shutil.which("maestro") or "maestro", "--device", serial, "test", path], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, cwd=workdir)
            except subprocess.TimeoutExpired:
                return f"{timeout} 秒没有跑完"
            except OSError as exc:
                return str(exc)
            return None if r.returncode == 0 else clean((r.stdout + r.stderr).decode("utf-8", "replace"), 800)

        if have("maestro"):
            step("Maestro（每次重新启动）：执行一段 3 步的流程，3 次")
            launch()
            t, e = _measure(lambda: cli_flow(flow3), 3, budget=400)
            timing["cli_flow3"] = _stats(t, e)
            step("中文输入：Maestro 的 inputText 和 pasteText")
            launch()
            err = cli_flow(flow_zh, "zh.yaml")
            got = field_text()
            rep["chinese"]["methods"]["maestro_inputText"] = {"got": got, "ok": got == zh, "error": err or ""}
            launch()
            err = cli_flow(flow_paste, "paste.yaml")
            got = field_text()
            rep["chinese"]["methods"]["maestro_copy_paste"] = {"got": got, "ok": got == "但问商城", "wanted": "但问商城", "error": err or ""}
            report()

        # ---------------------------------------------------------------- Maestro：常驻模式
        if have("maestro"):
            step("启动 Maestro 的常驻模式（maestro mcp）")
            info = rep["mcp"] = {"started": False}
            try:
                r = subprocess.run([shutil.which("maestro") or "maestro", "mcp", "--help"], capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
                info["help"] = clean((r.stdout + r.stderr).decode("utf-8", "replace"), 1500)
            except (OSError, subprocess.SubprocessError) as exc:
                info["help"] = str(exc)
            try:
                t0 = time.time()
                mcp = Mcp(["maestro", "mcp"])
                init = mcp.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "deeptutor-node", "version": VERSION}}, timeout=120)
                mcp.notify("notifications/initialized")
                info.update(started=True, start_ms=int((time.time() - t0) * 1000), protocol=init.get("protocolVersion"), server=init.get("serverInfo"),
                            capabilities=sorted((init.get("capabilities") or {}).keys()), instructions=clean(str(init.get("instructions") or ""), 1500))
                tools = mcp.request("tools/list", timeout=60).get("tools") or []
                info["tools"] = [{"name": str(x.get("name")), "description": clean(str(x.get("description") or ""), 500), "schema": x.get("inputSchema") or {}} for x in tools if isinstance(x, dict)][:40]
            except McpError as exc:
                info["error"] = str(exc)
            if mcp:
                info["stderr"] = list(mcp.err[-15:])
                info["stdout_noise"] = mcp.noise[:10]
            report()
            by_name = {x["name"]: x for x in info.get("tools") or []}

            def with_device(tool, more=None):
                a = dict(more or {})
                k = _arg_for(tool["schema"], "device_id", "deviceId", "device", "udid", "serial")
                if k:
                    a[k] = serial
                return a

            def mcp_call(tool, arguments, keep=None, timeout=120):
                text, image, bad = mcp.tool(tool["name"], arguments, timeout=timeout)
                if keep is not None:
                    keep.update(text=text, image=image)
                return clean(text, 800) if bad else None

            if info.get("started") and by_name:
                step("常驻模式：读界面、截图、点击、执行流程（各 10 次）")
                launch()
                if "list_devices" in by_name:
                    keep = {}
                    t, e = _measure(lambda: mcp_call(by_name["list_devices"], {}, keep), 1)
                    info["list_devices"] = {**_stats(t, e), "text": clean(keep.get("text", ""), 1200)}
                tool = by_name.get("inspect_screen") or by_name.get("inspect_view_hierarchy")
                if tool:
                    keep = {}
                    t, e = _measure(lambda: mcp_call(tool, with_device(tool), keep), 10)
                    timing["mcp_inspect"] = _stats(t, e, {"tool": tool["name"], "chars": len(keep.get("text", ""))})
                    rep["samples"]["mcp_hierarchy"] = keep.get("text", "")[:6000]
                else:
                    rep["notes"].append("常驻模式里没有找到读界面的指令")
                tool = by_name.get("take_screenshot")
                if tool:
                    keep = {}
                    t, e = _measure(lambda: mcp_call(tool, with_device(tool), keep), 10)
                    timing["mcp_screenshot"] = _stats(t, e, {"tool": tool["name"], "bytes": keep.get("image", 0), "text": clean(keep.get("text", ""), 200)})
                runner = by_name.get("run") or by_name.get("run_flow")
                ykey = _arg_for(runner["schema"], "yaml", "flow_yaml", "flow", "commands") if runner else ""
                if runner and ykey:
                    info["run_with"] = {"tool": runner["name"], "arg": ykey}
                    flip = {"i": 0}

                    def mcp_tap():
                        flip["i"] += 1
                        return mcp_call(runner, with_device(runner, {ykey: flow1[flip["i"] % 2]}), timeout=180)
                    t, e = _measure(mcp_tap, 10)
                    timing["mcp_tap_via_flow"] = _stats(t, e, {"tool": runner["name"]})
                    t, e = _measure(lambda: mcp_call(runner, with_device(runner, {ykey: flow3}), timeout=180), 10)
                    timing["mcp_flow3"] = _stats(t, e, {"tool": runner["name"]})
                    # 不带 appId 头的写法能不能用（决定对话里一步一步操作时怎么发）
                    bare = "- tapOn:\n    id: \"tab_sms\"\n"
                    t, e = _measure(lambda: mcp_call(runner, with_device(runner, {ykey: bare}), timeout=180), 1)
                    info["bare_commands"] = _stats(t, e)
                    launch()
                    keep = {}
                    t, e = _measure(lambda: mcp_call(runner, with_device(runner, {ykey: flow_zh}), keep, timeout=180), 1)
                    got, how = field_text(), "adb"
                    insp = by_name.get("inspect_screen") or by_name.get("inspect_view_hierarchy")
                    if got is None and insp:      # 常驻模式占着系统的界面读取通道时 adb 读不到：用它自己读
                        try:
                            hit = _tree_find(json.loads(mcp.tool(insp["name"], with_device(insp), timeout=60)[0]), f"{pkg}:id/input_username")
                            got, how = (str(hit.get("txt") or "") if hit else None), "inspect_screen"
                        except (McpError, ValueError):
                            pass
                    rep["chinese"]["methods"]["mcp_inputText"] = {"got": got, "ok": got == zh, "read_with": how, "error": (e or [""])[0][:600]}
                    # 故意失败一次：看失败时返回什么（对话里要靠它判断哪一步错了）
                    keep = {}
                    t, e = _measure(lambda: mcp_call(runner, with_device(runner, {ykey: f"appId: {pkg}\n---\n- assertVisible: \"这段文字不存在\"\n"}), keep, timeout=180), 1)
                    info["failure_sample"] = {**_stats(t, e), "text": clean(keep.get("text", ""), 1200)}
                else:
                    rep["notes"].append("常驻模式里没有找到能执行一段流程的指令")
                tool = by_name.get("tap_on")
                if tool:
                    flip = {"i": 0}

                    def mcp_tap_on():
                        flip["i"] += 1
                        a = with_device(tool)
                        k = _arg_for(tool["schema"], "id", "text")
                        a[k or "id"] = ("tab_sms", "tab_password")[flip["i"] % 2] if k != "text" else ("验证码登录", "密码登录")[flip["i"] % 2]
                        return mcp_call(tool, a)
                    t, e = _measure(mcp_tap_on, 10)
                    timing["mcp_tap_on"] = _stats(t, e)
                info["stderr"] = list(mcp.err[-15:])
        adb("shell", "am", "force-stop", pkg, serial=serial, timeout=20)
        state["text"] = "探测完成"
        rep["steps"].append(f"{int(time.time() - started)}s 完成")
        status = "done"
    except Exception as exc:   # noqa: BLE001
        rep["error"] = f"{type(exc).__name__}: {exc}" if not isinstance(exc, RuntimeError) else str(exc)
        state["text"] = "探测没有做完：" + str(exc)
        status = "failed"
        log("  探测失败：", exc)
    finally:
        stop_beat.set()
        if mcp:
            mcp.close()
        shutil.rmtree(workdir, ignore_errors=True)
    rep["took_s"] = round(time.time() - started, 1)
    res = {"text": state["text"], "probe": rep}
    if status == "failed":
        res["error"] = rep.get("error", "")
    return status, res


# --------------------------------------------------------------------------- 设备会话（1.5.0）
# 平台上有人开了一个「设备会话」时，助手为它常驻一个 Maestro 进程（maestro mcp），一步一步执行平台发来的基本动作：
#   inspect 读界面 / screenshot 截图 / run 执行一小段 Maestro 流程（点击、输入等都翻译成流程）
# 规矩：
#   - 范围锁：每一步之前先看前台应用。不是这次会话的应用（或系统的权限弹窗）就拒绝——不读、不截图、不操作。
#   - 流程由平台生成并检查过；这里再查一遍：开头必须是这次会话的 appId，不能有执行脚本、读写本机文件、操作别的应用的命令。
#   - 界面结构里系统状态栏那部分（通知图标等）在本机就去掉，不上传。
#   - 会话开着时这台电脑不领回归任务；闲置太久或平台说结束就关掉进程。
SESSION_PERMISSION_UI = ("com.android.permissioncontroller", "com.google.android.permissioncontroller")      # 系统的权限弹窗：应用自己触发的，允许操作
_FLOW_DENY = re.compile(r"^[\s\-]*[\"']?(runScript|evalScript|startRecording|stopRecording|takeScreenshot|addMedia|setLocation|travel|setAirplaneMode|toggleAirplaneMode|clearKeychain|"
                        r"assertWithAI|assertNoDefectsWithAI|extractTextWithAI|onFlowStart|onFlowComplete|jsEngine|ext|env|file)[\"']?\s*(:|$)", re.M)
_sessions = {}
_sessions_lock = threading.Lock()


def flow_guard(text, app_id):
    """平台发来的流程再查一遍。返回不通过的原因，没问题返回空串。"""
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != f"appId: {app_id}" or lines[1].strip() != "---":
        return "流程开头不是这次会话的应用"
    body = "\n".join(lines[2:])
    m = _FLOW_DENY.search(body)
    if m:
        return f"设备会话里不能用这个命令：{m.group(1)}"
    # runFlow 只允许「带条件的一组内联命令」（when: visible / notVisible + commands）：不能引用电脑上的文件，条件里不能写表达式
    if re.search(r"^[\s\-]*[\"']?runFlow[\"']?[ \t]*:[ \t]*[^\s#]", body, re.M):
        return "设备会话里 runFlow 不能引用文件"
    if re.search(r"^[\s\-]*[\"']?true[\"']?\s*:", body, re.M):
        return "设备会话里 runFlow 的条件不能写表达式"
    for v in re.findall(r"^[\s\-]*[\"']?appId[\"']?\s*:\s*(.*)$", body, re.M):
        if v.strip().strip("\"'") != app_id:
            return f"流程里出现了别的应用：{v.strip()[:80]}"
    if "${" in re.sub(r"\$\{[A-Z_][A-Z0-9_]*\}", "", body):
        return "流程里不能有 ${…} 表达式"
    for v in re.findall(r"^[\s\-]*[\"']?pressKey[\"']?\s*:\s*(.*)$", body, re.M):
        if v.strip().strip("\"'").lower() not in ("enter", "backspace", "back", "tab"):
            return "设备会话里不能按这个键"
    return ""


def flow_with_vars(text, values):
    """把 ${名字} 的值交给 Maestro：写进流程开头的 env（Maestro 自己替换）。值按 JSON 字符串写，引号、冒号、换行都不会破坏 YAML。"""
    names = [k for k in dict.fromkeys(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)\}", text)) if k in values]
    if not names:
        return text
    head, _, body = text.partition("\n---\n")
    return head + "\nenv:\n" + "".join(f"  {k}: {json.dumps(str(values[k]), ensure_ascii=False)}\n" for k in names) + "---\n" + body


def mask_deep(value, masks):
    if not masks:
        return value
    if isinstance(value, str):
        for m in masks:
            value = value.replace(m, "***")
        return value
    if isinstance(value, list):
        return [mask_deep(v, masks) for v in value]
    if isinstance(value, dict):
        return {k: mask_deep(v, masks) for k, v in value.items()}
    return value


def _fg_pkg(serial):
    """前台应用的包名；读不到返回空串。"""
    code, out = adb("shell", "dumpsys", "activity", "activities", serial=serial, timeout=20)
    for ln in out.splitlines() if code == 0 else []:
        if re.search(r"topResumedActivity|mResumedActivity|ResumedActivity:", ln):
            m = re.search(r"\b([A-Za-z][\w.]*)/[\w.$]+", ln)
            if m:
                return m.group(1)
    code, out = adb("shell", "dumpsys", "window", serial=serial, timeout=20)
    for ln in out.splitlines() if code == 0 else []:
        if "mCurrentFocus" in ln:
            m = re.search(r"\b([A-Za-z][\w.]*)/[\w.$]+", ln)
            if m:
                return m.group(1)
    return ""


def starts_clean(flow_text):
    """这段流程的第一条命令是不是「清数据再启动」（launchApp + clearState: true）。"""
    body = str(flow_text or "").split("\n---", 1)[-1].lstrip("\r\n")
    first = re.split(r"(?m)^(?=- )", body, maxsplit=2)
    first = next((t for t in first if t.strip()), "")
    return first.startswith("- launchApp") and bool(re.search(r"clearState:\s*true", first))


def stop_app(serial, pkg, wait=4.0):
    """结束应用，等它真的退到后台。
    一台模拟器上两轮实跑的记录：应用还在前台时紧接着「清数据再启动」，33 次里有 8 次启动不起来（系统说它在前台，屏幕上却一直是
    桌面，等 20 秒也不来）；应用不在前台时 17 次都正常。所以清数据启动之前先把它停掉。先停掉以后还会不会出现，还没有在真机上验证。"""
    if not re.match(r"^[A-Za-z][\w]*(\.[A-Za-z][\w]*)+$", pkg or ""):
        return 0
    t0 = time.time()
    adb("shell", "am", "force-stop", pkg, serial=serial, timeout=15)
    end = time.time() + wait
    while time.time() < end and _fg_pkg(serial) == pkg:
        time.sleep(0.2)
    time.sleep(0.4)
    return int((time.time() - t0) * 1000)


def _tree_prune(node):
    """界面结构瘦身：去掉系统状态栏 / 导航栏（里面有别的应用的通知），去掉没有任何信息的空容器。"""
    if not isinstance(node, dict):
        return None
    rid = str(node.get("rid") or "")
    if rid.startswith("com.android.systemui:") or rid in ("android:id/navigationBarBackground", "android:id/statusBarBackground"):
        return None
    kids = [k for k in (_tree_prune(c) for c in node.get("c") or []) if k]
    out = {k: v for k, v in node.items() if k != "c"}
    if isinstance(out.get("txt"), str) and _PWD_DOTS.match(out["txt"]):       # 密码框：系统会把刚输入的最后一个字明着显示一会儿，读界面时正好读到
        out["txt"], out["pwd"] = "•" * len(out["txt"]), True
    if kids:
        out["c"] = kids
    elif not any(out.get(k) for k in ("rid", "txt", "a11y", "hint", "clickable", "val")):
        return None
    return out


_PWD_DOTS = re.compile(r"^[\u2022\u25cf]+[^\u2022\u25cf]?$")
_IME_HINT = ("inputmethod", "keyboard", ".ime", "sogou", "baidu.input", "iflytek", "pinyin")


def _same_app(pkg, app):
    """控件 id 里的包名算不算这个应用的：一样，或者一个是另一个的前缀（com.foo 和 com.foo.debug）。"""
    return pkg == app or app.startswith(pkg + ".") or pkg.startswith(app + ".")


def _tree_windows(elements, app):
    """只留下这个应用自己的窗口。真机上读回来的界面，最外面一个根、每个窗口一个子节点：应用的窗口、输入法的窗口（上百个按键）、
    以及刚切换应用时还没退场的上一个应用的窗口。凡是带着别的应用的控件 id 的窗口整个丢掉。
    返回 (留下的窗口, {"own": 有没有这个应用的控件, "keyboard": 输入法开着, "foreign": [丢掉的包名]})。"""
    wins = []
    for e in elements or []:
        if isinstance(e, dict):
            wins += [c for c in e.get("c") or [] if isinstance(c, dict)] if not e.get("b") and not e.get("cls") and not e.get("rid") else [e]
    kept, note = [], {"own": False, "keyboard": False, "foreign": []}
    for w in wins:
        pkgs, ime, stack = set(), False, [w]
        while stack:
            n = stack.pop()
            stack.extend(c for c in n.get("c") or [] if isinstance(c, dict))
            rid = str(n.get("rid") or "")
            if rid.startswith("android:id/input_method"):
                ime = True
            elif ":" in rid and not rid.startswith(("android:", "com.android.systemui:")):
                pkgs.add(rid.split(":", 1)[0])
        other = sorted(p for p in pkgs if not _same_app(p, app) and p not in SESSION_PERMISSION_UI)
        if other or (ime and not any(_same_app(p, app) for p in pkgs)):
            if ime or any(h in p for p in other for h in _IME_HINT):
                note["keyboard"] = True
            else:
                note["foreign"] += [p for p in other if p not in note["foreign"]]
            continue
        w = _tree_prune(w)
        if w:
            kept.append(w)
            note["own"] = note["own"] or any(_same_app(p, app) for p in pkgs)
    return kept, note


def _focus_pkg(serial):
    """拿着输入焦点的窗口是哪个应用的（比「前台 Activity」晚一步：窗口真的显示出来才会变）。读不到返回空串。"""
    code, out = adb("shell", "dumpsys", "window", serial=serial, timeout=20)
    for ln in out.splitlines() if code == 0 else []:
        if "mCurrentFocus" in ln:
            m = re.search(r"\b([A-Za-z][\w.]*)/[\w.$]+", ln)
            return m.group(1) if m else ""
    return ""


def _tree_find(tree, rid):
    """在界面结构里按 resource-id 找一个控件。"""
    stack = [tree]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            if n.get("rid") == rid:
                return n
            stack.extend(n.get("c") or [])
            stack.extend(n.get("elements") or [])
        elif isinstance(n, list):
            stack.extend(n)
    return None


class DeviceSession(threading.Thread):
    def __init__(self, spec):
        super().__init__(daemon=True, name=f"session-{str(spec.get('id'))[:8]}")
        self.id, self.serial, self.app = str(spec["id"]), str(spec.get("serial") or ""), str(spec.get("app_id") or "")
        self.apk = spec.get("apk") if isinstance(spec.get("apk"), dict) else None
        self.idle = max(60.0, min(7200.0, float(spec.get("idle") or 720)))
        self.mcp, self.pick, self.last = None, {}, time.time()
        self.later, self.uploader = None, None
        self.masks = set()               # 这个会话里用过的密钥值：回传的界面结构和报错里出现的地方打码
        self.workdir = os.path.join(WORK, "session-" + re.sub(r"\W", "", self.id)[:16])

    # ---- 和平台说话
    def state(self, status, **more):
        try:
            return (call_retry if status in ("ready", "failed", "closed") else call)("POST", "/node/device/state", body={"session": self.id, "status": status, **more}, timeout=30) or {}
        except Exception as exc:   # noqa: BLE001
            log("  设备会话：报告状态失败：", exc)
            return {}

    # ---- 启动
    def open(self):
        if not re.match(r"^[A-Za-z][\w]*(\.[A-Za-z][\w]*)+$", self.app):
            raise RuntimeError("应用包名不对")
        if not have("maestro"):
            raise RuntimeError("这台电脑上没有找到 Maestro")
        if not any(d["serial"] == self.serial and d.get("state") == "online" for d in list_devices(fresh=True)):
            raise RuntimeError(f"设备 {self.serial} 不在线")
        os.makedirs(self.workdir, exist_ok=True)
        info = {"maestro": tool_version("maestro"), "app_version": app_version(self.serial, self.app)}
        if self.apk and re.match(r"^/range/mobile/[\w.]+$", str(self.apk.get("path") or "")) and self.apk.get("sha256") and info["app_version"] != (self.apk.get("version") or info["app_version"] or "-"):
            self.state("starting", step="安装靶场应用")
            err, note = install_app(self.serial, {"apk": f"{API}/v1{self.apk['path']}", "sha256": self.apk["sha256"]}, self.workdir)
            info["app_version"] = app_version(self.serial, self.app)
            if not info["app_version"]:
                raise RuntimeError(err or "靶场应用没有装上")
        if not info["app_version"]:
            raise RuntimeError(f"设备上没有安装 {self.app}。先把应用装到设备上再开会话")
        self.state("starting", step="启动 Maestro")
        t0 = time.time()
        init, err = None, ""
        for extra in (["--no-viewer"], []):          # 不启动 Maestro 自带的查看器（它会在本机开端口、下载视频编码库）；老版本不认识这个参数就不带
            self.mcp = Mcp(["maestro", "mcp"] + extra + [f"--working-dir={self.workdir}"])
            try:
                init = self.mcp.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "deeptutor-node", "version": VERSION}}, timeout=120)
                info["viewer"] = "off" if extra else "on"
                break
            except McpError as exc:
                err = f"{exc}；{' / '.join(self.mcp.err[-3:])}"[:600]
                self.mcp.close()
                self.mcp = None
        if init is None:
            raise RuntimeError(f"Maestro 的常驻模式启动不了：{err}")
        self.mcp.notify("notifications/initialized")
        tools = {str(x.get("name")): (x.get("inputSchema") or {}) for x in self.mcp.request("tools/list", timeout=60).get("tools") or [] if isinstance(x, dict)}
        dev = ("device_id", "deviceId", "device", "udid", "serial")
        for key, names in (("inspect", ("inspect_screen", "inspect_view_hierarchy")), ("shot", ("take_screenshot",)), ("run", ("run", "run_flow"))):
            name = next((n for n in names if n in tools), "")
            if not name:
                raise RuntimeError(f"这一版 Maestro 的常驻模式里没有需要的指令（{' / '.join(names)}），请升级 Maestro")
            self.pick[key] = (name, _arg_for(tools[name], *dev))
        self.pick["yaml"] = _arg_for(tools[self.pick["run"][0]], "yaml", "flow_yaml", "flow", "commands")
        if not self.pick["yaml"]:
            raise RuntimeError("这一版 Maestro 的常驻模式不能直接执行一段流程，请升级 Maestro")
        info["start_ms"] = int((time.time() - t0) * 1000)
        self.state("starting", step="连接设备")
        t0 = time.time()
        text, _, bad = self.tool("inspect", timeout=180)        # 第一次读界面会在设备上装好 Maestro 的驱动，要几秒
        if bad:
            raise RuntimeError(f"Maestro 连不上设备：{clean(text, 400)}")
        info["warmup_ms"] = int((time.time() - t0) * 1000)
        info["foreground"] = _fg_pkg(self.serial)
        return info

    def tool(self, key, more=None, timeout=120):
        name, dev_key = self.pick[key]
        args = dict(more or {})
        if dev_key:
            args[dev_key] = self.serial
        return self.mcp.tool_full(name, args, timeout=timeout)

    # ---- 一步
    def allowed(self, pkg):
        return pkg == self.app or pkg in SESSION_PERMISSION_UI

    def inspect(self, res, ms, settle=False):
        """读界面。只收这个应用自己的窗口：刚启动 / 刚切回来的头一两秒，「前台应用」已经是它了，屏幕上却还是上一个应用，
        这时读到的是别人的界面 —— 不要，等一下再读（最多约 4 秒；平时一次就过，不多花时间）。"""
        t0 = time.time()
        tries, last = (10 if settle else 4), ""
        for i in range(tries):
            if i:
                time.sleep(0.4)
            text, _, bad = self.tool("inspect")
            if bad:
                ms["inspect"] = int((time.time() - t0) * 1000)
                res["tree_error"] = clean(text, 400)
                return False
            try:
                doc = json.loads(text[text.index("{"):])
            except ValueError:
                doc = None
            if not isinstance(doc, dict) or not isinstance(doc.get("elements"), list):
                last = "这一版 Maestro 给的界面结构不是认识的格式"
                break
            kept, note = _tree_windows(doc["elements"], self.app)
            if kept and (note["own"] or _focus_pkg(self.serial) in ("", self.app) + SESSION_PERMISSION_UI):      # 没有任何控件 id 的界面（Flutter、游戏）：靠输入焦点在谁那里判断
                ms["inspect"] = int((time.time() - t0) * 1000)
                res["tree"] = {"elements": [{"c": kept}]}
                if note["keyboard"]:
                    res["keyboard"] = True
                if i:
                    res["tree_tries"] = i + 1
                return True
            last = (f"屏幕上还是别的应用的界面（{'、'.join(note['foreign'][:3])}）" if note["foreign"] else "应用的界面还没有显示出来") + "，没有读取"
        ms["inspect"] = int((time.time() - t0) * 1000)
        res["tree_error"] = last
        return False

    def shot(self, op, res, ms):
        import base64
        t0 = time.time()
        _, images, bad = self.tool("shot")
        raw = base64.b64decode(images[0][0]) if images and not bad else b""
        if raw[:4] != b"\x89PNG" and raw[:2] != b"\xff\xd8":          # 常驻模式没给图：退回 adb 截图
            r = subprocess.run([shutil.which("adb") or "adb", "-s", self.serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=40, stdin=subprocess.DEVNULL)
            raw = r.stdout if r.returncode == 0 else b""
        ms["shot"] = int((time.time() - t0) * 1000)
        if raw[:4] != b"\x89PNG" and raw[:2] != b"\xff\xd8":
            res["screen_error"] = "截图失败"
            return
        t0 = time.time()
        try:
            res["screen"] = call("POST", "/node/device/screen", raw=raw, query={"session": self.id, "op": op["id"]}, timeout=60)
        except Exception as exc:   # noqa: BLE001
            res["screen_error"] = f"画面没有传上去：{exc}"
        ms["upload"] = int((time.time() - t0) * 1000)

    def shot_or_later(self, op, res, ms):
        if op.get("shot") == "after":
            self.later = op                # 结果先交回去，画面随后补上（对话里专家不等画面）
        else:
            self.shot(op, res, ms)

    def shot_later(self):
        """交完结果以后补一张画面：截图在这里做（和下一步不会撞），上传放到后台。"""
        import base64
        op, self.later = self.later, None
        try:
            _, images, bad = self.tool("shot", timeout=40)
            raw = base64.b64decode(images[0][0]) if images and not bad else b""
        except Exception:   # noqa: BLE001
            return
        if raw[:4] != b"\x89PNG" and raw[:2] != b"\xff\xd8":
            return

        def up():
            try:
                call("POST", "/node/device/screen", raw=raw, query={"session": self.id, "op": op["id"]}, timeout=60)
            except Exception:   # noqa: BLE001
                pass
        if self.uploader and self.uploader.is_alive():       # 上一张还没传完：这张不传了（只要最新的，但不排队）
            return
        self.uploader = threading.Thread(target=up, daemon=True)
        self.uploader.start()

    def exec_op(self, op):
        values = {str(k): str(v) for k, v in (op.get("vars") or {}).items()} if isinstance(op.get("vars"), dict) else {}
        self.masks.update(v for v in values.values() if len(v) >= 4)
        status, res = self._exec_op(op, values)
        return status, mask_deep(res, sorted(self.masks, key=len, reverse=True))

    def _exec_op(self, op, values):
        t_all, ms, res = time.time(), {}, {}
        kind = op.get("kind")
        try:
            if not (kind == "run" and op.get("launch")):          # 启动应用那一步不用先看前台：它就是用来回到这个应用的
                t0 = time.time()
                fg = _fg_pkg(self.serial)
                ms["foreground"] = int((time.time() - t0) * 1000)
                only_back = kind == "run" and str(op.get("yaml") or "").strip() == f"appId: {self.app}\n---\n- back"      # 在别的应用里时允许按「返回」（多半就回来了）；别的都不行
                if not self.allowed(fg) and not only_back:
                    return "rejected", {"foreground": fg, "ms": {**ms, "total": int((time.time() - t_all) * 1000)},
                                        "error": f"现在前台是 {fg or '读不到'}，不是这次会话的应用 {self.app}。别的应用的界面不会被读取或操作；按「返回」或「启动应用」回到它"}
            ok = True
            if kind == "run":
                why = flow_guard(str(op.get("yaml") or ""), self.app)
                if why:
                    return "rejected", {"error": why, "ms": {"total": int((time.time() - t_all) * 1000)}}
                clean_start = bool(op.get("launch")) and starts_clean(op.get("yaml"))
                for attempt in (0, 1):
                    if clean_start:
                        ms["stop"] = ms.get("stop", 0) + stop_app(self.serial, self.app)
                    t0 = time.time()
                    text, _, bad = self.tool("run", {self.pick["yaml"]: flow_with_vars(op["yaml"], values)}, timeout=max(30, min(600, int(op.get("timeout") or 180))))
                    ms["run"] = ms.get("run", 0) + int((time.time() - t0) * 1000)
                    res["output"] = clean(text, 3000)
                    ok = not bad
                    res.pop("error", None)
                    res.pop("tree_error", None)
                    if bad:
                        res["error"] = clean(text, 600)
                    t0 = time.time()
                    res["foreground"] = _fg_pkg(self.serial)
                    ms["foreground_after"] = int((time.time() - t0) * 1000)
                    if not self.allowed(res["foreground"]):
                        res["left_app"] = True             # 这一步把人带出了应用：不读它的界面，下一步会被拦下
                    elif op.get("inspect", True):
                        self.inspect(res, ms, settle=bool(op.get("launch")))
                    # 清数据启动之后应用根本没有出来（系统说它在前台，屏幕上没有它的界面）：流程里后面的命令一条也没做成，重新启动再跑一次
                    if not (bad and clean_start and attempt == 0 and not res.get("left_app") and op.get("inspect", True) and "tree" not in res):
                        break
                    res["relaunched"] = 1
                    log("  设备会话：清数据启动后应用没有出来，重新启动再跑一次")
                if op.get("shot") and "tree" in res:               # 界面确认是这个应用的才截图
                    self.shot_or_later(op, res, ms)
            elif kind == "inspect":
                ok = self.inspect(res, ms)
                if not ok:
                    res["error"] = res.pop("tree_error", "读不到界面")
                res["foreground"] = fg
                if op.get("shot") and ok:
                    self.shot_or_later(op, res, ms)
            elif kind == "screenshot":
                probe = {}
                if self.inspect(probe, {}):                        # 截图前也确认屏幕上是这个应用
                    self.shot(op, res, ms)
                res["foreground"] = fg
                ok = "screen" in res
                if not ok:
                    res["error"] = res.get("screen_error") or probe.get("tree_error") or "截图失败"
            else:
                return "failed", {"error": "这个版本的助手不认识这种动作，请先更新助手"}
            ms["total"] = int((time.time() - t_all) * 1000)
            res["ms"] = ms
            return ("done" if ok else "failed"), res
        except McpError as exc:
            if self.mcp.proc.poll() is not None:
                raise
            return "failed", {"error": f"Maestro 没有回应：{exc}", "ms": {**ms, "total": int((time.time() - t_all) * 1000)}}

    def run(self):
        reason, fails = "", 0
        try:
            log(f"设备会话开始：{self.serial}，应用 {self.app}")
            info = self.open()
            if self.state("ready", info=info).get("status") != "ready":
                return
            log(f"  设备会话就绪（Maestro {info.get('maestro')}，启动 {info.get('start_ms')} ms，连接设备 {info.get('warmup_ms')} ms）")
            while not _stop.is_set():
                if time.time() - self.last > self.idle:
                    reason = "长时间没有操作"
                    break
                try:
                    # 平台最多让我们等 8 秒，所以 16 秒没有回答就是这次回答丢了（真机上见过：平台答了，助手没收到）。
                    # 早点放弃重来：平台会把没做的那一步再发一遍。
                    resp = call("POST", "/node/device/poll", body={"session": self.id, "wait": 8}, timeout=16) or {}
                    fails = 0
                except Exception as exc:   # noqa: BLE001
                    fails += 1
                    log(f"  设备会话：取下一步没有成功（{exc}），第 {fails} 次")
                    if fails >= 20:
                        reason = f"连不上平台：{exc}"
                        break
                    _stop.wait(min(10, fails))
                    continue
                for op in resp.get("ops") or []:
                    self.last = time.time()
                    self.later = None
                    status, res = self.exec_op(op)
                    call_retry("POST", "/node/device/result", tries=7, first=1, note="设备会话：交回结果", body={"op": op["id"], "status": status, "result": res}, timeout=20)
                    if self.later and status == "done":
                        self.shot_later()
                if resp.get("close"):
                    return
            reason = reason or "助手正在退出"
        except Exception as exc:   # noqa: BLE001
            log("  设备会话出错：", exc)
            self.state("failed", error=str(exc)[:900])
            return
        finally:
            if self.mcp:
                self.mcp.close()
            shutil.rmtree(self.workdir, ignore_errors=True)
            with _sessions_lock:
                _sessions.pop(self.id, None)
            log(f"设备会话结束：{self.serial}")
        self.state("closed", reason=reason)


def sessions_alive():
    with _sessions_lock:
        return [t for t in _sessions.values() if t.is_alive()]


def start_sessions(specs):
    for spec in specs or []:
        if not isinstance(spec, dict) or not spec.get("id"):
            continue
        with _sessions_lock:
            if spec["id"] in _sessions:
                continue
            t = _sessions[spec["id"]] = DeviceSession(spec)
        t.start()


def run_action(act):
    """平台让助手做的事。只有这几种，没有任意命令。"""
    kind, aid, args = act.get("type"), act.get("id"), act.get("args") or {}
    log(f"收到动作：{kind}")
    if kind == "prepare":
        threading.Thread(target=prepare_tools, args=(aid, args), daemon=True).start()
        return
    res, status = {}, "done"
    try:
        if kind == "doctor":
            res = {"doctor": current_diag(force=True)}
        elif kind == "restart_adb":
            adb("kill-server", timeout=20)
            adb("start-server", timeout=30)
            time.sleep(2)
            res = {"doctor": current_diag(force=True)}
        elif kind == "logs":
            res = {"text": tail_log(500) or "（没有日志：助手不是以后台方式运行的）"}
            tray = tail_log(40, os.path.join(os.path.dirname(LOG_FILE), "tray.log"))
            if tray:
                res["text"] += "\n\n—— 通知区域图标（tray.log）——\n" + tray
            pairing = tail_log(40, os.path.join(os.path.dirname(LOG_FILE), "pair.log"))
            if pairing:
                res["text"] += "\n\n—— 接入过程（pair.log）——\n" + pairing
        elif kind == "update":
            res = self_update(force=True)
        elif kind == "probe":
            if sessions_alive():
                raise RuntimeError("有设备会话正开着，先结束会话再探测")
            status, res = device_probe(aid, args)
        else:
            raise RuntimeError("这个版本的助手不认识这个动作，请先更新助手")
    except Exception as exc:   # noqa: BLE001
        res, status = {"error": str(exc)}, "failed"
    try:
        call_retry("POST", f"/node/actions/{aid}/result", tries=3, body={"status": status, "result": res}, timeout=30)
    except Exception as exc:   # noqa: BLE001
        log("  交回动作结果失败：", exc)
    if res.get("restart"):
        _restart.set()
        _stop.set()


def main():
    global BUILTIN_ONLY
    argv = sys.argv[1:]
    if argv and argv[0] == "maestro-run":
        return maestro_run(argv[1:])
    if argv and argv[0] == "sample":
        return sample(argv[1:])
    if argv and argv[0] == "push":
        return push(argv[1:])
    if argv and argv[0] == "setup":
        return setup(argv[1:])
    if argv and argv[0] == "pair":
        return pair(argv[1:])
    if argv and argv[0] == "tray":
        try:
            return tray_main()
        except Exception as exc:   # noqa: BLE001
            log("托盘：", exc)
            return 1
    if argv and argv[0] == "stop":
        stopped = stop_service()
        if "--quiet" not in argv:
            ui_say("DeepTutor 助手已退出。需要时在「开始」菜单里点「打开 DeepTutor」，或重新登录 Windows，它会再启动。" if stopped else "DeepTutor 助手没有在运行。")
        return 0
    if argv and argv[0] == "open":
        # 「打开 DeepTutor」：助手没在运行就先把它启动起来（它没有自己的窗口，界面就是网页上这台电脑的状态），再打开网页
        import webbrowser
        can_run = bool(API and (TOKEN or CONF.get("pairing")))
        register_link(True)
        if can_run and not running_pid():
            start_service()
        elif can_run and SELF_IS_INSTALLED:
            start_tray()        # 助手在运行、图标被关掉了：补一个（已经有的话，新的这个会自己退出）
        webbrowser.open(page_of(API, CONF.get("node_id", "") if TOKEN and not os.environ.get("DT_NODE_TOKEN") else "") if API else "https://github.com/HKUDS/DeepTutor")
        if not can_run:         # 没有接入（没接入过，或上一次接入没走完）：只打开网页会让人以为助手坏了，说清楚
            ui_say("这台电脑还没有接入DeepTutor，助手没有在运行。\n\n已经为你打开网页：在「接入我的电脑」里点「打开助手并接入」（助手已经装好，不用再下载），然后在网页上点「确认接入」。")
        return 0
    if argv and argv[0] == "uninstall":
        return uninstall()
    if "--doctor" in argv:
        return doctor(fix="--fix" in argv, as_json="--json" in argv)
    if "--version" in argv:
        print(VERSION)
        return 0
    if SERVICE:
        enter_service()
        if not acquire_lock(wait=20):
            log("已经有一个助手在运行，这一个退出")
            return 0
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: _stop.set())
    if SERVICE:
        watch_stop_flag()
        if PATH_ADDED:
            log("PATH 里补上了：", "；".join(PATH_ADDED))
        write_status("pairing" if not TOKEN else "starting")
        start_tray()
    if not TOKEN and API and CONF.get("pairing"):
        if not wait_pairing():
            return 3
    if not API or not TOKEN:
        print("请设置 DT_API_URL 和 DT_NODE_TOKEN（环境变量，或写在脚本同目录的 deeptutor-node.env 里）。先运行 --doctor 可以逐项检查。"
              "连手机的电脑建议改用平台页面上的「接入我的电脑」，不需要手工配置。", file=sys.stderr)
        return 2
    assist = not os.environ.get("DT_NODE_TOKEN") and bool(CONF.get("token"))
    os.makedirs(WORK, exist_ok=True)
    for old in os.listdir(WORK):                    # 上次异常退出留下的工作目录
        shutil.rmtree(os.path.join(WORK, old), ignore_errors=True)
    caps = capabilities()
    info = {"version": VERSION, "host": platform.node(), "os": f"{platform.system()} {platform.machine()}", "python": platform.python_version()}
    if assist:
        info["assistant"] = "service" if SERVICE else "foreground"
    if has_desktop():
        info["desktop"] = "yes"         # 有头执行只派给有桌面的节点
    if have("adb"):
        info["adb"] = "yes"
        info["maestro"] = tool_version("maestro") if have("maestro") else ""
        if "mobile" not in caps:      # 页面上据此说明为什么这台节点还不能跑移动端
            info["mobile_note"] = "没有安装 Maestro" if not have("maestro") else "没有已授权的设备在线"
    try:
        info["playwright"] = subprocess.run(["playwright", "--version"], capture_output=True, text=True, timeout=30).stdout.strip().replace("Version ", "") if have("playwright") else ""
    except (OSError, subprocess.SubprocessError):
        pass
    log(f"执行节点 {VERSION} 启动：平台 {API}，能力 {caps}" + ("（助手，后台运行）" if assist and SERVICE else "（助手）" if assist else ""))
    fails, poll, checked_update, auto_update, status = 0, POLL, 0.0, True, ""
    while not _stop.is_set():
        resp = {}
        try:
            if have("adb"):           # 设备随时会插拔：每次领任务前刷新（内部有 20 秒缓存；有人开着接入向导时每次都重新查）
                if poll <= 2:
                    list_devices(fresh=True)
                caps = capabilities()
                info.pop("mobile_note", None)
                info["adb"] = "yes"
                info["maestro"] = tool_version("maestro") if have("maestro") else ""
                if "mobile" not in caps:
                    info["mobile_note"] = "没有安装 Maestro" if not have("maestro") else "没有已授权的设备在线"
            body = {"capabilities": caps, "info": info, "devices": list_devices() if have("adb") else []}
            if sessions_alive():          # 有设备会话开着：这台电脑先不领回归任务（同一台设备上两个 Maestro 会打架）
                body["busy"] = True
            fp = ""
            if assist:                # 自检结果随轮询带上去（没变化就不带）
                report = current_diag()
                fp = diag_fp(report)
                if fp != _diag["sent"]:
                    body["doctor"] = report
            resp = call("POST", "/node/claim", body=body, timeout=30) or {}
            run = resp.get("run")
            if SERVICE and status != ("running" if run else "connected"):
                status = "running" if run else "connected"
                write_status(status)
            if fp:
                _diag["sent"] = "" if resp.get("need_doctor") and "doctor" not in body else fp
            fails = 0
        except urllib.error.HTTPError as e:
            if e.code == 401:
                log("节点令牌无效或节点已停用（在平台上被删除或停用了），60 秒后重试")
                if SERVICE and status != "rejected":
                    status = "rejected"
                    write_status(status)
                _stop.wait(60)
                continue
            run, fails = None, fails + 1
            log(f"领取任务失败：HTTP {e.code}")
        except Exception as exc:   # noqa: BLE001
            run, fails = None, fails + 1
            if fails in (1, 10) or fails % 60 == 0:
                log("连不上平台：", exc)
            if SERVICE and fails >= 3 and status != "offline":
                status = "offline"
                write_status(status)
        st = resp.get("settings") if isinstance(resp.get("settings"), dict) else None
        if assist and st is not None:
            auto_update = bool(st.get("auto_update", True))
            if bool(st.get("builtin_only")) != BUILTIN_ONLY:
                BUILTIN_ONLY = bool(st.get("builtin_only"))
                CONF["builtin_only"] = BUILTIN_ONLY
                save_conf(CONF)
                log("设置已变更：" + ("只用内置执行器" if BUILTIN_ONLY else "允许执行工程自定义的入口命令"))
        for act in resp.get("actions") or []:
            run_action(act)
        start_sessions(resp.get("device_sessions"))
        if run:
            log(f"领取到执行 #{run['seq']}（{run['project']['name']}，{run['kind']}，第 {run['version']} 版）")
            execute(run)
            status = ""
            if ONCE:
                break
            continue
        if ONCE:
            break
        if assist and SERVICE and auto_update and not fails and not sessions_alive() and resp.get("release") and resp["release"] != VERSION and time.time() - checked_update > 3600:
            checked_update = time.time()       # 平台上有新的节点程序：空闲时自己更新
            try:
                if self_update().get("restart"):
                    _restart.set()
                    break
            except Exception as exc:   # noqa: BLE001
                log("自动更新失败：", exc)
        try:
            poll = max(1.0, min(60.0, float(resp.get("poll") or POLL)))
        except (TypeError, ValueError):
            poll = POLL
        _stop.wait(min(60, poll * (1 + min(fails, 10))))
    for t in sessions_alive():          # 一次性模式（测试）：等开着的设备会话结束；正常退出时会话线程看到停止信号自己收尾
        t.join(timeout=600 if ONCE and not _stop.is_set() else 20)
    log("执行节点已停止")
    if _restart.is_set():
        release_lock()
        start_service()
    return 0


if __name__ == "__main__":
    sys.exit(main())
