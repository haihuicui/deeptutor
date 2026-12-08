"""失败用例的处理：同一个问题的识别（指纹）、按错误信息做的初步判断、连续失败的次数。

这里只有不查库的纯函数。初步判断是规则给出的，不是结论：它只说「从错误信息看更像哪一类、依据是什么」，
写入问题单的类别仍然只来自智测专家的归因或者人的确认。"""
import hashlib
import re
from typing import Optional

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", re.I)      # 执行编号、会话号、哈希：既有数字又有字母的长十六进制串
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def _norm(error: str, *, ids: bool) -> str:
    norm = first_line(error)
    if ids:
        norm = _HEX.sub("H", _UUID.sub("H", norm))
    norm = re.sub(r"\d+", "N", norm)
    return re.sub(r"([\"'`]).*?\1", "S", norm)[:200]


def fingerprint(case_key: str, error: str) -> str:
    """同一条用例、同一类错误算同一个问题。错误信息里会变的部分先抹掉再算：数字、引号里的内容，
    以及每次执行都不同的编号（工作目录里带的执行编号、会话号）。"""
    return hashlib.sha1(f"{case_key}|{_norm(error, ids=True)}".encode()).hexdigest()


def legacy_fingerprint(case_key: str, error: str) -> str:
    """2.25 及以前的算法：不认识十六进制编号，错误信息里带执行编号时每次执行都会算出一个新问题。只用来找出并合并这些重复。"""
    return hashlib.sha1(f"{case_key}|{_norm(error, ids=False)}".encode()).hexdigest()


def signature(error: str) -> str:
    """不带用例编号的错误特征：几条用例因为同一个原因失败时，它们的特征相同。"""
    norm = _norm(error, ids=True)
    return hashlib.sha1(norm.encode()).hexdigest()[:12] if norm else ""


def _grab(text: str, pattern: str, limit: int = 120) -> str:
    m = re.search(pattern, text, re.I | re.M)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:limit] if m else ""


_ENV = (
    (r"net::ERR_[A-Z_]+|ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|getaddrinfo|socket hang up|Connection refused|Name or service not known|"
     r"Max retries exceeded|ConnectTimeout|ReadTimeout|RemoteDisconnected", "连不上被测系统或网络不通"),
    (r"\b50[234]\b[^\n]{0,30}(Bad Gateway|Service Unavailable|Gateway Time-?out)|Bad Gateway|Service Unavailable|Gateway Time-?out", "被测系统的网关报错（502 / 503 / 504），服务可能没起来或正在重启"),
    (r"browserType\.launch|Executable doesn't exist|Host system is missing dependencies|Failed to launch|browser has been closed|Target crashed|Page crashed", "执行机上的浏览器没能启动或中途崩溃"),
    (r"device offline|no devices/emulators|device '[^']*' not found|adb: |error: closed|Unable to launch app|INSTALL_FAILED|emulator[^\n]{0,40}offline", "设备不在线，或者装不上、打不开应用"),
    (r"ENOSPC|No space left on device|Out of memory|Cannot allocate memory|heap out of memory", "执行机的磁盘或内存不够"),
)
_SCRIPT = (
    (r"No such file or directory|ENOENT", "脚本用到的文件在执行机上找不到"),
    (r"Cannot find module|ModuleNotFoundError|ImportError|command not found|is not recognized as an internal or external command|No module named", "脚本依赖的模块或命令在执行机上没有"),
    (r"SyntaxError|ReferenceError|is not defined|is not a function|Cannot read propert|AttributeError|NameError|IndentationError|Unexpected token", "脚本自身出错（语法或变量），还没有走到被测系统"),
    (r"strict mode violation", "定位同时命中了多个元素，脚本需要把定位写得更具体"),
    (r"Command failed", "脚本调用的外部命令失败"),
)
_DATA = (r"\b40[13]\b[^\n]{0,20}(Unauthorized|Forbidden)|Unauthorized|Forbidden|locked out|invalid (username|password|credentials)|already exists|duplicate key|"
         r"token (is )?(expired|invalid)|登录失败|账号或密码|已存在")


def diagnose(error: str, *, status: str = "failed", retries: int = 0, kind: str = "") -> dict:
    """按错误信息给出初步判断：{category, confidence: high|medium|low, rule, reason, detail}。

    category 与问题单的类别一致（product_defect / script_issue / environment / test_data / flaky / unknown）。
    规则故意保守：分不清时返回 unknown，不硬猜；判为产品缺陷的只是「候选」，要复现一次才算确认。"""
    text = _ANSI.sub("", error or "")
    head = first_line(text)[:160]
    if status == "flaky":
        return {"category": "flaky", "confidence": "high", "rule": "retry_passed", "reason": "同一次执行里先失败、重试后通过", "detail": head}
    if not text.strip():
        return {"category": "unknown", "confidence": "low", "rule": "no_error", "reason": "没有错误信息，需要看执行日志", "detail": ""}
    for pat, why in _ENV:
        m = re.search(pat, text, re.I)
        if m:
            return {"category": "environment", "confidence": "medium", "rule": "environment", "reason": why, "detail": m.group(0)[:120]}
    for pat, why in _SCRIPT:
        m = re.search(pat, text, re.I)
        if m:
            what = ""
            if "file" in pat or "ENOENT" in pat:
                what = _grab(text, r"(?:can't open file|open|stat|scandir|ENOENT[^'\n]*)\s*'([^'\n]+)'") or _grab(text, r"([^\s:'\"]+): No such file or directory")
            return {"category": "script_issue", "confidence": "medium", "rule": "script_error", "reason": why, "detail": what or m.group(0)[:120]}
    expected = _grab(text, r"^\s*Expected(?: pattern| string| substring| value)?:\s*(.+)$") or _grab(text, r"expected[:\s]+(.+?)(?:,|\s+(?:but|got|actual))")
    received = _grab(text, r"^\s*Received(?: pattern| string| value)?:\s*(.+)$") or _grab(text, r"(?:but got|got|actual)[:\s]+(.+)$")
    found = bool(re.search(r"locator resolved to|unexpected value|Received", text))
    waiting = bool(re.search(r"waiting for (locator|getBy|selector)|Timeout \d+ms exceeded|Element not found|No visible element|Assertion is false", text, re.I))
    if re.search(_DATA, text, re.I):
        return {"category": "test_data", "confidence": "low", "rule": "auth_or_data", "reason": "像是账号、权限或测试数据的问题（登录被拒，或者数据已经存在）", "detail": head}
    if (expected and received) or (re.search(r"expect\(", text) and found):
        pair = f"预期 {expected}，实际 {received}" if expected and received else head
        return {"category": "product_defect", "confidence": "medium", "rule": "assertion_mismatch",
                "reason": "断言不符：脚本走到了检查这一步，要检查的内容也找到了，但实际值与预期不同。更像是产品行为与用例预期不一致，复现一次才能确认", "detail": pair[:260]}
    if re.search(r"Test timeout of \d+ms exceeded", text):
        return {"category": "unknown", "confidence": "low", "rule": "test_timeout",
                "reason": "整条用例超时：在限定时间内没有跑完，是卡在了某一步。看执行轨迹（trace）的最后一步能知道卡在哪", "detail": head}
    if re.search(r"page\.goto: Timeout|navigating to", text):
        return {"category": "unknown", "confidence": "low", "rule": "navigation_timeout",
                "reason": "页面在限定时间内没有打开：可能是被测系统慢或不可用，也可能只是偶发。重跑一次能分清一半", "detail": _grab(text, r"navigating to \"?([^\s\",]+)") or head}
    if waiting and re.search(r"locator resolved to", text):
        return {"category": "unknown", "confidence": "low", "rule": "not_actionable",
                "reason": "元素找到了，但操作不了（被遮挡、不可用或不可编辑）：可能是产品状态不对，也可能是脚本少等了一步，需要看截图", "detail": _grab(text, r"waiting for (.+)$") or head}
    if waiting or re.search(r"element\(s\) not found", text):
        return {"category": "unknown", "confidence": "low", "rule": "element_not_found",
                "reason": "要找的内容没有出现。只看错误信息分不清是产品没有显示、定位失效还是页面没加载完（平台上已有结论的同类失败里这三种都有），需要看截图或复现一次",
                "detail": _grab(text, r"^\s*Locator:\s*(.+)$") or _grab(text, r"waiting for (.+)$") or head}
    if re.search(r"\b5\d\d\b", head) and kind == "api":
        return {"category": "product_defect", "confidence": "low", "rule": "server_error", "reason": "接口返回了服务端错误（5xx）", "detail": head}
    if re.search(r"AssertionError|assert ", text):
        return {"category": "product_defect", "confidence": "low", "rule": "assertion", "reason": "断言失败：实际结果与预期不同，需要复现确认", "detail": head}
    return {"category": "unknown", "confidence": "low", "rule": "none", "reason": "从错误信息看不出原因，需要看截图和日志", "detail": head}


def streak(history: list) -> dict:
    """history：这条用例最近若干次执行的状态，新的在前。返回连续失败的次数。
    {failed: 连续失败次数, open: 往前看到头都是失败（实际次数可能更多）}。跳过的那几次不算也不打断。"""
    n, seen_other = 0, False
    for st in history:
        if st in ("skipped", ""):
            continue
        if st == "failed":
            n += 1
        else:
            seen_other = True
            break
    return {"failed": n, "open": bool(n) and not seen_other}


def summarize(results: list, findings: dict) -> Optional[dict]:
    """一次执行里失败用例的分类统计。findings：问题单 id → 问题单。"""
    bad = [r for r in results if r.get("status") == "failed"]
    if not bad:
        return None
    out = {"total": len(bad), "known": 0, "undecided": 0, "ignored": 0, "new": 0, "quarantined": 0, "causes": len({r.get("sig") or r.get("case_key") for r in bad}),
           "suggest": {"product_defect": 0, "script_issue": 0, "environment": 0, "test_data": 0, "flaky": 0, "unknown": 0}}
    for r in bad:
        f = findings.get(r.get("finding_id") or "")
        st = (f or {}).get("status", "")
        decided = st == "confirmed" or (f and f.get("category") not in ("", "unknown", None) and st != "ignored")
        if r.get("quarantined"):
            out["quarantined"] += 1
        if st == "ignored":
            out["ignored"] += 1
        elif decided:
            out["known"] += 1
        else:
            out["undecided"] += 1
            out["suggest"][(r.get("diag") or {}).get("category", "unknown")] += 1
        if (r.get("streak") or {}).get("failed", 0) <= 1:
            out["new"] += 1
    return out
