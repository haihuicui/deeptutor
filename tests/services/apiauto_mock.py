"""In-process pet-shop API (httpx.MockTransport) + its OpenAPI document,
shared by the API-automation tests."""

from __future__ import annotations

import copy
import json
from typing import Any
from urllib.parse import parse_qs

import httpx

API_KEY = "k-secret-123456"
PASSWORD = "pw-very-secret-42"
TOKEN = "tok-abcdef1234567"

OPENAPI: dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "petshop", "version": "1.0"},
    "servers": [{"url": "http://shop.test/api"}],
    "components": {
        "securitySchemes": {"key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
        "schemas": {
            "Pet": {
                "type": "object",
                "required": ["id", "name"],
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string", "maxLength": 20},
                    "status": {"type": "string", "enum": ["available", "sold"]},
                    # self-recursive → resolver depth regression (UnknownType 'type')
                    "children": {"type": "array", "items": {"$ref": "#/components/schemas/Pet"}},
                },
            },
            "NewPet": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 20},
                    "status": {"type": "string", "enum": ["available", "sold"]},
                },
            },
        },
    },
    "paths": {
        "/pets": {
            "get": {
                "operationId": "listPets",
                "summary": "List pets",
                "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 50}}],
                "responses": {"200": {"description": "ok", "content": {"application/json": {
                    "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Pet"}}}}}},
            },
            "post": {
                "operationId": "createPet",
                "summary": "Create a pet",
                "security": [{"key": []}],
                "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/NewPet"}}}},
                "responses": {
                    "201": {"description": "created", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}},
                    "400": {"description": "invalid"},
                    "401": {"description": "no key"},
                },
            },
        },
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "summary": "Get a pet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}},
                              "404": {"description": "missing"}},
            },
            "delete": {
                "operationId": "deletePet",
                "summary": "Delete a pet",
                "security": [{"key": []}],
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"204": {"description": "deleted"}, "404": {"description": "missing"}},
            },
        },
        "/login": {
            "post": {
                "operationId": "login",
                "summary": "Login",
                "requestBody": {"content": {"application/x-www-form-urlencoded": {"schema": {
                    "type": "object", "required": ["username", "password"],
                    "properties": {"username": {"type": "string"}, "password": {"type": "string"}}}}}},
                "responses": {"200": {"description": "ok"}, "401": {"description": "bad"}},
            }
        },
        "/me": {
            "get": {"operationId": "me", "summary": "Current user", "responses": {"200": {"description": "ok"}}}
        },
    },
}


def openapi_text(mutate: Any = None) -> str:
    doc = copy.deepcopy(OPENAPI)
    if mutate:
        mutate(doc)
    return json.dumps(doc)


class PetShop:
    """Stateful fake server. ``calls`` records (method, path, headers)."""

    def __init__(self, *, lax: bool = False, broken_get: bool = False) -> None:
        self.pets: dict[int, dict[str, Any]] = {1: {"id": 1, "name": "Seed", "status": "available"}}
        self.next_id = 100
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.lax = lax
        self.broken_get = broken_get

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        self.calls.append((method, path, dict(request.headers)))
        if not path.startswith("/api/"):
            return httpx.Response(404, json={"error": "not found"})
        path = path[4:]
        if path == "/login" and method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if form.get("password") == PASSWORD:
                return httpx.Response(200, json={"token": TOKEN})
            return httpx.Response(401, json={"error": "bad credentials"})
        if path == "/me":
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401, json={"error": "login required"})
            return httpx.Response(200, json={"user": "bob"})
        if path == "/pets" and method == "GET":
            raw_limit = request.url.params.get("limit") or "20"
            if not raw_limit.lstrip("-").isdigit():
                return httpx.Response(400, json={"error": "limit must be integer"})
            limit = int(raw_limit)
            if not self.lax and not (1 <= limit <= 50):
                return httpx.Response(400, json={"error": "limit out of range"})
            return httpx.Response(200, json=list(self.pets.values())[:limit])
        if path == "/pets" and method == "POST":
            if request.headers.get("x-api-key") != API_KEY and not self.lax:
                return httpx.Response(401, json={"error": "api key required"})
            try:
                body = json.loads(request.content or b"{}")
            except json.JSONDecodeError:
                return httpx.Response(400, json={"error": "bad json"})
            name = body.get("name") if isinstance(body, dict) else None
            if not self.lax:
                if not isinstance(name, str) or not (1 <= len(name) <= 20):
                    return httpx.Response(400, json={"error": "name invalid"})
                if "status" in body and body["status"] not in ("available", "sold"):
                    return httpx.Response(400, json={"error": "status invalid"})
            pet = {"id": self.next_id, "name": name if isinstance(name, str) else "x", "status": body.get("status", "available")
                   if isinstance(body, dict) else "available"}
            self.next_id += 1
            self.pets[pet["id"]] = pet
            return httpx.Response(201, json=pet)
        if path.startswith("/pets/"):
            raw = path.split("/")[2]
            if not raw.isdigit():
                return httpx.Response(400, json={"error": "id must be integer"})
            pid = int(raw)
            if method == "GET":
                if self.broken_get:
                    return httpx.Response(500, text="Internal Server Error")
                pet = self.pets.get(pid)
                return httpx.Response(200, json=pet) if pet else httpx.Response(404, json={"error": "missing"})
            if method == "DELETE":
                if request.headers.get("x-api-key") != API_KEY and not self.lax:
                    return httpx.Response(401, json={"error": "api key required"})
                return httpx.Response(204) if self.pets.pop(pid, None) else httpx.Response(404, json={"error": "missing"})
        return httpx.Response(405, json={"error": "method not allowed"})


def setup_env(store: Any, root: Any, *, profiles: bool = True) -> dict[str, Any]:
    """App + environment (base http://shop.test) + imported petshop assets +
    auth profiles ``key`` (apikey, default) and ``user`` (login flow)."""
    from deeptutor.services.apiauto.assets import apply_import
    from deeptutor.services.apiauto.importers import import_document
    from deeptutor.services.webauto import vault

    app_id = store.create_app(name="petshop")
    env_id = store.create_env(app_id=app_id, name="test", base_url="http://shop.test")
    out = apply_import(store, import_document(openapi_text()), app_id=app_id, created_by="alice")
    if profiles:
        store.api_create_auth_profile(env_id=env_id, name="key", kind="apikey", config={"name": "X-API-Key", "in": "header"},
                                      secret_enc=vault.encrypt(root, json.dumps({"key": API_KEY})), ttl_s=1800, is_default=True)
        store.api_create_auth_profile(
            env_id=env_id, name="user", kind="login",
            config={"request": {"method": "POST", "url": "/login", "form": {"username": "bob", "password": "{{secret.password}}"}},
                    "extract": {"from": "jsonpath", "path": "$.token"},
                    "inject": {"in": "header", "name": "Authorization", "prefix": "Bearer "}},
            secret_enc=vault.encrypt(root, json.dumps({"password": PASSWORD})), ttl_s=600, is_default=False)
    return {"app_id": app_id, "env_id": env_id, "service": out["service"], "import": out}


CHAIN_CASE = """
name: 创建后可查询并删除
tags: [smoke]
priority: P0
service: petshop
auth: key
steps:
  - name: 创建宠物
    api: POST /pets
    request:
      json: {name: "Rex-{{run.prefix}}"}
    extract: {pid: "$.id"}
    assert:
      - status: 201
      - {jsonpath: "$.name", contains: "Rex"}
  - name: 查询宠物
    api: GET /pets/{petId}
    request:
      path_params: {petId: "{{pid}}"}
    assert:
      - status: 200
      - {jsonpath: "$.status", equals: available}
teardown:
  - name: 删除
    api: DELETE /pets/{petId}
    request:
      path_params: {petId: "{{pid}}"}
"""

LOGIN_CASE = """
name: 登录后查看个人信息
service: petshop
auth: user
steps:
  - name: me
    api: GET /me
    assert:
      - status: 200
      - {jsonpath: "$.user", equals: bob}
"""
