"""假设备上的「但问商城」：靶场应用的一个简化模拟（FAKE_RANGE=1 时假 Maestro 用它）。

只模拟登录、新人弹窗、商品（搜索、分类、加入购物车）、购物车（加减、删除、合计）这几块；
控件的 id、文字和界面结构的形状照着真机（模拟器 + Maestro 2.12.1）上读回来的样子写：
- 最外面一个没有位置的根，下面一个窗口一个子节点；输入法是单独的一个窗口（上百个按键节点）；
- 弹窗出来时只有弹窗那一个窗口；
- 列表里每一行的 id 都一样（product_row / btn_add_cart …）；
- 刚启动应用的头几次读界面，读到的还是上一个应用（桌面）的界面 —— 真机上就是这样（FAKE_RANGE_LAG 次，默认 1）。
不是完整的应用：订单、我的、结算页只有一行字。
"""
import json
import os
import re

APP = "chat.huice.shop"
LAUNCHER = "com.google.android.apps.nexuslauncher"
IME = "com.google.android.inputmethod.latin"
PRODUCTS = [(1, "USB-C 数据线", "数码", 25.5), (2, "Kindle 阅读器", "数码", 899.0), (3, "蓝牙耳机 Pro", "数码", 299.0), (4, "机械键盘 K8", "数码", 1299.0),
            (5, "手机支架", "数码", 9.9), (6, "软件测试的艺术", "图书", 68.0), (7, "保温杯", "家居", 59.0), (8, "台灯", "家居", 129.0)]
CATS = {"cat_all": "", "cat_digital": "数码", "cat_book": "图书", "cat_home": "家居"}
FRESH = {"page": "login", "tab": "products", "promo": False, "seen_promo": False, "user": "", "pwd": "", "error": "", "focus": "", "kb": False,
         "search": "", "query": "", "cat": "", "cart": {}, "logged": False}
yuan = lambda v: "¥%.2f" % v


def load(path):
    try:
        st = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        st = {"fg": LAUNCHER, "apps": {}}
    for k, v in FRESH.items():
        st.setdefault(k, json.loads(json.dumps(v)))
    return st


def save(path, st):
    if path:
        json.dump(st, open(path, "w", encoding="utf-8"), ensure_ascii=False)


def N(cls, rid="", txt="", b=None, kids=None, pkg=APP, **kw):
    out = {"cls": "android.widget." + cls if "." not in cls else cls}
    if b:
        out["b"] = "[%d,%d][%d,%d]" % tuple(b)
    if rid:
        out["rid"] = rid if ":" in rid else f"{pkg}:id/{rid}"
    if txt:
        out["txt"] = txt
    out.update({k: v for k, v in kw.items() if v})
    if kids:
        out["c"] = kids
    return out


def shown(st):
    q = st["query"].strip().lower()
    return [p for p in PRODUCTS if (not st["cat"] or p[2] == st["cat"]) and (not q or q in p[1].lower())]


def app_window(st):
    if st["page"] == "login":
        dots = "•" * max(0, len(st["pwd"]) - 1) + st["pwd"][-1:] if st["focus"] == "input_password" else "•" * len(st["pwd"])      # 真机上刚输入的最后一个字会明着显示一会儿
        body = [N("ImageView", "logo", b=(444, 380, 636, 572)), N("TextView", "app_title", "但问商城", (414, 605, 666, 698)), N("TextView", "", "自动化测试靶场", (400, 710, 680, 760)),
                N("LinearLayout", "", b=(63, 816, 1017, 932), kids=[N("TextView", "tab_password", "密码登录", (63, 816, 540, 932), clickable=True, selected=True),
                                                                   N("TextView", "tab_sms", "验证码登录", (540, 816, 1017, 932), clickable=True)]),
                N("LinearLayout", "panel_password", b=(63, 969, 1017, 1285), kids=[
                    N("EditText", "input_username", st["user"], (63, 969, 1017, 1095), hint="用户名", clickable=True, focused=st["focus"] == "input_username"),
                    N("EditText", "input_password", dots, (63, 1127, 1017, 1253), hint="密码", clickable=True, focused=st["focus"] == "input_password")]),
                N("TextView", "text_error", st["error"], (63, 1290, 1017, 1340)) if st["error"] else None,
                N("Button", "btn_login", "登录", (63, 1359, 1017, 1485), clickable=True),
                N("TextView", "text_scene", "测试场景：s0（点击切换）", (300, 1560, 780, 1610), clickable=True), N("TextView", "text_version", "版本 1.0.0", (440, 1630, 640, 1680))]
        inner = N("ScrollView", "", b=(0, 279, 1080, 2337), kids=[N("LinearLayout", "", b=(0, 279, 1080, 2337), kids=[x for x in body if x])])
    else:
        if st["tab"] == "products":
            rows, y = [], 674
            for p in shown(st)[:6]:
                rows.append(N("LinearLayout", "product_row", b=(32, y, 1048, min(2192, y + 268)), clickable=True, kids=[
                    N("LinearLayout", "", b=(69, y + 37, 752, min(2192, y + 231)), kids=[N("TextView", "product_name", p[1], (69, y + 37, 400, min(2192, y + 99))),
                                                                                    N("TextView", "product_category", p[2], (69, y + 104, 143, min(2192, y + 158))),
                                                                                    N("TextView", "product_price", yuan(p[3]), (69, y + 174, 230, min(2192, y + 231)))]),
                    N("Button", "btn_add_cart", "加入购物车", (752, y + 86, 1011, min(2192, y + 181)), clickable=True)]))
                y += 294
            page = N("LinearLayout", "page_products", b=(0, 279, 1080, 2192), kids=[
                N("LinearLayout", "", b=(32, 311, 1048, 453), kids=[N("EditText", "input_search", st["search"], (32, 311, 879, 421), hint="搜索商品名称", clickable=True, focused=st["focus"] == "input_search"),
                                                                 N("Button", "btn_search", "搜索", (900, 311, 1048, 421), clickable=True)]),
                N("LinearLayout", "", b=(32, 453, 1048, 537), kids=[N("TextView", rid, txt, (32 + 169 * i, 453, 180 + 169 * i, 537), clickable=True, selected=CATS[rid] == st["cat"])
                                                                 for i, (rid, txt) in enumerate((("cat_all", "全部"), ("cat_digital", "数码"), ("cat_book", "图书"), ("cat_home", "家居")))]),
                N("Spinner", "spinner_sort", b=(32, 553, 452, 658), scroll=True, clickable=True, kids=[N("TextView", "android:id/text1", "默认排序", (32, 574, 242, 636))]),
                N("FrameLayout", "", b=(32, 674, 1048, 2192), kids=[N("ScrollView", "scroll_products", b=(32, 674, 1048, 2192), scroll=True, kids=[
                    N("LinearLayout", "list_products", b=(32, 674, 1048, 2192), kids=rows or [N("TextView", "products_empty", "没有找到商品", (32, 700, 1048, 760))])])])])
        elif st["tab"] == "cart":
            rows, y, total = [], 311, 0.0
            for pid, qty in st["cart"].items():
                p = next(x for x in PRODUCTS if x[0] == int(pid))
                total += p[3] * qty
                rows.append(N("LinearLayout", "cart_row", b=(32, y, 1048, y + 250), kids=[
                    N("TextView", "cart_name", p[1], (69, y + 30, 600, y + 92)), N("TextView", "btn_delete", "删除", (900, y + 30, 1011, y + 92), clickable=True),
                    N("TextView", "cart_price", yuan(p[3]), (69, y + 130, 260, y + 190)), N("Button", "btn_minus", "-", (500, y + 120, 600, y + 215), clickable=True),
                    N("TextView", "cart_qty", str(qty), (620, y + 130, 680, y + 190), clickable=True), N("Button", "btn_plus", "+", (700, y + 120, 800, y + 215), clickable=True),
                    N("TextView", "cart_subtotal", yuan(p[3] * qty), (830, y + 130, 1011, y + 190))]))
                y += 270
            page = N("LinearLayout", "page_cart", b=(0, 279, 1080, 2192), kids=[
                N("ScrollView", "", b=(0, 279, 1080, 2000), kids=[N("LinearLayout", "list_cart", b=(32, 311, 1048, max(y, 400)), kids=rows)] if rows else
                  [N("TextView", "cart_empty", "购物车是空的", (32, 600, 1048, 680))]),
                N("LinearLayout", "", b=(0, 2000, 1080, 2192), kids=[N("TextView", "cart_total", "合计 " + yuan(total), (32, 2040, 600, 2120)),
                                                                  N("Button", "btn_checkout", "去结算", (760, 2030, 1048, 2150), clickable=True, enabled=bool(rows))])])
        else:
            page = N("LinearLayout", "page_" + st["tab"], b=(0, 279, 1080, 2192), kids=[N("TextView", "", "（模拟器里没有做这一页）", (32, 600, 1048, 680))])
        tabs = (("tab_products", "商品"), ("tab_cart", "购物车"), ("tab_orders", "订单"), ("tab_me", "我的"))
        inner = N("LinearLayout", "", b=(0, 279, 1080, 2337), kids=[N("FrameLayout", "pages", b=(0, 279, 1080, 2192), kids=[page]),
                                                                  N("LinearLayout", "bottom_nav", b=(0, 2195, 1080, 2337), kids=[
                                                                      N("TextView", rid, txt, (270 * i, 2195, 270 * i + 270, 2337), clickable=True, selected=rid == "tab_" + st["tab"]) for i, (rid, txt) in enumerate(tabs)])])
    return N("FrameLayout", "", b=(0, 0, 1080, 2400), kids=[N("ViewGroup", "android:id/decor_content_parent", b=(0, 0, 1080, 2337), kids=[
        N("FrameLayout", "android:id/action_bar_container", b=(0, 132, 1080, 279), kids=[N("ViewGroup", "android:id/action_bar", b=(0, 132, 1080, 279), kids=[N("TextView", "", "但问商城", (42, 166, 254, 244))])]),
        N("FrameLayout", "android:id/content", b=(0, 279, 1080, 2337), kids=[inner])])])


def windows(st, peek=False):
    """现在屏幕上的窗口。peek=False 时算一次「读界面」：刚启动后的头几次还是桌面。"""
    launcher = N("FrameLayout", "", b=(0, 0, 1080, 2400), kids=[N("FrameLayout", "android:id/content", b=(0, 0, 1080, 2400), kids=[N("FrameLayout", "launcher", b=(0, 0, 1080, 2400), pkg=LAUNCHER, kids=[
        N("TextView", "", "Gmail", (309, 1483, 519, 1755), a11y="Gmail"), N("TextView", "", "Messages", (328, 1873, 501, 2068), a11y="Messages：验证码 123456"),
        N("FrameLayout", "search_container_hotseat", b=(75, 2125, 1004, 2290), pkg=LAUNCHER, a11y="Search")])])])
    if st.get("fg") != APP or st.get("dead"):          # dead：系统说应用在前台，屏幕上却一直是桌面（真机上清数据启动偶尔这样）
        return [launcher]
    if st.get("lag", 0) > 0 and not peek:
        st["lag"] -= 1
        return [launcher]
    if st["page"] == "home" and st["promo"]:
        return [N("FrameLayout", "", b=(0, 837, 1080, 1632), kids=[N("FrameLayout", "android:id/content", b=(0, 837, 1080, 1632), kids=[N("LinearLayout", "promo", b=(74, 911, 1006, 1558), kids=[
            N("TextView", "promo_title", "新人专享", (434, 969, 646, 1047)), N("TextView", "promo_text", "标准配送满 199 元免运费\n快去挑选心仪的商品吧", (321, 1073, 758, 1185)),
            N("Button", "btn_promo_go", "去看看", (132, 1232, 948, 1358), clickable=True), N("Button", "btn_promo_close", "关闭", (132, 1384, 948, 1500), clickable=True)])])])]
    out = [app_window(st)]
    if st["kb"] and st["focus"]:
        keys = [N("FrameLayout", "key_pos_%d" % i, b=(5 + 107 * (i % 10), 1650 + 150 * (i // 10), 112 + 107 * (i % 10), 1790 + 150 * (i // 10)), pkg=IME, a11y="qwertyuiopasdfghjklzxcvbnm,.  "[i].strip() or "space", clickable=True)
                for i in range(30)]
        out.append(N("FrameLayout", "", b=(0, 132, 1080, 2400), kids=[N("LinearLayout", "android:id/parentPanel", b=(0, 1517, 1080, 2274), kids=[N("FrameLayout", "keyboard_holder", b=(0, 1517, 1080, 2274), pkg=IME, kids=keys)]),
                                                                    N("FrameLayout", "android:id/input_method_navigation_bar_view", b=(0, 2274, 1080, 2400))]))
    return out


def tree(st):
    bar = N("FrameLayout", "", b=(0, 0, 1080, 132), kids=[N("FrameLayout", "com.android.systemui:id/status_bar", b=(0, 0, 1080, 132), kids=[N("ImageView", "", b=(128, 1, 186, 132), a11y="银行 notification: 您的余额 8888 元")])])
    return {"ui_schema": {"platform": "android", "abbreviations": {"b": "bounds", "txt": "text", "rid": "resource-id", "c": "children"}}, "elements": [{"enabled": False, "c": windows(st) + [bar]}]}


def _b(n):
    m = re.match(r"\[(\d+),(\d+)\]", n.get("b", ""))
    return (int(m.group(2)), int(m.group(1))) if m else (10 ** 6, 10 ** 6)


def find(st, sel):
    """按 Maestro 的规矩找：id、文字是正则，整段匹配、不分大小写；文字也匹配提示语和无障碍描述；index 按从上到下、从左到右数。返回 (控件, 出错信息)。"""
    if isinstance(sel, str):
        sel = {"text": sel}
    if "point" in sel:
        return {"rid": ""}, ""
    hits, stack = [], list(windows(st, peek=True))
    while stack:
        n = stack.pop()
        stack.extend(n.get("c") or [])
        rid = n.get("rid", "")
        if "id" in sel and not (re.fullmatch(str(sel["id"]), rid, re.I) or re.fullmatch(str(sel["id"]), rid.split("/")[-1], re.I)):
            continue
        if "text" in sel and not any(re.fullmatch(str(sel["text"]), n.get(k, ""), re.I | re.S) for k in ("txt", "hint", "a11y") if n.get(k)):
            continue
        if "id" in sel or "text" in sel:
            hits.append(n)
    hits.sort(key=_b)
    idx = int(sel.get("index") or 0)
    if idx < len(hits):
        return {**hits[idx], "_i": idx}, ""
    return None, "Element not found: " + ("Id matching regex: " + str(sel["id"]) if "id" in sel else "Text matching regex: " + str(sel.get("text"))) + (f", Index: {idx}" if idx else "")


def tap(st, n):
    rid, i = n.get("rid", "").split("/")[-1], n.get("_i", 0)
    if rid in ("input_username", "input_password", "input_search"):
        st.update(focus=rid, kb=True)
        return
    if rid == "btn_login":
        u, p = st["user"], st["pwd"]
        err = "请输入用户名" if not u else "请输入密码" if not p else "用户名或密码错误" if u not in ("demo", "locked") or p != "demo123" else "账号已被锁定" if u == "locked" else ""
        st.update(error=err, focus="", kb=False)
        if not err:
            st.update(page="home", tab="products", logged=True, promo=not st["seen_promo"], seen_promo=True)
    elif rid in ("btn_promo_close", "btn_promo_go"):
        st["promo"] = False
    elif rid == "btn_search":
        st.update(query=st["search"], focus="", kb=False)
    elif rid in CATS:
        st["cat"] = CATS[rid]
    elif rid in ("tab_products", "tab_cart", "tab_orders", "tab_me"):
        st.update(tab=rid[4:], focus="", kb=False)
    elif rid == "btn_add_cart":
        # 一行里的按钮：按它在屏幕上是第几个算
        rows = shown(st)[:6]
        if i < len(rows):
            st["cart"][str(rows[i][0])] = st["cart"].get(str(rows[i][0]), 0) + 1
    elif rid in ("btn_plus", "btn_minus", "btn_delete"):
        keys = list(st["cart"])
        if i < len(keys):
            k = keys[i]
            st["cart"][k] += 1 if rid == "btn_plus" else -1 if rid == "btn_minus" else -10 ** 6
            if st["cart"][k] <= 0:
                del st["cart"][k]


def _label(sel):
    """真的 Maestro 在报错里怎么称呼一个控件：按 id 找的写 id: xxx，按文字找的写 "xxx"。"""
    return '"%s"' % sel if isinstance(sel, str) else "id: %s" % sel["id"] if sel.get("id") else '"%s"' % sel.get("text")


def run(st, conf, cmds, env, base="", depth=0):
    """执行一组命令。返回出错信息（成功是空串）。"""
    env = {**env, **{str(k): str(v) for k, v in (conf.get("env") or {}).items()}}
    sub = lambda v: re.sub(r"\$\{(\w+)\}", lambda m: env.get(m.group(1), "undefined"), v) if isinstance(v, str) else {k: sub(x) for k, x in v.items()} if isinstance(v, dict) else v
    for c in cmds or []:
        name, val = (c, None) if isinstance(c, str) else next(iter(c.items()))
        val = sub(val)
        if name == "launchApp":
            target = (val.get("appId") if isinstance(val, dict) else val) or conf.get("appId")
            if target != APP or APP not in st.get("apps", {}):
                return f"Unable to launch app {target}"
            clear, was_fg, flag = isinstance(val, dict) and bool(val.get("clearState")), st.get("fg") == APP, os.environ.get("FAKE_RANGE_FAIL_NEXT", "")
            if clear:
                st.update(json.loads(json.dumps(FRESH)))
            # 真机上见过的毛病：应用还在前台时清数据再启动，有时起不来。FAKE_RANGE_COLD_FAIL=1 时每次都这样；
            # FAKE_RANGE_FAIL_NEXT 指向的文件存在时，接下来的清数据启动无论如何起不来（文件里写次数，用完删掉）
            left = int((open(flag).read().strip() or "1")) if clear and flag and os.path.exists(flag) else 0          # 文件里写的是还要失败几次
            st["dead"] = clear and ((bool(os.environ.get("FAKE_RANGE_COLD_FAIL")) and was_fg) or left > 0)
            if left > 1:
                open(flag, "w").write(str(left - 1))
            elif left == 1:
                os.remove(flag)
            came_from_outside = st.get("fg") != APP
            st.update(fg=APP, page="home" if st["logged"] else "login", focus="", kb=False, error="", promo=False)
            if came_from_outside:
                st["lag"] = int(os.environ.get("FAKE_RANGE_LAG", "1"))
        elif name in ("stopApp", "killApp"):
            st["fg"] = LAUNCHER
        elif name == "clearState":
            st.update(json.loads(json.dumps(FRESH)))
        elif st.get("fg") != APP:
            return "Element not found: the app is not in the foreground"
        elif name in ("tapOn", "longPressOn", "doubleTapOn"):
            n, miss = find(st, val)
            if miss:
                return miss
            tap(st, n)
        elif name in ("assertVisible", "assertNotVisible"):
            n, miss = find(st, val)
            if (name == "assertVisible") == bool(miss):
                return "Assertion is false: %s is %svisible" % (_label(val), "" if name == "assertVisible" else "not ")
        elif name in ("extendedWaitUntil", "scrollUntilVisible"):
            want = val.get("visible") or val.get("element") if isinstance(val, dict) else None
            gone = val.get("notVisible") if isinstance(val, dict) else None
            if want is not None and find(st, want)[1]:          # 真的 Maestro（2.12）等不到时报的是断言不成立，不是「找不到控件」
                return "Assertion is false: %s is visible" % _label(want) if name == "extendedWaitUntil" else find(st, want)[1]
            if gone is not None and not find(st, gone)[1]:
                return "Assertion is false: %s is not visible" % _label(gone)
        elif name == "inputText":
            if st["focus"]:
                key = {"input_username": "user", "input_password": "pwd", "input_search": "search"}[st["focus"]]
                st[key] += str(val)
        elif name == "eraseText":
            if st["focus"]:
                st[{"input_username": "user", "input_password": "pwd", "input_search": "search"}[st["focus"]]] = ""
        elif name == "hideKeyboard":
            st["kb"] = False
        elif name == "pressKey":
            if str(val).lower() == "enter" and st["focus"] == "input_search":
                st.update(query=st["search"], focus="", kb=False)
            elif str(val).lower() == "back":
                name = "back"
        elif name == "runFlow" and isinstance(val, dict) and ("commands" in val or "when" in val):
            when = val.get("when") or {}
            if ("visible" in when and find(st, when["visible"])[1]) or ("notVisible" in when and not find(st, when["notVisible"])[1]):
                continue                                           # 条件不成立：跳过这一组
            if "commands" in val:
                err = run(st, {}, val["commands"], env, base, depth + 1)
            else:
                err = run(st, conf, [{"runFlow": val["file"]}], env, base, depth)
            if err:
                return err
        elif name == "runFlow":
            import yaml
            path = val.get("file") if isinstance(val, dict) else val
            if depth > 4 or not path or not base:
                return f"Failed to run flow: {path}"
            full = os.path.normpath(os.path.join(base, str(path)))
            try:
                docs = [d for d in yaml.safe_load_all(open(full, encoding="utf-8")) if d is not None]
            except (OSError, yaml.YAMLError) as exc:
                return f"Failed to parse file {path}: {exc}"
            sub_env = {**env, **{str(k): str(v) for k, v in ((val.get("env") or {}) if isinstance(val, dict) else {}).items()}}
            err = run(st, docs[0] if len(docs) > 1 else {}, docs[-1], sub_env, os.path.dirname(full), depth + 1)
            if err:
                return err
        if name == "back":
            if st["kb"]:
                st["kb"] = False
            elif st["promo"]:
                st["promo"] = False
            else:
                st["fg"] = LAUNCHER
    return ""


def run_text(path, text, env=None, base="", need_config=True):
    import yaml
    try:
        docs = [d for d in yaml.safe_load_all(text) if d is not None]
    except yaml.YAMLError as exc:
        return f"Failed to parse file: {exc}"
    if len(docs) < 2 or not isinstance(docs[0], dict):
        if need_config:
            return "Config Section Required at C:\\Temp\\maestro-flow123.yaml:1:1"
        docs = [{}, docs[0] if docs else []]
    st = load(path)
    err = run(st, docs[0], docs[1], dict(env or {}), base)
    save(path, st)
    return err
