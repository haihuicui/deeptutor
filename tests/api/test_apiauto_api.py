"""Contract tests for ``/api/apiauto`` (+ CI): import → cases → debug → runs
(shared execution engine, clusters, JUnit) → AI generation (fake LLM, repair,
classification) → governance; mixed web+API suites; OpenAPI CI diff."""

from __future__ import annotations

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import apiauto as apiauto_router
from deeptutor.api.routers import webauto_ops
from deeptutor.services.apiauto import engine as engine_mod
from deeptutor.services.webauto.store import WebAutoStore
from tests.services.apiauto_mock import API_KEY, CHAIN_CASE, PetShop, openapi_text


class _Paths:
    def __init__(self, root):
        self.root = root

    def get_user_root(self):
        return self.root


class _User:
    def __init__(self, name="alice", admin=True):
        self.id = name
        self.username = name
        self.is_admin = admin


@pytest.fixture()
def env(tmp_path, monkeypatch):
    root = tmp_path / "alice"
    store = WebAutoStore(root / "webauto" / "webauto.db")
    shop = PetShop()
    current = {"admin": True}
    monkeypatch.setattr(webauto_ops, "get_webauto_store", lambda: store)
    monkeypatch.setattr(webauto_ops, "get_path_service", lambda: _Paths(root))
    monkeypatch.setattr(webauto_ops, "_user", lambda: _User("alice", current["admin"]))
    monkeypatch.setattr(webauto_ops, "_tokens_file", lambda: tmp_path / "tokens.json")
    monkeypatch.setattr(apiauto_router, "get_webauto_store", lambda: store)
    monkeypatch.setattr(apiauto_router, "_user", lambda: _User("alice", current["admin"]))
    monkeypatch.setattr(engine_mod, "DEFAULT_TRANSPORT", shop.transport())
    from deeptutor.services.webauto import executor as ex
    from deeptutor.services.webauto import store as store_mod

    monkeypatch.setattr(store_mod, "get_store_for_path", lambda p: store)

    async def _attempt(self, *args, **kwargs):
        return {"status": "passed", "log_tail": "ok", "report": {"tests": [{"title": "t", "status": "passed"}]}, "artifacts": []}

    monkeypatch.setattr(ex.ExecutionEngine, "_attempt", _attempt)
    monkeypatch.setattr(ex.Sandbox, "status", lambda self: {"typescript_ready": True, "python_ready": True})
    engine_mod.clear_token_cache()

    app = FastAPI()
    app.include_router(webauto_ops.router, prefix="/api/webauto")
    app.include_router(webauto_ops.ci_router, prefix="/api/webauto-ci")
    app.include_router(apiauto_router.router, prefix="/api/apiauto")
    app.include_router(apiauto_router.ci_router, prefix="/api/apiauto-ci")

    class Env:
        pass

    e = Env()
    e.store, e.root, e.shop, e.current = store, root, shop, current
    with TestClient(app) as client:
        e.client = client
        yield e
    store._conn.close()


def _bootstrap(e):
    c = e.client
    app = c.post("/api/webauto/apps", json={"name": "petshop"}).json()
    wenv = c.post(f"/api/webauto/apps/{app['id']}/envs", json={"name": "test", "base_url": "http://shop.test"}).json()
    imp = c.post("/api/apiauto/import", json={"text": openapi_text(), "app_id": app["id"]})
    assert imp.status_code == 200, imp.text
    prof = c.post(f"/api/apiauto/envs/{wenv['id']}/auth-profiles",
                  json={"name": "key", "kind": "apikey", "config": {"name": "X-API-Key", "in": "header"},
                        "secrets": {"key": API_KEY}, "is_default": True})
    assert prof.status_code == 201, prof.text
    return app, wenv, imp.json()


def _wait_run(c, run_id):
    for _ in range(300):
        run = c.get(f"/api/apiauto/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.03)
    raise AssertionError("run not finished")


def test_import_assets_and_env_config(env):
    c = env.client
    app, wenv, imp = _bootstrap(env)
    assert imp["stats"]["added"] == 6 and imp["service"]["name"] == "petshop"
    defs = c.get("/api/apiauto/defs", params={"app_id": app["id"]}).json()["defs"]
    assert len(defs) == 6 and all("case_count" in d for d in defs)
    one = c.get(f"/api/apiauto/defs/{defs[0]['id']}").json()
    assert one["service"]["name"] == "petshop"
    assert c.post("/api/apiauto/import", json={"text": "{}"}).status_code == 422
    assert c.post("/api/apiauto/import", json={"url": "http://127.0.0.1:8001/openapi.json"}).status_code == 422  # SSRF guard
    graph = c.get("/api/apiauto/graph", params={"app_id": app["id"]}).json()
    assert graph["edges"]

    profiles = c.get(f"/api/apiauto/envs/{wenv['id']}/auth-profiles").json()["profiles"]
    assert profiles[0]["secret_keys"] == ["key"] and API_KEY not in str(profiles)
    test = c.post(f"/api/apiauto/auth-profiles/{profiles[0]['id']}/test").json()
    assert test["ok"] and API_KEY not in str(test)
    cfg = c.put(f"/api/apiauto/envs/{wenv['id']}/config", json={"protection": "production", "qps_limit": 20}).json()
    assert cfg["protection"] == "production"
    env.current["admin"] = False
    assert c.put(f"/api/apiauto/envs/{wenv['id']}/config", json={"protection": "normal"}).status_code == 403
    assert c.put(f"/api/apiauto/envs/{wenv['id']}/config", json={"allow_private": True}).status_code == 403
    env.current["admin"] = True
    assert c.put(f"/api/apiauto/envs/{wenv['id']}/config", json={"protection": "bogus"}).status_code == 422
    audit = c.get("/api/apiauto/audit").json()["entries"]
    assert any(a["action"] == "env.config" for a in audit)


def test_case_crud_debug_run_junit(env):
    c = env.client
    app, wenv, _ = _bootstrap(env)
    created = c.post("/api/apiauto/cases", json={"content": CHAIN_CASE, "app_id": app["id"]})
    assert created.status_code == 201, created.text
    case = created.json()
    assert case["title"] == "创建后可查询并删除" and len(case["api_def_ids"]) == 3 and case["version"] == 1
    assert c.post("/api/apiauto/cases", json={"content": "name: x\nsteps: 3"}).status_code == 422
    assert c.post("/api/apiauto/validate-dsl", json={"content": "steps: []"}).json()["ok"] is False

    dbg = c.post(f"/api/apiauto/cases/{case['id']}/debug", json={"env_id": wenv["id"]}).json()
    assert dbg["status"] == "passed", dbg.get("error")
    assert API_KEY not in str(dbg)

    # edit (manual case → no confirmation needed) creates v2; rollback → v3
    edited = c.patch(f"/api/apiauto/cases/{case['id']}", json={"content": CHAIN_CASE.replace("P0", "P1"), "change_note": "prio"}).json()
    assert edited["version"] == 2
    assert c.post(f"/api/apiauto/cases/{case['id']}/rollback", json={"version": 1}).json()["version"] == 3
    assert [v["version"] for v in c.get(f"/api/apiauto/cases/{case['id']}/versions").json()["versions"]][:1] == [3]

    ds = c.post(f"/api/apiauto/cases/{case['id']}/datasets", json={"name": "d", "rows": [{"x": 1}, {"x": 2}]}).json()
    assert ds["rows"] == [{"x": 1}, {"x": 2}]

    run_id = c.post("/api/apiauto/runs", json={"case_ids": [case["id"]], "env_id": wenv["id"]}).json()["run_id"]
    run = _wait_run(c, run_id)
    assert run["status"] == "passed", run
    item = run["items"][0]
    assert item["case_type"] == "api_case"
    steps = c.get(f"/api/apiauto/items/{item['id']}/steps").json()["steps"]
    assert len(steps) >= 3 and steps[0]["curl"]
    junit = c.get(f"/api/apiauto/runs/{run_id}/junit")
    assert junit.status_code == 200 and b"<testsuite" in junit.content
    assert c.get(f"/api/apiauto/cases/{case['id']}").json()["last_status"] == "passed"
    assert c.get("/api/apiauto/coverage", params={"app_id": app["id"]}).json()["defs"]
    assert c.get("/api/apiauto/overview").status_code == 200


def test_failed_run_clusters_and_defect_draft(env):
    c = env.client
    app, wenv, _ = _bootstrap(env)
    env.shop.broken_get = True
    case = c.post("/api/apiauto/cases", json={"content": CHAIN_CASE, "app_id": app["id"]}).json()
    case2 = c.post("/api/apiauto/cases", json={"content": CHAIN_CASE.replace("创建后可查询并删除", "第二条"), "app_id": app["id"]}).json()
    run_id = c.post("/api/apiauto/runs", json={"case_ids": [case["id"], case2["id"]], "env_id": wenv["id"]}).json()["run_id"]
    run = _wait_run(c, run_id)
    assert run["status"] == "failed"
    assert run["clusters"] and len(run["clusters"][0]["item_ids"]) == 2  # same root cause → one group
    defect = c.post("/api/apiauto/defects/from-item", json={"run_id": run_id, "item_id": run["items"][0]["id"]})
    assert defect.status_code == 201 and "curl" in defect.json()["body_md"]
    pushed = c.post(f"/api/apiauto/defects/{defect.json()['id']}/push", json={"target": "jira"}).json()
    assert pushed["ok"] is False and "phase 3" in pushed["reason"]
    # rerun failed only through the shared webauto endpoint keeps the API case type
    env.shop.broken_get = False
    rerun = c.post(f"/api/webauto/exec/runs/{run_id}/rerun", json={"failed_only": True}).json()["run_id"]
    rr = _wait_run(c, rerun)
    assert rr["status"] == "passed" and {i["case_type"] for i in rr["items"]} == {"api_case"}


def test_mixed_suite_and_ci(env):
    c = env.client
    app, wenv, _ = _bootstrap(env)
    case = c.post("/api/apiauto/cases", json={"content": CHAIN_CASE, "app_id": app["id"], "status": "published"}).json()
    sid = env.store.insert_script({"title": "web", "target_url": "https://a", "content": "x"})
    suite = c.post("/api/webauto/suites", json={"name": "混合", "script_ids": [sid], "api_case_ids": [case["id"]],
                                                "env_id": wenv["id"]})
    assert suite.status_code in (200, 201), suite.text
    suite = suite.json()
    assert suite["api_case_ids"] == [case["id"]] and suite["resolved_count"] == 2
    token = c.post("/api/webauto/ci/tokens", json={"name": "ci"}).json()["token"]
    hdr = {"Authorization": f"Bearer {token}"}
    run_id = c.post(f"/api/webauto-ci/suites/{suite['id']}/run", headers=hdr).json()["run_id"]
    for _ in range(300):
        st = c.get(f"/api/webauto-ci/runs/{run_id}", headers=hdr).json()
        if st["finished"]:
            break
        time.sleep(0.03)
    assert st["finished"] and {i.get("case_type") for i in st["items"]} >= {"api_case"}
    xml = c.get(f"/api/webauto-ci/runs/{run_id}", params={"format": "junit"}, headers=hdr)
    assert xml.status_code == 200 and xml.content.count(b"<testcase") == 2

    def mutate(doc):
        doc["components"]["schemas"]["NewPet"]["required"] = ["name", "status"]

    assert c.post("/api/apiauto-ci/openapi-diff", json={"text": openapi_text(mutate), "service_name": "petshop"}).status_code == 401
    diff = c.post("/api/apiauto-ci/openapi-diff", json={"text": openapi_text(mutate), "service_name": "petshop"}, headers=hdr).json()
    assert "ok" in diff, diff
    assert diff["ok"] is False and diff["breaking"] == 1 and diff["affected_cases"][0]["id"] == case["id"]
    same = c.post("/api/apiauto-ci/openapi-diff", json={"text": openapi_text(), "service_name": "petshop"}, headers=hdr).json()
    assert same["ok"] is True and same["breaking"] == 0


def test_generation_job_with_fake_llm(env, monkeypatch):
    from deeptutor.services.apiauto import ai, generate

    c = env.client
    app, wenv, _ = _bootstrap(env)
    env.shop.lax = True  # lax server: accepts missing fields / no key → defect findings
    calls = {"gen": 0, "repair": 0}

    async def fake_llm(prompt, *, system, meter=None, kind="", **kw):
        if meter is not None:
            meter.used += 500
            meter.calls += 1
        if "初步判断是" in prompt:
            calls["repair"] += 1
            return {"case": {"name": "查询种子宠物", "steps": [{"api": "GET /pets/{petId}", "request": {"path_params": {"petId": 1}},
                                                         "assert": [{"status": 200}, {"jsonpath": "$.name", "equals": "Seed"}]}]},
                    "note": "use existing id"}
        if "业务语义类" in prompt:
            calls["gen"] += 1
            return {"cases": [
                {"name": "查询种子宠物", "confidence": 0.9,
                 "steps": [{"api": "GET /pets/{petId}", "request": {"path_params": {"petId": 999}},
                            "assert": [{"status": 200}, {"jsonpath": "$.name", "equals": "Seed"}]}]},
                {"name": "种子宠物已售出", "confidence": 0.9,
                 "steps": [{"api": "GET /pets/{petId}", "request": {"path_params": {"petId": 1}},
                            "assert": [{"status": 200}, {"jsonpath": "$.status", "equals": "sold"}]}]},
                {"name": "幻觉接口", "steps": [{"api": "GET /admin/secret", "assert": [{"status": 200}]}]},
            ]}
        return {"cases": []}

    monkeypatch.setattr(generate, "llm_json", fake_llm)
    monkeypatch.setattr(ai, "ai_available", lambda: True)

    preview = c.post("/api/apiauto/generate/preview", json={"app_id": app["id"]}).json()
    assert preview["rule_cases"] > 5 and preview["defs"] == 6
    job_id = c.post("/api/apiauto/generate", json={"app_id": app["id"], "env_id": wenv["id"], "per_api": 6}).json()["job_id"]
    for _ in range(600):
        job = c.get(f"/api/apiauto/generate/jobs/{job_id}").json()
        if job["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.05)
    assert job["status"] == "done", job.get("error") or job["log"][-5:]
    stats = job["stats"]
    assert calls["gen"] >= 1 and calls["repair"] == 1
    assert stats["repaired"] == 1 and stats["dropped"] == 1
    assert stats["defect"] >= 1  # lax auth / required cases
    assert stats["passed"] > 0
    by_name = {x["title"]: x for x in job["cases"]}
    assert by_name["查询种子宠物"]["status"] == "validated" and by_name["查询种子宠物"]["meta"]["gen"]["category"] == "repaired"
    # an AI-invented business value ("pet 1 is sold") has no basis → 待确认, never a defect verdict (P2-C)
    sold = by_name["种子宠物已售出"]
    assert sold["status"] == "draft" and sold["meta"]["gen"]["category"] == "uncertain", sold["meta"]
    assert "未确认" in sold["meta"]["gen"]["reason"] 
    assert c.get(f"/api/apiauto/cases/{sold['id']}").json()["strength"]["pending"] == 1
    assert c.get("/api/apiauto/defects").json()["defects"]
    assert all(x["source"] in ("rule", "ai") for x in job["cases"])
    # rerun hits the generation cache → no extra LLM generation calls
    before = calls["gen"]
    job2 = c.post("/api/apiauto/generate", json={"app_id": app["id"], "use_rules": False, "validate": False}).json()["job_id"]
    for _ in range(300):
        j2 = c.get(f"/api/apiauto/generate/jobs/{job2}").json()
        if j2["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.05)
    assert j2["status"] == "done" and calls["gen"] == before and j2["stats"]["cache_hits"] >= 1
    # rules-only rerun: everything already exists in the library → nothing duplicated
    job3 = c.post("/api/apiauto/generate", json={"app_id": app["id"], "use_ai": False, "validate": False}).json()["job_id"]
    for _ in range(300):
        j3 = c.get(f"/api/apiauto/generate/jobs/{job3}").json()
        if j3["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.05)
    assert j3["status"] == "done" and j3["stats"]["skipped_existing"] >= 1
    titles = [x["title"] for x in c.get("/api/apiauto/cases?limit=2000").json()["cases"]]
    assert len(titles) == len(set(titles))


def test_dsl_header_priority_applies_on_create(env):
    c = env.client
    app, _, _ = _bootstrap(env)
    content = "name: p0 case\npriority: P0\nrequirement_ref: REQ-9\nsteps:\n  - request: {url: /pets}\n    assert: [{status: 200}]\n"
    made = c.post("/api/apiauto/cases", json={"content": content, "app_id": app["id"]}).json()
    assert made["priority"] == "P0" and made["requirement_ref"] == "REQ-9"
    explicit = c.post("/api/apiauto/cases", json={"content": content, "app_id": app["id"], "priority": "P3"}).json()
    assert explicit["priority"] == "P3"


def test_expectation_change_needs_confirmation(env):
    c = env.client
    app, _, _ = _bootstrap(env)
    store = env.store
    cid = store.api_create_case({"title": "g", "content": CHAIN_CASE, "app_id": app["id"], "source": "ai", "status": "validated"})
    changed = CHAIN_CASE.replace("status: 201", "status: 400")
    r = c.patch(f"/api/apiauto/cases/{cid}", json={"content": changed})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "expectation_change"
    ok = c.patch(f"/api/apiauto/cases/{cid}", json={"content": changed, "confirm_expectation_change": True})
    assert ok.status_code == 200
    assert any(a["action"] == "case.expectation_change" for a in c.get("/api/apiauto/audit").json()["entries"])


def test_service_envelope_config_and_detect(env):
    c = env.client
    _app, wenv, imp = _bootstrap(env)
    sid = imp["service"]["id"]
    bad = c.patch(f"/api/apiauto/services/{sid}", json={"envelope": {"code_path": "code"}})
    assert bad.status_code == 422
    ok = c.patch(f"/api/apiauto/services/{sid}", json={"envelope": {"code_path": "$.code", "success": ["0", 200], "errors_http_200": True}})
    assert ok.status_code == 200, ok.text
    saved = ok.json()["meta"]["envelope"]
    assert saved["source"] == "manual" and saved["success"] == [0, 200] and saved["enabled"]
    off = c.patch(f"/api/apiauto/services/{sid}", json={"envelope": None}).json()
    assert off["meta"]["envelope"] == {"enabled": False}
    # Petstore-like resource API: probing finds no envelope (status is a domain field)
    det = c.post(f"/api/apiauto/services/{sid}/envelope/detect", json={"env_id": wenv["id"], "save": True})
    assert det.status_code == 200, det.text
    assert det.json()["envelope"] is None and det.json()["probed"] >= 1
    assert c.get("/api/apiauto/audit").status_code == 200


def test_ai_repair_of_run_failure(env, monkeypatch):
    from deeptutor.services.apiauto import repair as repair_mod
    from deeptutor.services.apiauto.dsl import parse_case

    c = env.client
    app, wenv, _ = _bootstrap(env)
    broken = CHAIN_CASE.replace('json: {name: "Rex-{{run.prefix}}"}', 'json: {nickname: "Rex-{{run.prefix}}"}')
    case = c.post("/api/apiauto/cases", json={"content": broken, "app_id": app["id"]}).json()
    run_id = c.post("/api/apiauto/runs", json={"case_ids": [case["id"]], "env_id": wenv["id"]}).json()["run_id"]
    run = _wait_run(c, run_id)
    assert run["status"] == "failed"
    item_id = run["items"][0]["id"]
    gates = c.get(f"/api/apiauto/runs/{run_id}/repair/gates").json()["items"]
    assert gates[str(item_id)]["repairable"] and gates[str(item_id)]["kind"] == "request"

    good = parse_case(CHAIN_CASE)
    cheat = parse_case(CHAIN_CASE)
    cheat["steps"][0]["assert"][0] = {"status": 400}  # "fix" by accepting the failure → iron rule
    replies = [{"case": cheat, "note": "cheat"}, {"case": good, "note": "字段名应为 name"}]
    prompts = []

    async def fake_llm(prompt, **kw):
        prompts.append(prompt)
        return replies.pop(0)

    monkeypatch.setattr(repair_mod, "llm_json", fake_llm)
    job_id = c.post(f"/api/apiauto/runs/{run_id}/repair", json={}).json()["job_id"]
    for _ in range(300):
        job = c.get(f"/api/apiauto/repair/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.03)
    assert job["status"] == "done", job
    p = job["stats"]["proposals"][0]
    assert p["status"] == "verified" and p["verification"]["status"] == "passed", p
    assert "铁律" in p["note"] and "name" in p["content"] and "nickname" not in p["content"]
    assert "-  " in p["diff"] or "-      json" in p["diff"]
    assert "nickname" in prompts[0] and "name invalid" in prompts[0]  # evidence reached the AI
    # proposals are not saved — the user applies them as a new version
    assert c.get(f"/api/apiauto/cases/{case['id']}").json()["version"] == 1
    saved = c.patch(f"/api/apiauto/cases/{case['id']}", json={"content": p["content"], "change_note": f"AI 修复（{run_id}）"}).json()
    assert saved["version"] == 2
    rerun = _wait_run(c, c.post("/api/apiauto/runs", json={"case_ids": [case["id"]], "env_id": wenv["id"]}).json()["run_id"])
    assert rerun["status"] == "passed"
    # repair jobs are budget rows, not generation history
    assert all(j["source_kind"] != "repair" for j in c.get("/api/apiauto/generate/jobs").json()["jobs"])


def test_ai_repair_refuses_server_errors(env):
    c = env.client
    app, wenv, _ = _bootstrap(env)
    env.shop.broken_get = True
    case = c.post("/api/apiauto/cases", json={"content": CHAIN_CASE, "app_id": app["id"]}).json()
    run_id = c.post("/api/apiauto/runs", json={"case_ids": [case["id"]], "env_id": wenv["id"]}).json()["run_id"]
    run = _wait_run(c, run_id)
    g = c.get(f"/api/apiauto/runs/{run_id}/repair/gates").json()["items"][str(run["items"][0]["id"])]
    assert g["repairable"] is False and g["kind"] in ("defect", "env"), g
    job_id = c.post(f"/api/apiauto/runs/{run_id}/repair", json={}).json()["job_id"]
    for _ in range(300):
        job = c.get(f"/api/apiauto/repair/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.03)
    assert job["stats"]["refused"] == 1 and job["stats"]["proposals"][0]["status"] == "refused"


def test_strength_in_case_list_and_publish_gate(env):
    c = env.client
    app, _wenv, _ = _bootstrap(env)
    weak = "name: 只看状态码\npriority: P0\nservice: petshop\nsteps:\n  - api: GET /pets\n    assert: [{status: 200}]\n"
    strong = CHAIN_CASE  # create → read (equals) → cross-step
    w = c.post("/api/apiauto/cases", json={"content": weak, "app_id": app["id"]}).json()
    s = c.post("/api/apiauto/cases", json={"content": strong, "app_id": app["id"]}).json()
    lst = {x["id"]: x for x in c.get("/api/apiauto/cases").json()["cases"]}
    assert lst[w["id"]]["strength"]["level"] == "status" and lst[s["id"]]["strength"]["level"] == "cross"
    only_weak = c.get("/api/apiauto/cases", params={"strength": "weak"}).json()
    assert [x["id"] for x in only_weak["cases"]] == [w["id"]] and only_weak["total"] == 1
    # publish gate: P0 + status-only → 409 unless forced (audited); strong case publishes
    r = c.patch(f"/api/apiauto/cases/{w['id']}", json={"status": "published"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "weak_assertions", r.text
    assert c.post("/api/apiauto/cases/bulk-status", json={"ids": [w["id"], s["id"]], "status": "published"}).status_code == 409
    assert c.patch(f"/api/apiauto/cases/{s['id']}", json={"status": "published"}).status_code == 200
    assert c.patch(f"/api/apiauto/cases/{w['id']}", json={"status": "published", "force_publish": True}).status_code == 200
    assert any(a["action"] == "case.publish_weak" for a in c.get("/api/apiauto/audit").json()["entries"])
    ov = c.get("/api/apiauto/overview").json()["strength"]
    assert ov["levels"]["status"] == 1 and ov["levels"]["cross"] == 1 and ov["weak_core"] == 1
    # P2 cases are not gated
    p2 = c.post("/api/apiauto/cases", json={"content": weak.replace("P0", "P2"), "app_id": app["id"]}).json()
    assert c.patch(f"/api/apiauto/cases/{p2['id']}", json={"status": "published"}).status_code == 200


def test_pending_expectations_review_and_business_rules(env):
    c = env.client
    app, _wenv, _ = _bootstrap(env)
    content = ("name: 观测值\npriority: P1\nservice: petshop\nsteps:\n  - api: GET /pets\n    assert:\n      - {status: 200}\n"
               "      - {jsonpath: '$[0].name', equals: seed, source: observed, pending: true}\n")
    case = c.post("/api/apiauto/cases", json={"content": content, "app_id": app["id"]}).json()
    got = c.get(f"/api/apiauto/cases/{case['id']}").json()
    assert got["strength"]["level"] == "status" and got["strength"]["pending"] == 1
    assert [e["key"] for e in got["expectations"] if e["pending"]] == ["0.1"]
    assert [x["id"] for x in c.get("/api/apiauto/cases", params={"strength": "pending"}).json()["cases"]] == [case["id"]]
    assert c.get("/api/apiauto/overview").json()["strength"]["pending_cases"] == 1
    # publishing is gated until the expectation is confirmed
    assert c.patch(f"/api/apiauto/cases/{case['id']}", json={"status": "published"}).status_code == 409
    r = c.post(f"/api/apiauto/cases/{case['id']}/expectations", json={"action": "confirm", "keys": ["0.1"]})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["version"] == 2 and after["strength"]["level"] == "data" and not after["strength"].get("pending")
    assert after["expectations"][1]["source"] == "reviewed"
    assert c.post(f"/api/apiauto/cases/{case['id']}/expectations", json={"action": "confirm"}).status_code == 422
    assert any(a["action"] == "case.expectation_confirm" for a in c.get("/api/apiauto/audit").json()["entries"])
    # business-rule knowledge base on the service
    sid = case["service_id"] or c.get("/api/apiauto/services").json()["services"][0]["id"]
    assert c.patch(f"/api/apiauto/services/{sid}", json={"business_rules": "R1: 宠物名称不能为空\n上架状态为 available"}).status_code == 200
    rules = c.get(f"/api/apiauto/services/{sid}/rules").json()["rules"]
    assert [r["id"] for r in rules] == ["R1", "R2"]
    # strengthening needs an environment
    assert c.post("/api/apiauto/cases/strengthen", json={"case_ids": [case["id"]], "env_id": 99999}).status_code == 404
