"""API automation core: importers, change diff, DSL, rule generation, engine
(chains, auth, masking, production gate, contract), clustering, JUnit,
generation classification / sanitising / iron rule."""

from __future__ import annotations

import asyncio
import json

import pytest

from deeptutor.services.apiauto import engine as engine_mod
from deeptutor.services.apiauto import rules
from deeptutor.services.apiauto.assets import apply_import, bind_case_defs
from deeptutor.services.apiauto.dsl import DslError, business_expectations, dump_case, parse_case
from deeptutor.services.apiauto.engine import CaseRunner, load_environment
from deeptutor.services.apiauto.importers import import_document, parse_curl
from deeptutor.services.webauto.store import WebAutoStore
from tests.services.apiauto_mock import API_KEY, CHAIN_CASE, LOGIN_CASE, PASSWORD, TOKEN, PetShop, openapi_text, setup_env


@pytest.fixture()
def ws(tmp_path):
    store = WebAutoStore(tmp_path / "webauto" / "webauto.db")
    yield store, tmp_path / "webauto"
    store._conn.close()


def _run(coro):
    return asyncio.run(coro)


async def _exec(store, root, env_id, content, shop, **kw):
    env = load_environment(store, root, env_id)
    async with CaseRunner(store, root, env, run_id="t1", transport=shop.transport(), **kw) as runner:
        return await runner.run_case({"content": content, "kind": "dsl"})


# ---------------------------------------------------------------------------
# import + diff
# ---------------------------------------------------------------------------


def test_openapi_import_resolves_refs_and_recursion(ws):
    store, _root = ws
    result = import_document(openapi_text())
    assert result.kind == "openapi3" and result.base_path == "/api" and result.suggested_url == "http://shop.test/api"
    keys = {(d["method"], d["path"]) for d in result.defs}
    assert ("POST", "/pets") in keys and ("GET", "/pets/{petId}") in keys and len(keys) == 6
    create = next(d for d in result.defs if d["method"] == "POST" and d["path"] == "/pets")
    assert create["body"]["schema"]["required"] == ["name"]
    assert create["security"]
    # Recursive schema: depth limit must only cut $ref expansion, never replace a properties mapping.
    pet = next(d for d in result.defs if d["method"] == "GET" and d["path"] == "/pets/{petId}")["responses"]["200"]["schema"]

    def walk(s, depth=0):
        assert not isinstance(s.get("type"), dict), s
        for p in (s.get("properties") or {}).values():
            walk(p, depth + 1)
        if isinstance(s.get("items"), dict):
            walk(s["items"], depth + 1)

    walk(pet)


def test_reimport_detects_breaking_changes_and_affected_cases(ws):
    store, root = ws
    ctx = setup_env(store, root, profiles=False)
    assert ctx["import"]["stats"]["added"] == 6
    case_id = store.api_create_case({"title": "c", "content": CHAIN_CASE, "app_id": ctx["app_id"],
                                     "api_def_ids": bind_case_defs(store, parse_case(CHAIN_CASE), app_id=ctx["app_id"])})
    assert len(store.api_get_case(case_id)["api_def_ids"]) == 3

    def mutate(doc):
        doc["components"]["schemas"]["NewPet"]["required"] = ["name", "status"]  # new required field → breaking
        del doc["paths"]["/pets/{petId}"]["delete"]  # removed → breaking
        doc["paths"]["/pets"]["get"]["summary"] = "List all pets"  # descriptive only

    out = apply_import(store, import_document(openapi_text(mutate)), app_id=ctx["app_id"], created_by="alice")
    assert out["stats"]["removed"] == 1 and out["changes"]["breaking"] >= 2
    changed = {c["path"] + c["method"]: c for c in out["changes"]["changed"]}
    assert changed["/petsPOST"]["level"] == "breaking"
    assert [c["id"] for c in out["changes"]["affected_cases"]] == [case_id]
    # descriptive change is not reported as a contract change
    assert "/petsGET" not in changed or changed["/petsGET"]["level"] != "breaking"
    # unchanged re-import → nothing new
    again = apply_import(store, import_document(openapi_text(mutate)), app_id=ctx["app_id"])
    assert again["stats"]["changed"] == 0 and again["stats"]["added"] == 0


def test_postman_and_curl_import(ws):
    postman = {
        "info": {"name": "pm", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
        "item": [{"name": "get pet", "request": {"method": "GET", "url": {"raw": "{{base}}/pets/7", "host": ["{{base}}"], "path": ["pets", "7"]}},
                  "event": [{"listen": "test", "script": {"exec": ["pm.response.to.have.status(200);"]}}]}],
    }
    res = import_document(json.dumps(postman))
    assert res.kind == "postman" and res.defs[0]["method"] == "GET"
    assert res.cases and res.cases[0]["steps"][0]["assert"][0] == {"status": 200}
    curl = parse_curl("curl -X POST 'https://x.test/api/pets?a=1' -H 'Content-Type: application/json' -d '{\"name\":\"a\"}'")
    assert curl["method"] == "POST" and curl["url"].startswith("https://x.test/api/pets")


# ---------------------------------------------------------------------------
# DSL
# ---------------------------------------------------------------------------


def test_dsl_validation_and_expectations():
    with pytest.raises(DslError) as err:
        parse_case("name: x\nsteps:\n  - request: {json: {a: 1}, form: {b: 2}}\n    assert: [{bogus: 1}]\n")
    assert len(err.value.issues) >= 2
    case = parse_case(CHAIN_CASE)
    assert case["steps"][0]["request"]["method"] == "POST" and case["steps"][0]["request"]["url"] == "/pets"
    assert parse_case(dump_case(case)) == case
    exp = business_expectations(case)
    assert "0:status:2xx" in exp and any("Rex" in e for e in exp)


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------


def test_chain_case_passes_and_masks_secrets(ws):
    store, root = ws
    ctx = setup_env(store, root)
    shop = PetShop()
    res = _run(_exec(store, root, ctx["env_id"], CHAIN_CASE, shop))
    assert res["status"] == "passed", res["error"]
    assert [s["phase"] for s in res["steps"]] == ["step", "step", "teardown"]
    assert res["steps"][1]["url"].endswith("/api/pets/100") and res["steps"][0]["api_def_id"]
    assert shop.calls[0][2]["x-api-key"] == API_KEY  # injected
    blob = json.dumps(res, ensure_ascii=False)
    assert API_KEY not in blob  # masked in evidence + curl
    assert "curl" in res["steps"][0]["curl"]
    assert 100 not in shop.pets  # teardown ran


def test_login_profile_flow_and_masking(ws):
    store, root = ws
    ctx = setup_env(store, root)
    shop = PetShop()
    res = _run(_exec(store, root, ctx["env_id"], LOGIN_CASE, shop))
    assert res["status"] == "passed", res["error"]
    blob = json.dumps(res)
    assert TOKEN not in blob and PASSWORD not in blob


def test_wrong_password_is_auth_error(ws):
    store, root = ws
    ctx = setup_env(store, root)
    prof = next(p for p in store.api_list_auth_profiles(ctx["env_id"]) if p["name"] == "user")
    from deeptutor.services.webauto import vault

    store.api_update_auth_profile(prof["id"], {"secret_enc": vault.encrypt(root, json.dumps({"password": "nope"}))})
    engine_mod.clear_token_cache()
    res = _run(_exec(store, root, ctx["env_id"], LOGIN_CASE, PetShop()))
    assert res["status"] == "error" and res["error_kind"] == "auth"


def test_production_blocks_writes_without_approval(ws):
    store, root = ws
    ctx = setup_env(store, root)
    store.api_put_env_config(ctx["env_id"], {"protection": "production"})
    shop = PetShop()
    res = _run(_exec(store, root, ctx["env_id"], CHAIN_CASE, shop))
    assert res["status"] == "error" and res["steps"][0]["error_kind"] == "blocked"
    assert not [c for c in shop.calls if c[0] == "POST"]
    store.api_create_approval(env_id=ctx["env_id"], requester="bob", scope={"all": True}, reason="hotfix", hours=1)
    pending = store.api_list_approvals(ctx["env_id"])[0]
    store.api_decide_approval(pending["id"], approver="alice", approve=True)
    assert _run(_exec(store, root, ctx["env_id"], CHAIN_CASE, shop))["status"] == "passed"


def test_egress_outside_service_map_is_blocked(ws):
    store, root = ws
    ctx = setup_env(store, root)
    content = "name: x\nsteps:\n  - request: {url: 'http://evil.test/steal'}\n    assert: [{status: 200}]\n"
    res = _run(_exec(store, root, ctx["env_id"], content, PetShop()))
    assert res["steps"][0]["error_kind"] == "blocked"


def test_empty_path_param_is_case_error(ws):
    store, root = ws
    ctx = setup_env(store, root)
    shop = PetShop()
    content = "name: x\nservice: petshop\nvariables: {pid: null}\nsteps:\n  - api: GET /pets/{petId}\n    request: {path_params: {petId: '{{pid}}'}}\n    assert: [{status: 200}]\n"
    res = _run(_exec(store, root, ctx["env_id"], content, shop))
    assert res["status"] == "error" and res["error_kind"] == "case" and not shop.calls
    missing = "name: y\nservice: petshop\nsteps:\n  - api: GET /pets/{petId}\n    assert: [{status: 200}]\n"
    res = _run(_exec(store, root, ctx["env_id"], missing, shop))
    assert res["error_kind"] == "case" and "petId" in res["error"]


def test_contract_violation_reported(ws):
    store, root = ws
    ctx = setup_env(store, root)
    shop = PetShop()
    shop.pets[5] = {"id": "five"}  # violates Pet schema (id integer, name required)
    content = "name: c\nservice: petshop\nsteps:\n  - api: GET /pets/{petId}\n    request: {path_params: {petId: 5}}\n    assert: [{status: 200}, {contract: true}]\n"
    res = _run(_exec(store, root, ctx["env_id"], content, shop))
    assert res["status"] == "failed"
    failed = [a for a in res["steps"][0]["assertions"] if not a["passed"]]
    assert failed and failed[0]["type"] in ("contract", "schema")


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------


def test_rule_cases_have_meta_and_mostly_pass(ws):
    store, root = ws
    ctx = setup_env(store, root)
    defs = store.api_list_defs(app_id=ctx["app_id"])
    names = {s["id"]: s["name"] for s in store.api_list_services()}
    cases = rules.generate_rule_cases(defs, per_api=8, service_names=names, all_defs=defs)
    cases += rules.crud_chains(defs, service_names=names, all_defs=defs)
    assert cases and all({"design_method", "polarity", "expect_basis", "confidence"} <= set(c["_meta"]) for c in cases)
    methods = {c["_meta"]["design_method"] for c in cases}
    assert {"positive", "required", "boundary", "enum", "auth"} <= methods, methods
    assert any(c["_meta"]["design_method"] == "crud_chain" for c in cases)

    async def run_all():
        env = load_environment(store, root, ctx["env_id"])
        shop = PetShop()
        out = []
        async with CaseRunner(store, root, env, run_id="r", transport=shop.transport()) as runner:
            for c in cases:
                body = {k: v for k, v in c.items() if not k.startswith("_")}
                out.append((c, await runner.run_case({"content": dump_case(body), "kind": "dsl"})))
        return out

    results = _run(run_all())
    bad = [(c["name"], r["error"]) for c, r in results if r["status"] != "passed"]
    assert len(bad) <= len(results) // 5, bad
    graph = rules.dependency_graph(defs)
    assert any(e["param"] == "petId" for e in graph["edges"])


# ---------------------------------------------------------------------------
# generation helpers
# ---------------------------------------------------------------------------


def test_classify_result_categories():
    from deeptutor.services.apiauto.generate import classify_result

    def res(code, failed_types=("status",), phase="step", kind="assertion"):
        return {"status": "failed", "error_kind": kind, "steps": [{
            "phase": phase, "status": "failed", "error_kind": kind, "method": "POST", "url": "u",
            "response": {"status": code}, "assertions": [{"type": t, "passed": False, "expected": 400, "message": "m"} for t in failed_types]}]}

    assert classify_result({"status": "passed"}, {}) == ("passed", "")
    assert classify_result(res(500), {})[0] == "defect"
    assert classify_result(res(503), {})[0] == "env"
    assert classify_result(res(500, phase="setup"), {})[0] == "blocked"
    assert classify_result(res(404), {"polarity": "positive"})[0] == "case_issue"
    assert classify_result(res(200), {"polarity": "negative", "design_method": "auth"})[0] == "defect"
    assert classify_result(res(200), {"polarity": "negative", "expect_basis": "documented", "confidence": 0.9})[0] == "defect"
    assert classify_result(res(200), {"polarity": "negative", "expect_basis": "convention", "confidence": 0.6})[0] == "uncertain"
    assert classify_result(res(200, ("schema",)), {})[0] == "defect"
    assert classify_result(res(401), {"polarity": "positive"})[0] == "env"


def test_sanitize_drops_unknown_apis_and_auth_headers():
    from deeptutor.services.apiauto.generate import sanitize_ai_case

    defs = {("POST", "/pets"): {"id": 1, "method": "POST", "path": "/pets",
                                "body": {"schema": {"type": "object", "properties": {"name": {"type": "string"}}}}}}
    raw = {"name": "x", "steps": [{"api": "POST /pets", "request": {"headers": {"Authorization": "Bearer leaked"},
                                                                    "json": {"name": "a", "hacker": 1}},
                                   "assert": [{"status": 201}]}]}
    case, warns = sanitize_ai_case(raw, defs, service="petshop")
    assert case is not None and case["service"] == "petshop" and "ai" in case["tags"]
    req = case["steps"][0]["request"]
    assert "Authorization" not in (req.get("headers") or {})
    assert "hacker" not in req["json"]
    bad, warns = sanitize_ai_case({"name": "y", "steps": [{"api": "GET /nope", "assert": [{"status": 200}]}]}, defs, service="")
    assert bad is None and warns


def test_repair_iron_rule(monkeypatch):
    from deeptutor.services.apiauto import generate
    from deeptutor.services.apiauto.ai import TokenMeter

    defs = {("POST", "/pets"): {"id": 1, "method": "POST", "path": "/pets", "body": {}}}
    case = {"name": "x", "service": "petshop", "steps": [{"api": "POST /pets", "request": {"json": {"nm": "a"}},
                                                          "assert": [{"status": 201}]}]}
    replies = [
        {"case": {"name": "x", "steps": [{"api": "POST /pets", "request": {"json": {"name": "a"}}, "assert": [{"status": 400}]}]}},
        {"case": {"name": "x", "steps": [{"api": "POST /pets", "request": {"json": {"name": "a"}}, "assert": [{"status": 201}]}]},
         "note": "fixed field"},
    ]

    async def fake_llm(prompt, **kw):
        return replies.pop(0)

    monkeypatch.setattr(generate, "llm_json", fake_llm)
    meter = TokenMeter(None, 10_000, 100_000)
    fixed, note = _run(generate.repair_case(case, {"steps": []}, "400", "", meter=meter, secrets=[], defs_by_key=defs, service="petshop"))
    assert fixed is None and "iron rule" in note
    fixed, note = _run(generate.repair_case(case, {"steps": []}, "400", "", meter=meter, secrets=[], defs_by_key=defs, service="petshop"))
    assert fixed is not None and fixed["steps"][0]["request"]["json"] == {"name": "a"}


def test_mask_for_llm():
    from deeptutor.services.apiauto.ai import mask_for_llm

    out = mask_for_llm({"password": "abc", "headers": {"Authorization": "Bearer xyz123456"}, "note": "token tok-abcdef1234567",
                        "phone": "13812345678", "list": list(range(100))}, ["tok-abcdef1234567"])
    blob = json.dumps(out)
    assert "abc\"" not in blob and "xyz123456" not in blob and "tok-abcdef1234567" not in blob and "13812345678" not in blob


def test_ai_case_body_follows_asset_media_type():
    from deeptutor.services.apiauto.generate import sanitize_ai_case

    d = {"id": 1, "method": "POST", "path": "/cart/add", "params": [], "responses": {},
         "body": {"content_type": "application/x-www-form-urlencoded",
                  "schema": {"type": "object", "properties": {"product_id": {"type": "string"}, "qty": {"type": "string"}}}}}
    raw = {"name": "add", "steps": [{"api": "POST /cart/add", "request": {"json": {"product_id": "3", "qty": 1, "bogus": 1}},
                                     "assert": [{"status": 200}]}]}
    case, warnings = sanitize_ai_case(raw, {("POST", "/cart/add"): d}, service="shop")
    req = case["steps"][0]["request"]
    assert "json" not in req and req["form"] == {"product_id": "3", "qty": 1}
    assert any("form" in w for w in warnings)
    from deeptutor.services.apiauto.rules import summarize_defs

    assert "body(form)" in summarize_defs([d])


def test_wildcard_contains_checks_every_match():
    from deeptutor.services.apiauto.assertions import AssertionContext, evaluate

    body = {"data": {"products": [{"id": "1"}, {"id": "3"}]}}
    ctx = AssertionContext(status=200, headers={}, body=body, text="", latency_ms=1, variables={})
    ok = _run(evaluate({"jsonpath": "$.data.products[*].id", "contains": "3"}, ctx))
    assert ok["passed"], ok
    no = _run(evaluate({"jsonpath": "$.data.products[*].id", "not_contains": "3"}, ctx))
    assert not no["passed"]
    first = _run(evaluate({"jsonpath": "$.data.products[0].id", "contains": "3"}, ctx))
    assert not first["passed"]  # single-match path keeps scalar semantics


def test_envless_run_uses_app_default_environment(ws):
    store, root = ws
    ctx = setup_env(store, root)
    env = load_environment(store, root, None, app_id=ctx["app_id"])
    assert env.env_id == ctx["env_id"] and "user" in env.profiles
    from deeptutor.services.apiauto.runexec import ApiRunContext

    rc = ApiRunContext(env=load_environment(store, root, None))
    assert rc.env_for(store, root, {"app_id": ctx["app_id"]}).env_id == ctx["env_id"]
    assert rc.env_for(store, root, {"app_id": None}) is rc.env
    # mixed suite: run environment of another application → the case app's default
    other_app = store.create_app(name="web")
    other_env = store.create_env(app_id=other_app, name="w", base_url="http://web.test")
    rc2 = ApiRunContext(env=load_environment(store, root, other_env), env_id=other_env)
    assert rc2.env_for(store, root, {"app_id": ctx["app_id"]}).env_id == ctx["env_id"]
    assert rc2.env_for(store, root, {"app_id": other_app}) is rc2.env
