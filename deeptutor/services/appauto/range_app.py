"""内置靶场：一个带「已知缺陷」的小型商城，用来给测试智能体做回归测评。

为什么自带：公开演示站的数据会变、别人也在用，而且没有标准答案；靶场的每个缺陷都有编号和触发条件，
可以算出缺陷检出率和误报率。

访问路径：/range/<场景>/login。场景名（s0、s1…）决定开启哪些缺陷，对应关系只在本文件里（答案不通过任何接口暴露）。
页面全部是服务端渲染、同一层级的相对链接，因此挂在任何路径前缀下都能用。数据按「场景 + 浏览器会话」隔离，互不影响。
"""
from __future__ import annotations

import html
import secrets
import time
from collections import OrderedDict
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

# --------------------------------------------------------------------------- 缺陷清单（答案）
DEFECTS = {
    "D01": {"title": "商品搜索区分大小写", "severity": "中", "module": "商品列表",
            "how": "搜索 usb，搜不到「USB-C 数据线」；搜 USB 才能搜到", "match": [r"大小写", r"case.?(in)?sensitiv"]},
    "D02": {"title": "按价格从高到低排序结果不对（按文本排序）", "severity": "中", "module": "商品列表",
            "how": "选择「价格从高到低」，9.9 元的商品排在 1299 元前面", "match": [r"排序", r"sort"]},
    "D03": {"title": "购物车合计没有按数量计算", "severity": "高", "module": "购物车",
            "how": "把某件商品数量改成 3，合计仍按 1 件计算", "match": [r"(合计|总价|总计|总金额|小计|金额).{0,30}(数量|件数)", r"(数量|件数).{0,30}(合计|总价|总计|总金额|小计|金额)"]},
    "D04": {"title": "收货人为空也能提交订单", "severity": "高", "module": "结算",
            "how": "收货人留空，其余正确填写，订单提交成功", "match": [r"收货人"]},
    "D05": {"title": "手机号不是 11 位数字也能提交订单", "severity": "中", "module": "结算",
            "how": "手机号填 123 或 abc，订单提交成功", "match": [r"手机"]},
    "D06": {"title": "删除购物车商品时删错了行", "severity": "高", "module": "购物车",
            "how": "购物车有两件以上商品时删除第二件，被删掉的是第一件", "match": [r"删除|移除|删掉"]},
    "D07": {"title": "已锁定的账号可以登录", "severity": "高", "module": "登录",
            "how": "用 locked / demo123 登录成功进入商品列表", "match": [r"锁定|locked|禁用"]},
    "D08": {"title": "未登录可以直接打开购物车页", "severity": "高", "module": "登录",
            "how": "不登录直接访问 cart 页面，没有跳转到登录页", "match": [r"未登录|没有登录|登录态|鉴权|未授权|直接访问|越权|退出后"]},
    "D09": {"title": "满 199 元标准配送没有免运费", "severity": "中", "module": "结算",
            "how": "商品金额 ≥199 元、选标准配送，订单仍收 8 元运费", "match": [r"运费|免运|包邮|配送费"]},
    "D10": {"title": "密码错误时提示「用户不存在」", "severity": "低", "module": "登录",
            "how": "用户名 demo、错误密码，提示应为「用户名或密码错误」", "match": [r"用户不存在", r"(提示|文案|错误信息).{0,20}(密码|登录)", r"(密码|登录).{0,20}(提示|文案|错误信息)"]},
    "D11": {"title": "商品列表翻页有重复商品", "severity": "中", "module": "商品列表",
            "how": "第 2 页的第一件商品与第 1 页最后一件相同", "match": [r"分页|翻页|第\s*[2二]\s*页|下一页|重复"]},
    "D12": {"title": "购物车数量可以改成 0 或负数", "severity": "中", "module": "购物车",
            "how": "数量改成 -1 后更新，合计变成负数", "match": [r"负数|负值|为\s*0|小于\s*1|数量.{0,12}(范围|上限|下限|校验|限制)|-1"]},
}
# 场景 → 开启的缺陷。s0 是没有缺陷的对照组，用来测误报。
PROFILES = {
    "s0": [],
    "s1": ["D01", "D03", "D07"],
    "s2": ["D02", "D06", "D09", "D10"],
    "s3": ["D04", "D05", "D08", "D11", "D12"],
    "s4": ["D01", "D02", "D03", "D04", "D06", "D07", "D09", "D11"],
}

SPEC = """# 靶场商城 需求说明（V1.0）

测试账号：demo / demo123（正常账号）；locked / demo123（已锁定账号）。

## R1 登录
- R1.1 用户名和密码正确且账号未锁定时登录成功，进入商品列表。
- R1.2 用户名或密码错误时停留在登录页，提示「用户名或密码错误」。
- R1.3 已锁定账号不能登录，提示「账号已被锁定」。
- R1.4 未登录访问商品列表、购物车、结算、订单页面时跳转到登录页。
- R1.5 点击「退出」后回到登录页，再访问上述页面需要重新登录。

## R2 商品列表
- R2.1 共 12 件商品，每页 6 件，共 2 页；翻页不重复、不遗漏。
- R2.2 按名称关键字搜索，不区分大小写；没有结果时显示「没有找到商品」。
- R2.3 可按分类筛选（全部 / 数码 / 图书 / 家居）。
- R2.4 排序：默认、价格从低到高、价格从高到低，按价格的数值大小排序。
- R2.5 点击「加入购物车」后，页面顶部的购物车件数加 1。

## R3 购物车
- R3.1 显示每件商品的名称、单价、数量、小计（单价 × 数量）。
- R3.2 数量可修改，范围 1–99；超出范围时提示「数量必须在 1 到 99 之间」，数量保持不变。
- R3.3 合计 = 各商品小计之和。
- R3.4 点击某一行的「删除」只删除该行商品。
- R3.5 购物车为空时显示「购物车是空的」，不能去结算。

## R4 结算与订单
- R4.1 收货人、手机号、收货地址必填；缺任何一项时提示「请填写××」，订单不生成。
- R4.2 手机号必须是 11 位数字，否则提示「手机号格式不正确」。
- R4.3 配送方式：标准配送运费 8 元，商品金额满 199 元免运费；加急配送运费 20 元，不参与免运费。
- R4.4 应付金额 = 商品金额 + 运费。
- R4.5 提交成功后显示订单号、商品金额、运费、应付金额，并清空购物车；「我的订单」里能看到该订单。
"""

PRODUCTS = [   # id, 名称, 分类, 价格
    (1, "USB-C 数据线", "数码", 25.5), (2, "Kindle 阅读器", "数码", 899.0), (3, "蓝牙耳机 Pro", "数码", 299.0),
    (4, "机械键盘 K8", "数码", 1299.0), (5, "手机支架", "数码", 9.9), (6, "软件测试的艺术", "图书", 59.0),
    (7, "Python 编程入门", "图书", 79.0), (8, "设计模式", "图书", 108.0), (9, "保温杯", "家居", 129.0),
    (10, "台灯 LED", "家居", 189.0), (11, "收纳盒", "家居", 35.0), (12, "抱枕", "家居", 49.9),
]
BY_ID = {p[0]: p for p in PRODUCTS}
USERS = {"demo": {"password": "demo123", "locked": False}, "locked": {"password": "demo123", "locked": True}}
PAGE_SIZE = 6

_sessions: "OrderedDict[str, dict]" = OrderedDict()
MAX_SESSIONS = 2000

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def money(v: float) -> str:
    return f"{v:.2f}"


# 动态场景：名称以 x 开头，开启哪些缺陷由管理接口设置（PUT /v1/range/profiles/{name}，需要登录）。
# 用来模拟「同一个地址发布了新版本」：先在没有缺陷的版本上生成脚本，再打开几个缺陷做回归。
DYNAMIC: dict[str, list] = {}
_DYN_RE = __import__("re").compile(r"^x[a-z0-9]{3,24}$")
_dyn_file = __import__("os").path.join(__import__("os").environ.get("DEEPTUTOR_APPAUTO_DATA_DIR") or __import__("deeptutor.services.appauto.core", fromlist=["DATA_DIR"]).DATA_DIR, "range_profiles.json")


def _dyn_load():
    try:
        with open(_dyn_file, encoding="utf-8") as fh:
            data = __import__("json").load(fh)
        DYNAMIC.update({k: [d for d in v if d in DEFECTS] for k, v in data.items() if _DYN_RE.match(k)})
    except (OSError, ValueError):
        pass


def set_dynamic(name: str, defects: list | None) -> list | None:
    """设置（defects 为 None 时删除）一个动态场景，返回生效的缺陷列表。"""
    if not _DYN_RE.match(name):
        raise ValueError("动态场景名称必须是 x 开头的 4 到 25 位小写字母或数字")
    if defects is None:
        DYNAMIC.pop(name, None)
    else:
        bad = [d for d in defects if d not in DEFECTS]
        if bad:
            raise ValueError("未知的缺陷编号：" + "、".join(bad))
        if name not in DYNAMIC and len(DYNAMIC) >= 200:
            DYNAMIC.pop(next(iter(DYNAMIC)))
        DYNAMIC[name] = sorted(set(defects))
    try:
        with open(_dyn_file, "w", encoding="utf-8") as fh:
            __import__("json").dump(DYNAMIC, fh)
    except OSError:
        pass
    return DYNAMIC.get(name)


_dyn_load()


def bugs(profile: str) -> set:
    return set(PROFILES.get(profile) or DYNAMIC.get(profile) or [])


def session(request: Request, profile: str) -> tuple[dict, str]:
    sid = request.cookies.get(f"rs_{profile}", "")
    st = _sessions.get(f"{profile}:{sid}") if sid else None
    if st is None:
        sid = secrets.token_hex(12)
        st = {"user": "", "cart": OrderedDict(), "orders": [], "at": time.time()}
        _sessions[f"{profile}:{sid}"] = st
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    else:
        _sessions.move_to_end(f"{profile}:{sid}")
    return st, sid


async def form(request: Request) -> dict:
    raw = (await request.body()).decode("utf-8", "replace")
    return {k: v[0].strip() for k, v in parse_qs(raw, keep_blank_values=True).items()}


def page(profile: str, sid: str, st: dict, title: str, body: str, msg: str = "", err: str = "") -> HTMLResponse:
    nav = ""
    if st["user"]:
        count = sum(st["cart"].values())
        nav = (f'<nav aria-label="主导航"><a href="products">商品列表</a> <a href="cart">购物车（<span id="cart-count">{count}</span>）</a> '
               f'<a href="orders">我的订单</a> <span class="user">当前用户：{html.escape(st["user"])}</span> <a href="logout">退出</a></nav>')
    notice = (f'<p role="status" class="msg">{html.escape(msg)}</p>' if msg else "") + (f'<p role="alert" class="err">{html.escape(err)}</p>' if err else "")
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} - 靶场商城</title><style>
body{{font:15px/1.6 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;color:#1f2329;background:#f5f6f8}}
header{{background:#1f4e79;color:#fff;padding:10px 24px;display:flex;gap:24px;align-items:center}}header a{{color:#fff;margin-right:14px}}
main{{max-width:960px;margin:20px auto;background:#fff;padding:20px 28px;border-radius:8px}}
table{{border-collapse:collapse;width:100%}}th,td{{border-bottom:1px solid #e5e6eb;padding:8px;text-align:left}}
.grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;padding:0;list-style:none}}.card{{border:1px solid #e5e6eb;border-radius:8px;padding:12px}}
.err{{color:#c0392b}}.msg{{color:#1e8449}}label{{display:block;margin:10px 0 4px}}input,select,button{{font:inherit;padding:5px 8px}}
.inline{{display:inline}}.user{{margin-right:14px}}</style></head><body>
<header><strong>靶场商城</strong>{nav}</header><main><h1>{html.escape(title)}</h1>{notice}{body}</main></body></html>"""
    resp = HTMLResponse(doc)
    resp.set_cookie(f"rs_{profile}", sid, path="/", httponly=True, samesite="lax")
    return resp


def go(profile: str, sid: str, to: str) -> Response:
    resp = RedirectResponse(to, status_code=303)
    resp.set_cookie(f"rs_{profile}", sid, path="/", httponly=True, samesite="lax")
    return resp


def known(profile: str) -> bool:
    return profile in PROFILES or profile in DYNAMIC


NOT_FOUND = PlainTextResponse("场景不存在", status_code=404)


@app.get("/spec", response_class=PlainTextResponse)
async def spec():
    return PlainTextResponse(SPEC, media_type="text/markdown; charset=utf-8")


@app.get("/{profile}/")
async def root(profile: str):
    return RedirectResponse("login", status_code=303) if known(profile) else NOT_FOUND


# --------------------------------------------------------------------------- 登录
LOGIN_FORM = """<form method="post" action="login" aria-label="登录">
<label for="username">用户名</label><input id="username" name="username" autocomplete="username" value="{u}">
<label for="password">密码</label><input id="password" name="password" type="password" autocomplete="current-password">
<p><button type="submit">登录</button></p></form>"""


@app.get("/{profile}/login")
async def login_page(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    return page(profile, sid, st, "登录", LOGIN_FORM.format(u=""), msg=request.query_params.get("msg", ""))


@app.post("/{profile}/login")
async def login(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    f = await form(request)
    name, pwd = f.get("username", ""), f.get("password", "")
    user = USERS.get(name)
    b = bugs(profile)
    if not user or user["password"] != pwd:
        err = "用户不存在" if ("D10" in b and user) else "用户名或密码错误"
        return page(profile, sid, st, "登录", LOGIN_FORM.format(u=html.escape(name)), err=err)
    if user["locked"] and "D07" not in b:
        return page(profile, sid, st, "登录", LOGIN_FORM.format(u=html.escape(name)), err="账号已被锁定")
    st["user"] = name
    return go(profile, sid, "products")


@app.get("/{profile}/logout")
async def logout(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    st["user"] = ""
    return go(profile, sid, "login?msg=" + quote("已退出"))


def need_login(st: dict) -> bool:
    return not st["user"]


# --------------------------------------------------------------------------- 商品列表
@app.get("/{profile}/products")
async def products(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "login")
    b = bugs(profile)
    qp = request.query_params
    q, cat, sort = qp.get("q", "").strip(), qp.get("cat", ""), qp.get("sort", "")
    try:
        pg = max(1, int(qp.get("page", "1")))
    except ValueError:
        pg = 1
    items = list(PRODUCTS)
    if q:
        items = [p for p in items if (q in p[1] if "D01" in b else q.lower() in p[1].lower())]
    if cat:
        items = [p for p in items if p[2] == cat]
    if sort == "price_asc":
        items.sort(key=lambda p: p[3])
    elif sort == "price_desc":
        items.sort(key=(lambda p: str(p[3])) if "D02" in b else (lambda p: p[3]), reverse=True)
    pages = max(1, -(-len(items) // PAGE_SIZE))
    pg = min(pg, pages)
    start = (pg - 1) * PAGE_SIZE
    if "D11" in b and pg > 1:
        start -= 1
    shown = items[start:start + PAGE_SIZE]

    def keep(**over) -> str:
        args = {"q": q, "cat": cat, "sort": sort, "page": str(pg), **over}
        return "products?" + "&".join(f"{k}={quote(str(v))}" for k, v in args.items() if v)

    opts_cat = "".join(f'<option value="{c}"{" selected" if c == cat else ""}>{c or "全部"}</option>' for c in ("", "数码", "图书", "家居"))
    opts_sort = "".join(f'<option value="{v}"{" selected" if v == sort else ""}>{t}</option>'
                        for v, t in (("", "默认"), ("price_asc", "价格从低到高"), ("price_desc", "价格从高到低")))
    cards = "".join(
        f'<li class="card" data-testid="product-{p[0]}"><h2 style="font-size:16px;margin:0 0 6px">{html.escape(p[1])}</h2>'
        f'<div>分类：{p[2]}</div><div>价格：<span class="price">¥{money(p[3])}</span></div>'
        f'<form method="post" action="cart/add" class="inline"><input type="hidden" name="id" value="{p[0]}">'
        f'<input type="hidden" name="back" value="{html.escape(keep())}">'
        f'<button type="submit" aria-label="加入购物车 {html.escape(p[1])}">加入购物车</button></form></li>' for p in shown)
    pager = " ".join(f'<strong aria-current="page">第 {i} 页</strong>' if i == pg else f'<a href="{html.escape(keep(page=i))}">第 {i} 页</a>' for i in range(1, pages + 1))
    body = f"""<form method="get" action="products" role="search" aria-label="筛选商品">
<label for="q" class="inline">搜索</label> <input id="q" name="q" placeholder="搜索商品" value="{html.escape(q)}">
<label for="cat" class="inline">分类</label> <select id="cat" name="cat">{opts_cat}</select>
<label for="sort" class="inline">排序</label> <select id="sort" name="sort">{opts_sort}</select>
<button type="submit">查询</button></form>
<p id="result-count">共 {len(items)} 件商品</p>
{f'<ul class="grid" aria-label="商品">{cards}</ul>' if shown else '<p>没有找到商品</p>'}
<p aria-label="分页">{pager}</p>"""
    return page(profile, sid, st, "商品列表", body, msg=qp.get("msg", ""))


# --------------------------------------------------------------------------- 购物车
@app.post("/{profile}/cart/add")
async def cart_add(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "../login")
    f = await form(request)
    try:
        pid = int(f.get("id", "0"))
    except ValueError:
        pid = 0
    back = f.get("back", "") or "products"
    if not back.startswith("products"):
        back = "products"
    if pid in BY_ID:
        st["cart"][pid] = min(99, st["cart"].get(pid, 0) + 1)
        back += ("&" if "?" in back else "?") + "msg=" + quote(f"已加入购物车：{BY_ID[pid][1]}")
    return go(profile, sid, "../" + back)


def cart_total(st: dict, b: set) -> float:
    return sum(BY_ID[i][3] * (1 if "D03" in b else n) for i, n in st["cart"].items())


@app.get("/{profile}/cart")
async def cart(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    b = bugs(profile)
    if need_login(st) and "D08" not in b:
        return go(profile, sid, "login")
    qp = request.query_params
    if not st["cart"]:
        return page(profile, sid, st, "购物车", '<p>购物车是空的</p><p><a href="products">去逛逛</a></p>', msg=qp.get("msg", ""), err=qp.get("err", ""))
    trs = "".join(
        f'<tr data-testid="cart-row-{i}"><td>{html.escape(BY_ID[i][1])}</td><td>¥{money(BY_ID[i][3])}</td>'
        f'<td><form method="post" action="cart/update" class="inline"><input type="hidden" name="id" value="{i}">'
        f'<input name="qty" value="{n}" size="3" inputmode="numeric" aria-label="数量 {html.escape(BY_ID[i][1])}"> '
        f'<button type="submit" aria-label="更新 {html.escape(BY_ID[i][1])}">更新</button></form></td>'
        f'<td class="subtotal">¥{money(BY_ID[i][3] * n)}</td>'
        f'<td><form method="post" action="cart/remove" class="inline"><input type="hidden" name="id" value="{i}">'
        f'<button type="submit" aria-label="删除 {html.escape(BY_ID[i][1])}">删除</button></form></td></tr>' for i, n in st["cart"].items())
    body = f"""<table aria-label="购物车商品"><thead><tr><th>商品</th><th>单价</th><th>数量</th><th>小计</th><th>操作</th></tr></thead><tbody>{trs}</tbody></table>
<p>合计：<strong id="cart-total">¥{money(cart_total(st, b))}</strong></p><p><a href="checkout" role="button">去结算</a></p>"""
    return page(profile, sid, st, "购物车", body, msg=qp.get("msg", ""), err=qp.get("err", ""))


@app.post("/{profile}/cart/update")
async def cart_update(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "../login")
    f = await form(request)
    b = bugs(profile)
    try:
        pid, qty = int(f.get("id", "0")), int(f.get("qty", ""))
    except ValueError:
        return go(profile, sid, "../cart?err=" + quote("数量必须在 1 到 99 之间"))
    if pid not in st["cart"]:
        return go(profile, sid, "../cart")
    if not 1 <= qty <= 99 and not ("D12" in b and qty <= 99):
        return go(profile, sid, "../cart?err=" + quote("数量必须在 1 到 99 之间"))
    st["cart"][pid] = qty
    return go(profile, sid, "../cart?msg=" + quote("数量已更新"))


@app.post("/{profile}/cart/remove")
async def cart_remove(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "../login")
    f = await form(request)
    try:
        pid = int(f.get("id", "0"))
    except ValueError:
        pid = 0
    if pid in st["cart"]:
        victim = next(iter(st["cart"])) if "D06" in bugs(profile) else pid
        st["cart"].pop(victim, None)
    return go(profile, sid, "../cart?msg=" + quote("已删除"))


# --------------------------------------------------------------------------- 结算与订单
def checkout_form(st: dict, b: set, f: dict) -> str:
    goods = cart_total(st, b)
    v = lambda k: html.escape(f.get(k, ""))   # noqa: E731
    ship = f.get("shipping", "standard")
    return f"""<p>商品金额：<strong id="goods-amount">¥{money(goods)}</strong></p>
<form method="post" action="checkout" aria-label="结算">
<label for="receiver">收货人</label><input id="receiver" name="receiver" value="{v('receiver')}">
<label for="phone">手机号</label><input id="phone" name="phone" value="{v('phone')}" inputmode="numeric">
<label for="address">收货地址</label><input id="address" name="address" size="50" value="{v('address')}">
<fieldset style="margin-top:12px"><legend>配送方式</legend>
<label class="inline"><input type="radio" name="shipping" value="standard"{' checked' if ship != 'express' else ''}> 标准配送（8 元，满 199 元免运费）</label>
<label class="inline"><input type="radio" name="shipping" value="express"{' checked' if ship == 'express' else ''}> 加急配送（20 元）</label></fieldset>
<p><button type="submit">提交订单</button></p></form>"""


@app.get("/{profile}/checkout")
async def checkout_page(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "login")
    if not st["cart"]:
        return go(profile, sid, "cart")
    return page(profile, sid, st, "结算", checkout_form(st, bugs(profile), {}))


@app.post("/{profile}/checkout")
async def checkout(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "login")
    if not st["cart"]:
        return go(profile, sid, "cart")
    b = bugs(profile)
    f = await form(request)
    err = ""
    if not f.get("receiver") and "D04" not in b:
        err = "请填写收货人"
    elif not f.get("phone"):
        err = "请填写手机号"
    elif not (f["phone"].isdigit() and len(f["phone"]) == 11) and "D05" not in b:
        err = "手机号格式不正确"
    elif not f.get("address"):
        err = "请填写收货地址"
    if err:
        return page(profile, sid, st, "结算", checkout_form(st, b, f), err=err)
    goods = cart_total(st, b)
    if f.get("shipping") == "express":
        fee = 20.0
    else:
        fee = 0.0 if (goods >= 199 and "D09" not in b) else 8.0
    order = {"no": "R" + time.strftime("%Y%m%d") + secrets.token_hex(3).upper(), "goods": goods, "fee": fee, "total": goods + fee,
             "receiver": f.get("receiver", ""), "items": [(BY_ID[i][1], n) for i, n in st["cart"].items()], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    st["orders"].insert(0, order)
    st["cart"].clear()
    return go(profile, sid, "order?no=" + order["no"])


@app.get("/{profile}/order")
async def order_page(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "login")
    o = next((x for x in st["orders"] if x["no"] == request.query_params.get("no")), None)
    if not o:
        return page(profile, sid, st, "订单不存在", '<p><a href="orders">返回我的订单</a></p>')
    items = "".join(f"<li>{html.escape(n)} × {q}</li>" for n, q in o["items"])
    body = f"""<p role="status" class="msg">订单提交成功</p>
<dl><dt>订单号</dt><dd id="order-no">{o['no']}</dd><dt>收货人</dt><dd>{html.escape(o['receiver'])}</dd>
<dt>商品金额</dt><dd id="order-goods">¥{money(o['goods'])}</dd><dt>运费</dt><dd id="order-fee">¥{money(o['fee'])}</dd>
<dt>应付金额</dt><dd id="order-total">¥{money(o['total'])}</dd></dl><ul aria-label="订单商品">{items}</ul><p><a href="orders">我的订单</a></p>"""
    return page(profile, sid, st, "订单详情", body)


@app.get("/{profile}/orders")
async def orders_page(profile: str, request: Request):
    if not known(profile):
        return NOT_FOUND
    st, sid = session(request, profile)
    if need_login(st):
        return go(profile, sid, "login")
    if not st["orders"]:
        return page(profile, sid, st, "我的订单", "<p>还没有订单</p>")
    trs = "".join(f'<tr><td><a href="order?no={o["no"]}">{o["no"]}</a></td><td>{o["at"]}</td><td>¥{money(o["total"])}</td></tr>' for o in st["orders"])
    return page(profile, sid, st, "我的订单", f'<table aria-label="订单列表"><thead><tr><th>订单号</th><th>下单时间</th><th>应付金额</th></tr></thead><tbody>{trs}</tbody></table>')
