"""API automation (接口自动化智能测试).

Phase 1 — assets (OpenAPI / Swagger / Postman / Apifox / YApi / HAR / cURL
import + diff), environment config (service map, variables, auth profiles,
protection level, egress allow-list), the declarative YAML DSL engine on
httpx (REST + GraphQL), assertions, execution through the shared web-automation
execution engine (``web_exec_runs`` kind ``api`` / ``mixed``), mixed suites,
CI + JUnit.

Phase 2 — AI generation (rules + LLM), dependency-graph scenario chains,
validation loop with the "never change business expectations" repair rule,
failure clustering / attribution, flaky detection, natural-language edits,
test-point → API-case generation.

Everything lives in the per-user ``webauto.db`` (schema v4, ``api_*`` tables).
"""

from __future__ import annotations

__all__: list[str] = []
