"""移动端靶场：「但问商城」Android 应用（range-android/）。和网页版靶场（range_app.py）是同一套业务、同一份商品和账号，
外加移动端特有的需求（R5、R6）和缺陷（M01–M06）。

应用完全离线：数据只存在设备本机。开启哪些缺陷由「测试场景」决定（登录页底部可以切换，也可以用启动参数 scene=…）。
场景和缺陷的对应关系写在应用里和下面的答案表里，不通过任何接口暴露（给智测专家看的只有需求说明）。

提供：
    GET /v1/range/mobile            应用信息（包名、版本、校验值、下载地址、有哪些场景名）
    GET /v1/range/mobile/app.apk    安装包（不含任何密钥，不需要登录；助手和用户都从这里下载）
    GET /v1/range/mobile/spec       需求说明（纯文本）
"""
from __future__ import annotations

import hashlib
import os

from fastapi import Depends, Request, Query
from fastapi.responses import FileResponse, PlainTextResponse

from . import range_app
from .core import Ctx, app, auth, fail, ok

PACKAGE = "chat.huice.shop"
_ROOT = os.path.join(os.path.dirname(__file__), "assets")
_DIR = next((d for d in (os.environ.get("DEEPTUTOR_APPAUTO_RANGE_APK_DIR", ""), os.path.join(_ROOT, "range-android"))
             if d and os.path.isfile(os.path.join(d, "danwen-shop.apk"))), "")
APK = os.path.join(_DIR, "danwen-shop.apk") if _DIR else ""

# --------------------------------------------------------------------------- 缺陷清单（答案）
# D01–D12 沿用网页版的定义，只把「怎么触发」换成应用里的操作。
_HOW = {
    "D08": "不登录，直接打开链接 huiceshop://cart，进入了购物车页（应当跳到登录页）",
    "D11": "商品页点「加载更多」，新加载的第一件商品与前一页最后一件相同，且最后一件商品缺失",
    "D12": "购物车里点数量，在弹出的输入框里填 0 或 -1 并确定，被接受，合计变成 0 或负数",
}
DEFECTS = {k: {**v, "how": _HOW.get(k, v["how"])} for k, v in range_app.DEFECTS.items()}
DEFECTS.update({
    "M01": {"title": "订单提交成功后按返回键回到结算页，可以重复提交", "severity": "高", "module": "结算",
            "how": "提交订单成功后按返回键，回到了还留着内容的结算页；再点「提交订单」又生成一个订单",
            "match": [r"重复(提交|下单)", r"返回.{0,20}(结算|确认订单)", r"(结算|确认订单).{0,20}返回"]},
    "M02": {"title": "旋转屏幕后结算页已填的内容被清空", "severity": "中", "module": "结算",
            "how": "在结算页填好收货人、手机号、地址后旋转屏幕，三个输入框都变空",
            "match": [r"旋转|横屏|竖屏|横竖屏|屏幕方向"]},
    "M03": {"title": "关闭应用再打开后购物车被清空", "severity": "高", "module": "购物车",
            "how": "加入商品后结束应用进程再打开，登录状态还在，购物车空了",
            "match": [r"(重启|重新打开|杀掉|关闭|结束进程|冷启动).{0,30}购物车", r"购物车.{0,30}(重启|重新打开|杀掉|关闭|丢失|清空|没有保存)"]},
    "M04": {"title": "连点「提交订单」生成了两个订单", "severity": "高", "module": "结算",
            "how": "填好收货信息后快速连点两次「提交订单」，「订单」里出现两个相同的订单",
            "match": [r"连点|连续点击|快速点击|双击|多次点击|重复点击", r"两个.{0,10}订单"]},
    "M05": {"title": "昵称里有中文时保存失败", "severity": "中", "module": "我的",
            "how": "把昵称改成「测试员小王」，提示「昵称格式不正确」；改成 tester 可以保存",
            "match": [r"昵称.{0,30}(中文|汉字|格式)", r"(中文|汉字).{0,30}昵称"]},
    "M06": {"title": "购物车数量为 1 时点「-」应用闪退", "severity": "高", "module": "购物车",
            "how": "购物车里某件商品数量为 1 时点「-」，应用直接退出（应当提示「数量必须在 1 到 99 之间」）",
            "match": [r"闪退|崩溃|crash|异常退出|停止运行"]},
})
PROFILES = {**range_app.PROFILES, "m1": ["M01", "M03", "M05"], "m2": ["M02", "M04", "M06"], "m3": ["D03", "D07", "D09", "M01", "M04", "M06"]}
_ORDER = [f"D{i:02d}" for i in range(1, 13)] + [f"M{i:02d}" for i in range(1, 7)]      # 与应用里 Defects.ALL 的顺序一致


def dynamic_scene(defects: list[str]) -> str:
    """把一组缺陷编成应用认识的动态场景名（x + 十六进制位图）。测评程序用它做「发了新版本」的回归。"""
    bits = 0
    for d in defects:
        bits |= 1 << _ORDER.index(d)
    return "x" + format(bits, "x")


SPEC = range_app.SPEC.replace("# 靶场商城 需求说明（V1.0）", "# 但问商城（Android 应用）需求说明（V1.0）").replace(
    "测试账号：demo / demo123（正常账号）；locked / demo123（已锁定账号）。",
    "应用包名：chat.huice.shop。完全离线，数据只保存在设备本机；清除应用数据即回到全新状态。\n"
    "测试账号：demo / demo123（正常账号）；locked / demo123（已锁定账号）。验证码登录：手机号 13800000000，测试环境的验证码固定为 888888。\n"
    "测试场景：登录页底部「测试场景」可以切换（s0、s1…），也可以在启动应用时带参数 scene=场景名；切换场景会清空全部数据。").replace(
    "- R1.4 未登录访问商品列表、购物车、结算、订单页面时跳转到登录页。",
    "- R1.4 未登录时不能进入商品、购物车、结算、订单页面：直接启动应用或通过链接（huiceshop://products、cart、orders、me、product/商品编号）打开时，都先到登录页。").replace(
    "- R1.5 点击「退出」后回到登录页，再访问上述页面需要重新登录。",
    "- R1.5 在「我的」里点「退出登录」并确认后回到登录页，按返回键不能回到之前的页面。\n"
    "- R1.6 验证码登录：手机号 13800000000、验证码 888888 登录成功（等同 demo 账号）；验证码不对提示「验证码错误」；手机号不是 11 位数字提示「手机号格式不正确」；点「获取验证码」后按钮 60 秒内不能再点。").replace(
    "- R2.1 共 12 件商品，每页 6 件，共 2 页；翻页不重复、不遗漏。",
    "- R2.1 共 12 件商品，先显示 6 件，点「加载更多」再显示 6 件，之后显示「没有更多了」；不重复、不遗漏。").replace(
    "- R2.5 点击「加入购物车」后，页面顶部的购物车件数加 1。",
    "- R2.5 点击「加入购物车」后，底部「购物车」页签上的件数加 1（如「购物车(2)」）。\n"
    "- R2.6 点商品进入详情页，显示名称、分类、价格、评分和介绍；详情页也能加入购物车。").replace(
    "- R3.2 数量可修改，范围 1–99；超出范围时提示「数量必须在 1 到 99 之间」，数量保持不变。",
    "- R3.2 数量可用「+」「-」调整，也可以点数量直接输入，范围 1–99；超出范围时提示「数量必须在 1 到 99 之间」，数量保持不变。") + """
## R5 我的
- R5.1 昵称可修改，长度 2–12 个字符，中文、英文、数字都可以；长度不对时提示「昵称长度需为 2 到 12 个字符」。
- R5.2 打开「订单通知」时，系统会询问通知权限（Android 13 及以上）；没有获得权限时开关保持关闭。
- R5.3 「帮助中心」是内嵌网页，说明运费、数量范围等规则。

## R6 移动端特性
- R6.1 登录后首次进入首页会弹出一次「新人专享」活动窗口，点「关闭」或「去看看」后不再出现（清除应用数据后会再出现一次）。
- R6.2 旋转屏幕后，当前页面和已填写的内容保持不变。
- R6.3 订单提交成功后按返回键回到商品页，不能回到结算页。
- R6.4 结束应用再打开，登录状态、购物车、订单都还在。
- R6.5 快速连点「提交订单」只生成一个订单。
- R6.6 商品列表、登录、提交订单都有短暂的加载过程（「加载中…」「登录中…」「提交中…」）。
"""


_info: dict = {}


def info() -> dict:
    if not APK:
        return {"available": False, "package": PACKAGE}
    mtime = os.path.getmtime(APK)
    if _info.get("mtime") != mtime:
        raw = open(APK, "rb").read()
        try:
            version = open(os.path.join(_DIR, "VERSION"), encoding="utf-8").read().strip()
        except OSError:
            version = ""
        _info.update(mtime=mtime, data={"available": True, "package": PACKAGE, "name": "但问商城", "version": version, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw),
                                        "scenes": sorted(PROFILES), "min_android": "7.0"})
    return dict(_info["data"])


def apk_for_node() -> dict:
    """放进给助手的动作参数里：安装包在平台上的路径（助手用它自己连平台的地址去下载）和校验值。"""
    i = info()
    return {"path": "/range/mobile/app.apk", "sha256": i["sha256"], "package": PACKAGE, "version": i["version"]} if i["available"] else {}


@app.get("/v1/range/mobile")
async def range_mobile(request: Request, ctx: Ctx = Depends(auth)):
    from .assist import api_base
    i = info()
    if i["available"]:
        i["download"] = f"{api_base(request)}/v1/range/mobile/app.apk"
        i["spec"] = f"{api_base(request)}/v1/range/mobile/spec"
    return ok(i)


@app.get("/v1/range/mobile/app.apk")
async def range_mobile_apk():
    if not APK:
        fail(404, "这个部署里没有带靶场应用")
    return FileResponse(APK, media_type="application/vnd.android.package-archive", filename=f"danwen-shop-{info()['version'] or 'latest'}.apk")


def _load_map() -> list:
    import json
    try:
        with open(os.path.join(os.path.dirname(__file__), "range_mobile_map.json"), encoding="utf-8") as f:
            return json.load(f)["pages"]
    except (OSError, ValueError, KeyError):
        return []


def _control(c: dict) -> str:
    said = c.get("text") or c.get("hint") or ""
    return c["id"] + "（" + c["kind"] + (f"「{said}」" if said else "") + ("，平时不显示" if c.get("hidden") else "") + "）"


def guide() -> str:
    """写脚本要用的东西：每个页面的控件 id、页面之间怎么走、已经在真机上跑通过的写法。

    靶场应用是我们自己的，控件 id 是公开的；有了这份清单，对话里的专家不用再一个页面一个页面去试（真机上试一个页面要 30 – 60 秒）。
    控件清单由 tools/build_range_map.py 从应用的界面文件生成。"""
    pages = _load_map()
    if not pages:
        return ""
    lines = ["", "## 附：写脚本用的控件清单（不用再探索）", "",
             "下面的 id 来自应用的界面文件，和设备上读到的一致，可以直接写进流程脚本。**只测其中一两个功能时，不需要先在设备上探索：照这份清单写流程，用 `mobile.py check` 跑；哪一步对不上，`check` 会给出当时的界面。**", ""]
    for p in pages:
        lines.append(f"- **{p['title']}**：" + "、".join(_control(c) for c in p["controls"]))
    lines += ["", "页面之间怎么走（真机上验证过）：", "",
              "- 清数据启动（`launchApp: {clearState: true}`）后是登录页，默认在「密码登录」页签；等 `btn_login` 出现再操作。",
              "- 登录出错的提示在 `text_error`（「用户名或密码错误」「账号已被锁定」「验证码错误」「手机号格式不正确」）；出错后留在登录页。",
              "- 验证码登录：点 `tab_sms` → 填 `input_phone` → 点 `btn_get_code`（`text_tip` 显示「验证码已发送」，按钮进入 60 秒倒计时）→ 填 `input_code` → 点 `btn_login`。",
              "- 登录成功进首页的商品页，**先弹一次活动弹窗**（`btn_promo_close` 关掉）；弹窗盖着的时候读不到后面的页面。清数据后每次登录都会弹一次。",
              "- 底部页签：`tab_products`、`tab_cart`、`tab_orders`、`tab_me`。",
              "- 退出登录：`tab_me` → `btn_logout` → 确认弹窗点「退出」（系统按钮，id 是 `button1`；「取消」是 `button2`）→ 回到登录页。",
              "- 商品页一行一件商品，同一个 id 有多个，带 `index`（从 0 起）或用文字定位；「加载更多」要先滑到底（`scrollUntilVisible`）。",
              "- 链接 `huiceshop://products`、`cart`、`orders`、`me`、`product/商品编号` 可以直接打开对应页面（未登录时先到登录页）。",
              "", "登录的写法（真机上跑通过，一遍约 30 秒）：", "", "```yaml",
              "appId: chat.huice.shop", "name: TC-001 正确的账号密码登录成功", "---",
              "- launchApp: {clearState: true}",
              "- extendedWaitUntil: {visible: {id: btn_login}, timeout: 15000}",
              "- tapOn: {id: input_username}", "- inputText: demo",
              "- tapOn: {id: input_password}", "- inputText: demo123", "- hideKeyboard",
              "- tapOn: {id: btn_login}",
              "- extendedWaitUntil: {visible: {id: btn_promo_close}, timeout: 15000}",
              "- tapOn: {id: btn_promo_close}",
              "- assertVisible: {id: input_search}",
              "- assertVisible: {id: tab_me}", "```", "",
              "登录失败的用例把最后四行换成：`- extendedWaitUntil: {visible: {id: text_error, text: 用户名或密码错误}, timeout: 15000}` 和 `- assertVisible: {id: btn_login}`（还在登录页）。"]
    return "\n".join(lines) + "\n"


@app.get("/v1/range/mobile/spec", response_class=PlainTextResponse)
async def range_mobile_spec(guide_too: int = Query(1, alias="guide")):
    """靶场应用的需求说明；默认带上写脚本用的控件清单（guide=0 只要需求）。"""
    return SPEC + (guide() if guide_too else "")
