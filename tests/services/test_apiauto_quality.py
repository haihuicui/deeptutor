"""Case-quality features: business envelope (HTTP 200 + body code), AI repair of
execution failures, data-level rule assertions, assertion strength + publish gate."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from deeptutor.services.apiauto import envelope as envelope_mod
from deeptutor.services.apiauto import generate
from deeptutor.services.apiauto.assets import apply_import
from deeptutor.services.apiauto.engine import CaseRunner, load_environment
from deeptutor.services.apiauto.importers import import_document
from deeptutor.services.webauto.store import WebAutoStore

CURLS = """curl 'http://fec.test/cms/home/index'
curl 'http://fec.test/catalog/product/index?product_id=3'
curl -X POST 'http://fec.test/checkout/cart/add' -d 'product_id=3&qty=1'
curl 'http://fec.test/checkout/cart/index'
"""


class FecShop:
    """Fecmall-like fake: HTTP is always 200, the verdict is ``code`` in the body."""

    def __init__(self) -> None:
        self.cart: dict[str, int] = {}
        self.calls: list[tuple[str, str]] = []
        self.broken_detail = False

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @staticmethod
    def ok(data: Any) -> httpx.Response:
        return httpx.Response(200, json={"code": 200, "message": "process success", "data": data})

    @staticmethod
    def err(code: int, msg: str) -> httpx.Response:
        return httpx.Response(200, json={"code": code, "message": msg, "data": ""})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls.append((method, path))
        if path == "/cms/home/index":
            return self.ok({"productList": [{"product_id": "3", "name": "衬衫"}, {"product_id": "4", "name": "裙子"}]})
        if path == "/catalog/product/index":
            pid = request.url.params.get("product_id")
            if not pid:
                return self.err(1400002, "request get param: 'product_id' can not empty")
            if self.broken_detail:
                return self.ok({"product": {"_id": "999", "name": "wrong"}})
            return self.ok({"product": {"_id": pid, "name": "衬衫", "price_info": {"price": {"value": "22.00"}}}})
        if path == "/checkout/cart/add" and method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if not form.get("product_id") or not form.get("qty"):
                return self.err(1400002, "request post param: 'product_id' and 'qty' can not empty")
            self.cart[form["product_id"]] = self.cart.get(form["product_id"], 0) + int(form["qty"])
            return self.ok({"items_count": sum(self.cart.values())})
        if path == "/checkout/cart/index":
            return self.ok({"cart_info": {"items_count": sum(self.cart.values()),
                                          "products": [{"product_id": k, "qty": v} for k, v in self.cart.items()]}})
        return httpx.Response(404, text="not found")


@pytest.fixture()
def ws(tmp_path):
    store = WebAutoStore(tmp_path / "webauto" / "webauto.db")
    yield store, tmp_path / "webauto"
    store._conn.close()


def _run(coro):
    return asyncio.run(coro)


def setup_fec(store) -> dict[str, Any]:
    app_id = store.create_app(name="fec")
    env_id = store.create_env(app_id=app_id, name="test", base_url="http://fec.test")
    out = apply_import(store, import_document(CURLS), app_id=app_id, created_by="t", service_name="fecmall")
    return {"app_id": app_id, "env_id": env_id, "service_id": out["service"]["id"]}


def set_envelope(store, service_id: int, **over: Any) -> None:
    env = {"enabled": True, "code_path": "$.code", "success": [200], "message_path": "$.message", "data_path": "$.data",
           "errors_http_200": True, "enforce": True, **over}
    row = store.api_get_service(service_id)
    store.api_update_service(service_id, {"meta": {**(row.get("meta") or {}), "envelope": env}})


async def _exec(store, root, env_id, content, shop):
    env = load_environment(store, root, env_id)
    async with CaseRunner(store, root, env, run_id="t", transport=shop.transport()) as runner:
        return await runner.run_case({"content": content, "kind": "dsl"})


# ---------------------------------------------------------------------------
# P0-A business envelope
# ---------------------------------------------------------------------------


def test_detect_envelope_from_samples():
    fec = [("GET /a", 200, {"code": 200, "message": "process success", "data": {"x": 1}}),
           ("GET /b", 200, {"code": 200, "message": "process success", "data": []}),
           ("POST /c", 200, {"code": 1400002, "message": "can not empty", "data": ""})]
    env = envelope_mod.detect(fec)
    assert env and env["code_path"] == "$.code" and env["success"] == [200]
    assert env["errors_http_200"] is True and env["message_path"] == "$.message" and env["data_path"] == "$.data"
    # resource-style API (Petstore): "status" is a domain field, not a verdict → nothing detected
    pet = [("GET /pet/1", 200, {"id": 1, "name": "doggie", "status": "available", "photoUrls": []}),
           ("GET /store/order/1", 200, {"id": 1, "petId": 1, "status": "placed", "complete": True}),
           ("GET /user/u", 200, {"id": 2, "username": "u", "userStatus": 1})]
    assert envelope_mod.detect(pet) is None


def test_engine_business_failure_is_not_a_pass(ws):
    store, root = ws
    ctx = setup_fec(store)
    shop = FecShop()
    status_only = "name: x\nservice: fecmall\nsteps:\n  - api: GET /catalog/product/index\n    request: {url: /catalog/product/index}\n    assert: [{status: 2xx}]\n"
    # without an envelope the old behaviour: HTTP 200 → passed (the problem being fixed)
    assert _run(_exec(store, root, ctx["env_id"], status_only, shop))["status"] == "passed"
    set_envelope(store, ctx["service_id"])
    res = _run(_exec(store, root, ctx["env_id"], status_only, shop))
    assert res["status"] == "failed"
    implicit = [a for a in res["steps"][0]["assertions"] if a.get("implicit")]
    assert implicit and implicit[0]["actual"] == 1400002 and "can not empty" in implicit[0]["message"]
    # an old-style negative case expecting 4xx: HTTP 200 + business failure is the declared rejection
    negative = status_only.replace("status: 2xx", "status: 400")
    neg = _run(_exec(store, root, ctx["env_id"], negative, shop))
    assert neg["status"] == "passed" and neg["steps"][0]["assertions"][0]["envelope"]
    ok = status_only.replace("request: {url: /catalog/product/index}", "request: {url: /catalog/product/index, params: {product_id: 3}}")
    assert _run(_exec(store, root, ctx["env_id"], ok, shop))["status"] == "passed"


def test_classification_and_clustering_of_business_failures():
    from deeptutor.services.apiauto.runexec import classify_step

    res = {"status": "failed", "steps": [{"phase": "step", "status": "failed", "error_kind": "assertion", "method": "GET",
                                           "url": "http://fec.test/x", "response": {"status": 200},
                                           "assertions": [{"type": "envelope", "op": "in", "expected": [200], "actual": 1400002,
                                                           "passed": False, "envelope": True, "message": "业务码 1400002"}]}]}
    cat, reason = generate.classify_result(res, {"polarity": "positive"})
    assert cat == "case_issue" and "业务失败" in reason  # → repair loop, never a pass
    cat2, _ = generate.classify_result(res, {"polarity": "negative", "design_method": "auth"})
    assert cat2 == "defect"
    category, detail = classify_step(res["steps"][0])
    assert category == "assertion" and "1400002" in detail


def test_generation_detects_envelope_and_adds_code_assertions(ws):
    store, root = ws
    ctx = setup_fec(store)
    shop = FecShop()
    store.api_create_gen_job("genv", app_id=ctx["app_id"], source_kind="defs", config={}, created_by="t")
    job = generate.GenJob(store, root, "genv", {"app_id": ctx["app_id"], "env_id": ctx["env_id"], "use_ai": False, "per_api": 4},
                          actor="t", transport=shop.transport())
    _run(job.run())
    j = store.api_get_gen_job("genv")
    assert j["status"] == "done", j.get("error")
    saved = store.api_get_service(ctx["service_id"])["meta"]["envelope"]
    assert saved["code_path"] == "$.code" and saved["source"] == "auto"
    cases, _ = store.api_list_cases(ids=j["case_ids"], limit=100)
    assert cases
    for c in cases:
        full = store.api_get_case(c["id"])
        assert "$.code" in full["content"], full["content"]
    assert any("业务成功约定" in line["msg"] for line in j["log"])
    # explicitly disabled → never re-detected
    store.api_update_service(ctx["service_id"], {"meta": {"envelope": {"enabled": False}}})
    store.api_create_gen_job("genv2", app_id=ctx["app_id"], source_kind="defs", config={}, created_by="t")
    job2 = generate.GenJob(store, root, "genv2", {"app_id": ctx["app_id"], "env_id": ctx["env_id"], "use_ai": False},
                           actor="t", transport=shop.transport())
    _run(job2.run())
    assert store.api_get_service(ctx["service_id"])["meta"]["envelope"] == {"enabled": False}


def test_ai_case_negative_step_uses_business_code():
    env = envelope_mod.normalize({"code_path": "$.code", "success": [200], "errors_http_200": True})
    case = {"steps": [{"api": "GET /x", "assert": [{"status": 400}]}, {"api": "GET /y", "assert": [{"status": 200}]}]}
    assert envelope_mod.apply_to_case(case, lambda s: env) == 2
    assert case["steps"][0]["assert"] == [{"jsonpath": "$.code", "not_equals": 200}]
    assert case["steps"][1]["assert"][-1] == {"jsonpath": "$.code", "equals": 200}
    assert generate._polarity({"steps": [case["steps"][0]]}) == "negative"


# ---------------------------------------------------------------------------
# P0-B repair gating
# ---------------------------------------------------------------------------


def _step(status=200, kind="assertion", asserts=(), phase="step", error=""):
    return {"phase": phase, "status": "failed", "error_kind": kind, "error": error, "response": {"status": status},
            "assertions": list(asserts), "name": "s"}


def test_repair_gate_matrix():
    from deeptutor.services.apiauto.repair import gate

    pos = {"steps": [{"api": "GET /x", "assert": [{"status": 200}]}]}
    neg = {"steps": [{"api": "GET /x", "assert": [{"jsonpath": "$.code", "not_equals": 200}]}]}
    biz_fail = {"type": "envelope", "op": "in", "passed": False, "envelope": True, "actual": 1400002, "message": "can not empty"}
    biz_ok = {"type": "jsonpath", "op": "not_equals", "passed": False, "envelope": True, "actual": 200}
    assert gate([_step(500, asserts=[{"type": "status", "passed": False}])], pos)["kind"] == "defect"
    assert gate([_step(503)], pos)["kind"] == "env"
    assert gate([_step(0, kind="env", error="connect timeout")], pos)["kind"] == "env"
    assert gate([_step(401, asserts=[{"type": "status", "passed": False}])], pos)["kind"] == "auth"
    r = gate([_step(200, asserts=[biz_fail])], pos)
    assert r["repairable"] and r["kind"] == "request" and "1400002" in r["reason"]
    assert gate([_step(400, asserts=[{"type": "status", "passed": False, "message": "x"}])], pos)["kind"] == "request"
    assert gate([_step(200, asserts=[biz_ok])], neg) == {**gate([_step(200, asserts=[biz_ok])], neg), "repairable": False, "kind": "defect"}
    assert gate([_step(200, kind="case", error="unresolved variable pid")], pos)["kind"] == "data"
    assert gate([_step(200, asserts=[{"type": "schema", "passed": False}])], pos)["kind"] == "contract"
    v = gate([_step(200, asserts=[{"type": "jsonpath", "target": "$.data.name", "passed": False, "message": "x"}])], pos)
    assert v["repairable"] and v["kind"] == "value" and v["advice"]


def test_sanitize_keeps_step_auth_and_repair_restores_it():
    from deeptutor.services.apiauto.repair import _keep_step_auth

    defs = {("GET", "/x"): {"method": "GET", "path": "/x", "body": {}}}
    case, _ = generate.sanitize_ai_case({"name": "n", "steps": [{"api": "GET /x", "auth": "none", "sleep_ms": 50,
                                                                  "assert": [{"status": 200}]}]}, defs, service="s")
    assert case["steps"][0]["auth"] == "none" and case["steps"][0]["sleep_ms"] == 50
    original = {"steps": [{"name": "a", "auth": "none"}, {"name": "b"}]}
    fixed = {"steps": [{"name": "a"}, {"name": "b"}]}
    _keep_step_auth(fixed, original)
    assert fixed["steps"][0]["auth"] == "none" and "auth" not in fixed["steps"][1]


# ---------------------------------------------------------------------------
# P1-B data-level rule assertions
# ---------------------------------------------------------------------------


def test_rule_data_assertions_on_petshop(ws):
    from deeptutor.services.apiauto import rules
    from tests.services.apiauto_mock import PetShop, openapi_text, setup_env

    store, root = ws
    ctx = setup_env(store, root)
    defs = store.api_list_defs()
    cases = rules.generate_rule_cases(defs, strategies=["positive", "data_checks"], per_api=1,
                                      service_names={d["service_id"]: "petshop" for d in defs}, all_defs=defs)
    by = {c["steps"][0]["api"]: c for c in cases}
    create = by["POST /pets"]["steps"][0]["assert"]
    assert any(a.get("jsonpath") == "$.status" and "equals" in a for a in create), create
    lst = by["GET /pets"]["steps"][0]["assert"]
    assert any(a.get("jsonpath") == "$" and a.get("length", {}).get("lte") for a in lst), lst
    dele = by.get("DELETE /pets/{petId}")
    assert dele and dele["steps"][-1]["name"] == "删除后查询应不存在" and dele["steps"][-1]["assert"] == [{"status": 404}]
    # they pass against the (correct) fake server
    shop = PetShop()
    for c in (by["POST /pets"], by["GET /pets"], dele):
        body = {k: v for k, v in c.items() if not k.startswith("_")}
        res = _run(_exec(store, root, ctx["env_id"], generate.dump_case(body), shop))
        assert res["status"] == "passed", (c["name"], [s.get("error") for s in res["steps"]])


def test_match_every_allows_empty_lists():
    from deeptutor.services.apiauto.assertions import AssertionContext, evaluate

    def run(body, mode):
        ctx = AssertionContext(status=200, headers={}, body=body, text="", latency_ms=1, variables={})
        return _run(evaluate({"jsonpath": "$[*].status", "equals": "sold", "match": mode}, ctx))["passed"]

    assert run([], "every") is True and run([], "all") is False
    assert run([{"status": "sold"}, {"status": "x"}], "every") is False
    assert run([{"status": "sold"}], "every") is True


# ---------------------------------------------------------------------------
# P1-D assertion strength
# ---------------------------------------------------------------------------


def test_assertion_strength_levels():
    from deeptutor.services.apiauto.quality import assess

    def lv(steps, **kw):
        return assess({"steps": steps}, **kw)["level"]

    assert lv([{"api": "GET /x"}]) == "none"
    assert lv([{"api": "GET /x", "assert": [{"status": 200}, {"schema": "response"}]}]) == "status"
    assert lv([{"api": "GET /x", "assert": [{"status": 200}, {"jsonpath": "$.data.id", "exists": True}]}]) == "status"
    assert lv([{"api": "GET /x", "assert": [{"status": 200}]}], implicit_business=True) == "business"
    assert lv([{"api": "GET /x", "assert": [{"status": 400}]}], implicit_business=True) == "status"  # negative: no implicit
    assert lv([{"api": "GET /x", "assert": [{"jsonpath": "$.code", "equals": 200}]}]) == "business"
    assert lv([{"api": "GET /x", "assert": [{"jsonpath": "$.ret", "equals": 0}]}], code_paths={"$.ret"}) == "business"
    assert lv([{"api": "GET /x", "assert": [{"jsonpath": "$.data.name", "equals": "a"}]}]) == "data"
    chain = [{"api": "POST /x", "extract": {"pid": "$.id"}, "assert": [{"status": 201}]},
             {"api": "GET /x/{id}", "request": {"path_params": {"id": "{{pid}}"}}, "assert": [{"jsonpath": "$.id", "equals": "{{pid}}"}]}]
    st = assess({"steps": chain})
    assert st["level"] == "cross" and any("pid" in r or "写后读" in r for r in st["reasons"])
    gone = [{"api": "DELETE /x/{id}", "request": {"path_params": {"id": "{{pre_id}}"}}, "assert": [{"status": 204}]},
            {"api": "GET /x/{id}", "request": {"path_params": {"id": "{{pre_id}}"}}, "assert": [{"status": 404}]}]
    assert assess({"setup": [{"api": "POST /x", "extract": {"pre_id": "$.id"}}], "steps": gone})["level"] == "cross"


# ---------------------------------------------------------------------------
# P2-C expectation sources · 待确认 · AI strengthening
# ---------------------------------------------------------------------------


def test_parse_business_rules():
    from deeptutor.services.apiauto.expectations import parse_rules

    rules = parse_rules("# 购物车\nR3: 加购数量必须 ≥ 1\n- 下单后订单状态为 pending\nBR-7：库存不足返回 1400005\n\n")
    assert [r["id"] for r in rules] == ["R3", "R1", "BR-7"]
    assert rules[1]["text"] == "下单后订单状态为 pending" and "1400005" in rules[2]["text"]


def test_verify_sources_marks_untraceable_values_pending():
    from deeptutor.services.apiauto.expectations import list_expectations, pending_count, resolve, verify_sources
    from deeptutor.services.apiauto.quality import assess

    case = {"name": "x", "steps": [{"name": "创建", "api": "POST /pets",
                                    "request": {"method": "POST", "url": "/pets", "json": {"name": "Tom", "status": "available"}},
                                    "assert": [
                                        {"status": 200},
                                        {"jsonpath": "$.code", "equals": 0},
                                        {"jsonpath": "$.name", "equals": "Tom", "source": "observed"},          # echo → request
                                        {"jsonpath": "$.status", "in": ["available", "sold"], "source": "doc"},  # in the enum
                                        {"jsonpath": "$.category", "equals": "dogs", "source": "doc"},          # not in the doc
                                        {"jsonpath": "$.vip", "equals": "gold", "source": "requirement", "ref": "R2"},
                                        {"jsonpath": "$.price", "equals": 99.5},                                 # no source
                                        {"jsonpath": "$.tags", "length_gt": 0},
                                    ]}]}
    defs = [{"summary": "create pet", "body": {"schema": {"properties": {"status": {"enum": ["available", "pending", "sold"]}}}}}]
    rules = [{"id": "R2", "text": "VIP 用户等级为 gold"}]
    stats = verify_sources(case, defs=defs, rules=rules, code_paths={"$.code"})
    a = case["steps"][0]["assert"]
    assert a[1]["source"] == "convention" and not a[1].get("pending")
    assert a[2]["source"] == "request" and not a[2].get("pending")
    assert a[3]["source"] == "doc" and not a[3].get("pending")
    assert a[4]["pending"] is True and stats["downgraded"] == 1
    assert a[5]["source"] == "requirement" and not a[5].get("pending")
    assert a[6]["pending"] is True and a[6]["source"] == "observed"
    assert not a[7].get("pending")
    assert pending_count(case) == 2 and stats["pending"] == 2
    # pending expectations do not count toward strength
    only_pending = {"name": "y", "steps": [{"name": "s", "api": "GET /pets", "request": {}, "assert": [
        {"status": 200}, {"jsonpath": "$.price", "equals": 99.5, "pending": True}]}]}
    st = assess(only_pending)
    assert st["level"] == "status" and st["pending"] == 1
    # confirm → reviewed (counts); reject → removed
    confirmed, changed = resolve(only_pending, None, "confirm", actor="alice")
    assert len(changed) == 1 and confirmed["steps"][0]["assert"][1]["source"] == "reviewed"
    assert assess(confirmed)["level"] == "data"
    rejected, _ = resolve(case, ["0.4"], "reject")
    assert len(rejected["steps"][0]["assert"]) == 7 and pending_count(rejected) == 1
    assert [e["key"] for e in list_expectations(rejected) if e["pending"]] == ["0.5"]


def test_meta_keys_are_not_business_expectations():
    from deeptutor.services.apiauto.dsl import business_expectations, keep_assert_meta

    tagged = {"steps": [{"assert": [{"jsonpath": "$.a", "equals": 1, "source": "doc", "ref": "x"}, {"status": 200}]}]}
    plain = {"steps": [{"assert": [{"jsonpath": "$.a", "equals": 1}, {"status": 200}]}]}
    assert business_expectations(tagged) == business_expectations(plain)
    keep_assert_meta(plain, tagged)
    assert plain["steps"][0]["assert"][0]["source"] == "doc"


def test_pending_failure_is_unconfirmed_not_defect():
    from deeptutor.services.apiauto import repair as repair_mod
    from deeptutor.services.apiauto.runexec import classify_step

    step = _step(asserts=[{"type": "jsonpath", "target": "$.price", "passed": False, "pending": True, "message": "x"}])
    assert classify_step(step)[0] == "unconfirmed"
    cat, _ = generate.classify_result({"status": "failed", "steps": [step]}, {"polarity": "positive", "source": "ai"})
    assert cat == "uncertain"
    case = {"name": "x", "steps": [{"name": "s", "assert": [{"jsonpath": "$.price", "equals": 1, "pending": True}]}]}
    g = repair_mod.gate([step], case)
    assert g["repairable"] is False and g["kind"] == "unconfirmed"


def test_merge_additions_is_add_only():
    from deeptutor.services.apiauto.strengthen import merge_additions

    original = {"name": "o", "setup": [{"name": "登录", "api": "POST /login", "request": {"method": "POST", "form": {"u": "a"}}}],
                "steps": [{"name": "加购", "api": "POST /cart/add", "request": {"method": "POST", "form": {"qty": 1}},
                           "extract": {"n": "$.data.n"}, "assert": [{"status": 200}]}]}
    proposed = {"name": "p", "setup": [original["setup"][0], {"name": "前", "api": "GET /cart", "request": {"method": "GET"}},
                                       {"name": "清空", "api": "POST /cart/clear", "request": {"method": "POST"}}],
                "steps": [{"name": "加购", "api": "POST /cart/add", "request": {"method": "POST", "form": {"qty": 5}},
                           "extract": {"n": "$.other", "m": "$.data.m"}, "assert": [{"jsonpath": "$.data.n", "gte": 1}]},
                          {"name": "后", "api": "GET /cart", "request": {"method": "GET"}, "assert": [{"expr": "a == b"}]},
                          {"name": "再加", "api": "POST /cart/add", "request": {"method": "POST"}, "assert": [{"status": 200}]}]}
    merged, info = merge_additions(original, proposed)
    assert [s["name"] for s in merged["setup"]] == ["登录", "前"]
    main = merged["steps"][0]
    assert main["request"]["form"] == {"qty": 1} and main["extract"] == {"n": "$.data.n", "m": "$.data.m"}
    assert main["assert"][0] == {"status": 200} and len(main["assert"]) == 2  # original first, the addition after
    assert [s["name"] for s in merged["steps"]] == ["加购", "后"] and len(info["new_asserts"]) == 2
    assert any("请求被改动" in n for n in info["rejected"]) and any("写操作" in n for n in info["rejected"])


def test_ai_strengthen_on_fecmall(ws, monkeypatch):
    """Status-only add-to-cart → state-change check (cart count +1), a rule-backed check,
    an untraceable claim (待确认) and a rule conflicting with reality (dropped, reported)."""
    from deeptutor.services.apiauto import strengthen as st_mod

    store, root = ws
    ctx = setup_fec(store)
    set_envelope(store, ctx["service_id"])
    row = store.api_get_service(ctx["service_id"])
    store.api_update_service(ctx["service_id"], {"meta": {**row["meta"], "business_rules":
                                                          "R1: 加购成功后 items_count 为 999\nR2: 加购成功提示 process success"}})
    content = ("name: 加入购物车\nservice: fecmall\npriority: P0\nsteps:\n  - name: 加购\n    api: POST /checkout/cart/add\n"
               "    request: {form: {product_id: '3', qty: 1}}\n    assert: [{status: 200}]\n")
    cid = store.api_create_case({"app_id": ctx["app_id"], "service_id": ctx["service_id"], "title": "加入购物车",
                                 "content": content, "source": "ai", "status": "validated"}, author="t")
    shop = FecShop()
    seen: list[str] = []

    async def fake_llm(prompt, **kw):
        seen.append(prompt)
        return {"note": "增加购物车数量变化校验", "case": {
            "name": "改名", "service": "fecmall",
            "setup": [{"name": "加购前查询", "api": "GET /checkout/cart/index",
                       "extract": {"before": "$.data.cart_info.items_count"}}],
            "steps": [{"name": "加购", "api": "POST /checkout/cart/add", "request": {"form": {"product_id": "3", "qty": 2}},
                       "assert": [{"status": 200},
                                  {"jsonpath": "$.message", "equals": "process success", "source": "requirement", "ref": "R2"},
                                  {"jsonpath": "$.message", "contains": "success", "source": "doc"},
                                  {"jsonpath": "$.data.items_count", "equals": 999, "source": "requirement", "ref": "R1"}]},
                      {"name": "加购后查询", "api": "GET /checkout/cart/index",
                       "extract": {"after": "$.data.cart_info.items_count"},
                       "assert": [{"expr": "after == before + 1", "source": "convention"}]},
                      {"name": "再加一次", "api": "POST /checkout/cart/add", "request": {"form": {"product_id": "4", "qty": 1}},
                       "assert": [{"status": 200}]}]}}

    monkeypatch.setattr(st_mod, "llm_json", fake_llm)

    async def go():
        job = st_mod.start_strengthen(store, root, [cid], env_id=ctx["env_id"], actor="t", transport=shop.transport())
        await st_mod.wait_strengthen(job, timeout=60)
        return store.api_get_gen_job(job)

    job = _run(go())
    assert job["status"] == "done", job
    p = job["stats"]["proposals"][0]
    assert p["status"] == "verified", p
    assert p["before"]["level"] == "business" and p["after"]["level"] == "cross"
    assert p["added"] == 3 and p["pending"] == 1, p
    assert len(p["conflicts"]) == 1 and p["conflicts"][0]["ref"] == "R1"
    assert any("请求被改动" in n for n in p["notes"]) and any("写操作" in n for n in p["notes"])
    assert "R2: 加购成功提示 process success" in seen[0] and "items_count" in seen[0]
    assert "不要迁就实际响应" in seen[0]
    from deeptutor.services.apiauto.dsl import parse_case

    new = parse_case(p["content"])
    assert new["name"] == "加入购物车" and new["steps"][0]["request"]["form"]["qty"] == 1
    assert [s["name"] for s in new["steps"]] == ["加购", "加购后查询"]
    assert ("POST", "/checkout/cart/add") in shop.calls
    # nothing saved by the job
    assert store.api_get_case(cid)["version"] == 1
    # the proposal passes on its own
    res = _run(_exec(store, root, ctx["env_id"], p["content"], shop))
    assert res["status"] == "passed", [s.get("error") for s in res["steps"]]


def test_ai_strengthen_additions_format(ws, monkeypatch):
    from deeptutor.services.apiauto import strengthen as st_mod

    store, root = ws
    ctx = setup_fec(store)
    set_envelope(store, ctx["service_id"])
    content = ("name: 购物车\nservice: fecmall\nsteps:\n  - name: 加购\n    api: POST /checkout/cart/add\n"
               "    request: {form: {product_id: '3', qty: 2}}\n    assert: [{status: 200}]\n")
    cid = store.api_create_case({"service_id": ctx["service_id"], "title": "购物车", "content": content}, author="t")
    cart_def = next(d for d in store.api_list_defs() if d["path"] == "/checkout/cart/index")
    store.api_save_step_results("seed", 1, [{"iteration": 0, "index": 0, "phase": "step", "name": "cart", "api_def_id": cart_def["id"],
                                             "method": "GET", "url": "/checkout/cart/index", "status": "passed",
                                             "response": {"status": 200, "body": {"code": 200, "data": {"cart_info": {
                                                 "items_count": 1, "cart_id": "SAMPLE_CART_42"}}}}}])
    answers = [
        {"steps": []},  # unusable first answer → retried with feedback
        {"note": "校验回显与数量变化",
         "add_asserts": [{"step": 0, "assert": {"jsonpath": "$.data.items_count", "gte": 2, "source": "convention"}},
                         {"step": "加购", "assert": {"jsonpath": "$.message", "equals": "process success", "source": "observed"}},
                         {"step": 5, "assert": {"jsonpath": "$.x", "equals": 1}}],
         "setup_append": [{"name": "前", "api": "GET /checkout/cart/index", "extract": {"before": "$.data.cart_info.items_count"}}],
         "steps_append": [{"name": "后", "api": "GET /checkout/cart/index", "extract": {"after": "$.data.cart_info.items_count"},
                           "assert": [{"expr": "after == before + 2"}]},
                          {"name": "未知", "api": "GET /nope", "assert": [{"status": 200}]}]},
    ]
    prompts: list[str] = []

    async def fake_llm(prompt, **kw):
        prompts.append(prompt)
        return answers[min(len(prompts) - 1, 1)]

    monkeypatch.setattr(st_mod, "llm_json", fake_llm)
    shop = FecShop()

    async def go():
        job = st_mod.start_strengthen(store, root, [cid], env_id=ctx["env_id"], actor="t", transport=shop.transport())
        await st_mod.wait_strengthen(job, timeout=60)
        return store.api_get_gen_job(job)

    p = _run(go())["stats"]["proposals"][0]
    assert p["status"] == "verified", p
    assert len(prompts) == 2 and "上一次输出无法使用" in prompts[1]
    # a recorded response of the read-only cart interface is offered as the field-path reference
    assert "字段路径以此为准" in prompts[0] and "SAMPLE_CART_42" in prompts[0]
    assert p["added"] == 3 and p["pending"] == 1 and p["after"]["level"] == "cross", p
    assert any("无法定位" in n for n in p["notes"]) and any("无效的新增步骤" in n and "unknown interface" in n for n in p["notes"])


def test_code_path_heuristic_is_top_level_only():
    from deeptutor.services.apiauto.envelope import is_code_path
    from deeptutor.services.apiauto.expectations import needs_basis

    assert is_code_path("$.code") and is_code_path("$.errcode")
    assert not is_code_path("$.data.currency.code") and not is_code_path("$.status")
    assert is_code_path("$.ret_code", {"$.ret_code"}) and not is_code_path("$.code", {"$.ret_code"})
    assert needs_basis({"jsonpath": "$.data.currency.code", "equals": "CNY"}, {"$.code"})
    assert not needs_basis({"jsonpath": "$.code", "equals": 200}, {"$.code"})


def test_prune_does_not_report_evaluation_errors_as_conflicts():
    from deeptutor.services.apiauto.strengthen import prune_failures

    a_expr = {"expr": "after == before + 1", "source": "requirement", "ref": "R1"}
    a_val = {"jsonpath": "$.n", "equals": 999, "source": "requirement", "ref": "R2"}
    a_tpl = {"jsonpath": "$.m", "equals": "{{before}}", "source": "requirement", "ref": "R1"}  # claim never verified
    case = {"setup": [{"name": "前"}], "steps": [{"name": "加购", "assert": [{"status": 200}, a_val, a_tpl]},
                                                {"name": "后", "assert": [a_expr]}]}
    info = {"new_asserts": {id(a_expr), id(a_val), id(a_tpl)}, "added_setup": ["前"], "added_steps": ["后"], "rejected": [],
            "verified_ids": {id(a_val)}}
    res = {"steps": [
        {"phase": "setup", "name": "前", "status": "failed", "error_kind": "case", "error": "extraction failed: before"},
        {"phase": "step", "name": "加购", "status": "failed", "error_kind": "assertion",
         "assertions": [{"passed": True}, {"passed": False, "message": "expected 999, got 3"},
                        {"passed": False, "message": "expected 47, got 48"}]},
        {"phase": "step", "name": "后", "status": "failed", "error_kind": "assertion",
         "assertions": [{"passed": False, "message": "assertion error: NameError: name 'before' is not defined"}]},
    ]}
    changed, conflicts, fatal = prune_failures(case, info, res)
    assert changed and not fatal
    assert [c["ref"] for c in conflicts] == ["R2"]  # the real contradiction only
    assert any("无法求值" in n for n in info["dropped"]) and any("前置步骤「前」" in n for n in info["dropped"])
    assert any("未能核实为缺陷" in n and "R1" in n for n in info["dropped"])
    assert case["setup"] == [] and [s["name"] for s in case["steps"]] == ["加购"]
