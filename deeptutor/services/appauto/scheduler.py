"""定时：计划按 cron 表达式触发；顺带回收掉线节点上的执行。单进程里的一个后台循环。

cron 是标准 5 段（分 时 日 月 周），支持 *、a-b、a,b、*/n、a-b/n；周 0 和 7 都是周日。时间按 DEEPTUTOR_APPAUTO_TZ（默认 Asia/Shanghai）解释。
"""
from __future__ import annotations

import asyncio
import time
import datetime as dt
import os
from typing import Optional
from zoneinfo import ZoneInfo

import logging

log = logging.getLogger("uvicorn.error")   # 不在模块顶层导入 core：cron 解析可以脱离数据库单独使用

TZ = ZoneInfo(os.environ.get("DEEPTUTOR_APPAUTO_TZ", "Asia/Shanghai"))
_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_NAMES = ("分", "时", "日", "月", "周")
_task: Optional[asyncio.Task] = None


def _field(text: str, lo: int, hi: int, name: str) -> set:
    out = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            if not st.isdigit() or int(st) < 1:
                raise ValueError(f"「{name}」的步长不对")
            step = int(st)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            if not (x.isdigit() and y.isdigit()):
                raise ValueError(f"「{name}」的范围不对")
            a, b = int(x), int(y)
        elif part.isdigit():
            a = int(part)
            b = hi if step > 1 else a
        else:
            raise ValueError(f"「{name}」只能用数字、*、-、,、/")
        if a < lo or b > hi or a > b:
            raise ValueError(f"「{name}」的取值范围是 {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


def parse_cron(expr: str) -> tuple:
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("需要 5 段：分 时 日 月 周，例如 0 2 * * *（每天 2:00）")
    fields = [_field(p, lo, hi, n) for p, (lo, hi), n in zip(parts, _RANGES, _NAMES)]
    fields[4] = {0 if d == 7 else d for d in fields[4]}
    if len(fields[0]) > 12 and len(fields[1]) == 24:
        raise ValueError("触发太频繁：最短间隔 5 分钟")
    return tuple(fields) + (parts[2] == "*", parts[4] == "*")


def next_time(expr: str, after: Optional[dt.datetime] = None) -> str:
    """下一次触发时间（UTC，ISO-8601）。"""
    minute, hour, dom, month, dow, dom_any, dow_any = parse_cron(expr)
    t = (after or dt.datetime.now(dt.timezone.utc)).astimezone(TZ).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for _ in range(366 * 24 * 60):
        cron_dow = (t.weekday() + 1) % 7
        # 标准 cron 语义：日和周都限定时，满足任意一个即可
        day_ok = (t.day in dom and cron_dow in dow) if (dom_any or dow_any) else (t.day in dom or cron_dow in dow)
        if t.month in month and day_ok and t.hour in hour and t.minute in minute:
            return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        t += dt.timedelta(minutes=1)
    raise ValueError("这个表达式一年内不会触发")


def tick() -> int:
    """触发到期的计划。先原子地把 next_run_at 推到下一次，保证一个计划一次只触发一遍。"""
    from . import execution
    from .core import db, now, row, rows
    fired = 0
    for p in rows("SELECT * FROM plans WHERE enabled=1 AND schedule<>'' AND next_run_at<>'' AND next_run_at<=? "
                  "AND project_id IN (SELECT id FROM projects WHERE status='active' AND deleted_at='')", (now(),)):     # 已归档、在回收站里的工程不触发
        try:
            nxt = next_time(p["schedule"])
        except ValueError:
            nxt = ""
        if not db.execute("UPDATE plans SET next_run_at=? WHERE id=? AND next_run_at=?", (nxt, p["id"], p["next_run_at"])).rowcount:
            continue
        busy = row("SELECT id FROM exec_runs WHERE plan_id=? AND status IN ('queued','running')", (p["id"],))
        if busy:
            log.info("计划 %s 上一次执行还没结束，跳过这次定时触发", p["name"])
            continue
        try:
            execution.create_run(p["tenant_id"], p["project_id"], plan=p, trigger="schedule", user=("", "定时"))
            fired += 1
        except Exception as exc:   # noqa: BLE001  工程没有脚本等：记日志，不影响其他计划
            log.warning("计划 %s 定时触发失败：%s", p["name"], getattr(exc, "detail", exc))
    execution.sweep_runs()
    return fired


async def _loop():
    last_purge = None
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:   # noqa: BLE001
            log.exception("定时循环出错")
        if last_purge is None or time.monotonic() - last_purge > 3600:          # 回收站到期清理：启动后一次，之后每小时一次
            last_purge = time.monotonic()
            try:
                from . import library
                n = await library.purge_expired()
                if n:
                    log.info("回收站到期清理：彻底删除了 %d 个工程", n)
            except Exception:   # noqa: BLE001
                log.exception("回收站到期清理出错")
        await asyncio.sleep(20)


def start():
    global _task
    if _task is None:
        _task = asyncio.create_task(_loop())


async def stop():
    global _task
    if _task:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):   # noqa: BLE001
            pass
        _task = None
