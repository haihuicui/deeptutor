"use client";

/**
 * `/api-automation/generate` — intelligent case generation:
 *   wizard (scope: service / chosen interfaces / test points → strategies,
 *   rules + AI, validation environment, budget → zero-token estimate) and
 *   job view (progress, log, results grouped by verdict: passed / repaired /
 *   suspected defect / blocked / case issue / environment / needs
 *   confirmation, with bulk publish and inline resolution).
 */
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, Calculator, Play, Sparkles, Square } from "lucide-react";

import { Button, Field, InlineAlert, Select, Skeleton, StatusChip, FILTER_INPUT_CLASS, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import {
  bulkCaseStatus,
  cancelGenJob,
  getApiSettings,
  getGenJob,
  listDefs,
  listGenJobs,
  listServices,
  listTestPointBatches,
  listTestPoints,
  previewGenerate,
  resolveUncertain,
  startGenerate,
  type ApiCase,
  type ApiDef,
  type ApiService,
  type GenJob,
  type GenerateInput,
  type GeneratePreview,
  type TestPoint,
  type TestPointBatch,
} from "@/lib/apiauto-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import {
  ApiRunDialog,
  ApiShell,
  Card,
  CategoryChip,
  Crumb,
  EnvSelect,
  MethodBadge,
  Tabs,
  categoryLabel,
  designMethodLabel,
  errMsg,
  fmtTime,
  sourceLabel,
  usePolling,
  useQueryParam,
} from "./shared";

const STRATEGIES = ["positive", "data_checks", "required", "type", "boundary", "enum", "format", "auth", "crud_chain"] as const;
const CATEGORY_ORDER = ["passed", "repaired", "defect", "blocked", "uncertain", "case_issue", "env", "unvalidated"] as const;

function jobStatusChip(tt: WaT, status: string) {
  switch (status) {
    case "running":
      return <StatusChip tone="info">{tt("aa.job.running", "Running", "进行中")}</StatusChip>;
    case "queued":
      return <StatusChip tone="neutral">{tt("aa.job.queued", "Queued", "排队中")}</StatusChip>;
    case "done":
      return <StatusChip tone="success">{tt("aa.job.done", "Done", "已完成")}</StatusChip>;
    case "cancelled":
      return <StatusChip tone="neutral">{tt("aa.job.cancelled", "Cancelled", "已取消")}</StatusChip>;
    default:
      return <StatusChip tone="danger">{tt("aa.job.error", "Failed", "失败")}</StatusChip>;
  }
}

function phaseLabel(tt: WaT, phase?: string) {
  switch (phase) {
    case "rules":
      return tt("aa.job.phRules", "Rule generation", "规则生成");
    case "ai":
      return tt("aa.job.phAi", "AI generation", "AI 生成");
    case "validating":
      return tt("aa.job.phValidate", "Validating against the environment", "实跑验证");
    case "saving":
      return tt("aa.job.phSave", "Saving", "保存");
    case "done":
      return tt("aa.job.phDone", "Finished", "已结束");
    default:
      return phase || "—";
  }
}

// ---------------------------------------------------------------------------
// Wizard
// ---------------------------------------------------------------------------

function Wizard({ onStarted }: { onStarted: (jobId: string) => void }) {
  const { tt } = useWaT();
  const [defsParam] = useQueryParam("defs", "");
  const [serviceParam] = useQueryParam("service", "");
  const [scope, setScope] = useState<"service" | "defs" | "test_points">(defsParam ? "defs" : "service");
  const [services, setServices] = useState<ApiService[]>([]);
  const [serviceId, setServiceId] = useState(serviceParam);
  const [defs, setDefs] = useState<ApiDef[]>([]);
  const [picked, setPicked] = useState<Set<number>>(new Set(defsParam ? defsParam.split(",").map(Number).filter(Boolean) : []));
  const [defFilter, setDefFilter] = useState("");
  const [batches, setBatches] = useState<TestPointBatch[]>([]);
  const [batchId, setBatchId] = useState("");
  const [points, setPoints] = useState<TestPoint[]>([]);
  const [pickedPoints, setPickedPoints] = useState<Set<number>>(new Set());
  const [envId, setEnvId] = useState<number | null>(null);
  const [strategies, setStrategies] = useState<Set<string>>(new Set(STRATEGIES));
  const [useRules, setUseRules] = useState(true);
  const [useAi, setUseAi] = useState(true);
  const [validate, setValidate] = useState(true);
  const [perApi, setPerApi] = useState(6);
  const [hint, setHint] = useState("");
  const [budget, setBudget] = useState<number | "">("");
  const [aiAvailable, setAiAvailable] = useState<boolean | null>(null);
  const [preview, setPreview] = useState<GeneratePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    listServices()
      .then((s) => {
        setServices(s);
        if (!serviceParam && s.length) setServiceId((cur) => cur || String(s[0].id));
      })
      .catch(() => undefined);
    getApiSettings()
      .then((s) => {
        setAiAvailable(!!s.ai_available);
        if (!s.ai_available) setUseAi(false);
      })
      .catch(() => setAiAvailable(false));
    listTestPointBatches()
      .then(setBatches)
      .catch(() => undefined);
  }, [serviceParam]);

  useEffect(() => {
    if (scope === "defs")
      listDefs({ service_id: serviceId ? Number(serviceId) : null })
        .then(setDefs)
        .catch(() => undefined);
  }, [scope, serviceId]);

  useEffect(() => {
    if (!batchId) {
      setPoints([]);
      return;
    }
    listTestPoints(batchId)
      .then((r) => setPoints(r.points))
      .catch((err) => setError(errMsg(err)));
  }, [batchId]);

  useEffect(() => setPreview(null), [scope, serviceId, picked, pickedPoints, strategies, useRules, useAi, perApi]);

  const shownDefs = useMemo(() => {
    const n = defFilter.trim().toLowerCase();
    return n ? defs.filter((d) => `${d.method} ${d.path} ${d.summary}`.toLowerCase().includes(n)) : defs;
  }, [defs, defFilter]);

  const body = (): GenerateInput => ({
    source_kind: scope,
    service_id: scope === "service" && serviceId ? Number(serviceId) : null,
    def_ids: scope === "defs" ? Array.from(picked) : [],
    point_ids: scope === "test_points" ? Array.from(pickedPoints) : [],
    env_id: envId,
    strategies: Array.from(strategies),
    per_api: perApi,
    use_rules: scope === "test_points" ? false : useRules,
    use_ai: useAi,
    validate: validate && envId != null,
    budget_tokens: budget === "" ? null : budget,
    hint: hint.trim(),
  });

  const ready =
    (scope === "service" && !!serviceId) || (scope === "defs" && picked.size > 0) || (scope === "test_points" && pickedPoints.size > 0 && useAi);

  const estimate = async () => {
    setError("");
    try {
      setPreview(await previewGenerate(body()));
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const { job_id } = await startGenerate(body());
      onStarted(job_id);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const toggle = <T,>(set: Set<T>, v: T, apply: (s: Set<T>) => void) => {
    const n = new Set(set);
    if (n.has(v)) n.delete(v);
    else n.add(v);
    apply(n);
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
      <div className="space-y-4">
        <Card className="space-y-3">
          <h2 className="text-sm font-semibold">{tt("aa.gen.step1", "1. What to generate for", "1. 生成范围")}</h2>
          <Tabs
            value={scope}
            onChange={setScope}
            tabs={[
              { key: "service", label: tt("aa.gen.byService", "Whole service", "整个服务") },
              { key: "defs", label: tt("aa.gen.byDefs", "Chosen interfaces", "指定接口") },
              { key: "test_points", label: tt("aa.gen.byPoints", "From test points", "基于测试点") },
            ]}
          />
          {scope !== "test_points" && (
            <Select
              value={serviceId}
              onChange={setServiceId}
              aria-label={tt("aa.cases.fService", "Service", "服务")}
              options={[
                ...(scope === "defs" ? [{ value: "", label: tt("aa.assets.allServices", "All services", "全部服务") }] : []),
                ...services.map((s) => ({ value: String(s.id), label: s.name })),
              ]}
            />
          )}
          {scope === "defs" && (
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <input className={cn(FILTER_INPUT_CLASS, "flex-1")} value={defFilter} onChange={(e) => setDefFilter(e.target.value)} placeholder={tt("aa.assets.search", "Search path, summary, tag…", "搜索路径、名称、标签…")} />
                <button type="button" className="text-xs text-primary hover:underline" onClick={() => setPicked(new Set([...picked, ...shownDefs.map((d) => d.id)]))}>
                  {tt("aa.gen.pickAll", "Select shown", "全选当前")}
                </button>
                <button type="button" className="text-xs text-muted-foreground hover:underline" onClick={() => setPicked(new Set())}>
                  {tt("aa.gen.clear", "Clear", "清空")}
                </button>
              </div>
              <div className="max-h-72 overflow-y-auto rounded-lg border border-border">
                {shownDefs.map((d) => (
                  <label key={d.id} className="flex cursor-pointer items-center gap-2 border-b border-border px-3 py-1.5 text-sm last:border-0 hover:bg-muted/40">
                    <input type="checkbox" checked={picked.has(d.id)} onChange={() => toggle(picked, d.id, setPicked)} />
                    <MethodBadge method={d.method} />
                    <span className="truncate font-mono text-xs">{d.path}</span>
                    <span className="ml-auto truncate text-xs text-muted-foreground">{d.summary}</span>
                    {!d.case_count && <span className="text-[10px] text-amber-600">{tt("aa.gen.uncovered", "uncovered", "未覆盖")}</span>}
                  </label>
                ))}
              </div>
              <div className="text-xs text-muted-foreground">{tt("aa.gen.picked", "{{n}} selected", "已选 {{n}} 个", { n: picked.size })}</div>
            </div>
          )}
          {scope === "test_points" && (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">
                {tt(
                  "aa.gen.pointsDesc",
                  "Uses test points from the requirement → test point module (only those marked as API-automatable). AI maps each point to interfaces and writes scenario cases linked back to the point.",
                  "使用「需求 → 测试点」模块中标记为接口可自动化的测试点，AI 将其映射到接口并生成场景用例，用例回链到测试点。",
                )}
              </p>
              <Select
                value={batchId}
                onChange={setBatchId}
                aria-label={tt("aa.gen.batch", "Test point batch", "测试点批次")}
                placeholder={tt("aa.gen.batchPick", "Choose a batch", "选择批次")}
                options={batches.map((b) => ({ value: String(b.id), label: String(b.title || b.name || b.id) }))}
              />
              {batchId && points.length === 0 && <div className="text-sm text-muted-foreground">{tt("aa.gen.noPoints", "No API-automatable points in this batch", "该批次没有可接口自动化的测试点")}</div>}
              {points.length > 0 && (
                <div className="max-h-72 overflow-y-auto rounded-lg border border-border">
                  {points.map((p) => (
                    <label key={p.id} className="flex cursor-pointer items-start gap-2 border-b border-border px-3 py-1.5 text-sm last:border-0 hover:bg-muted/40">
                      <input type="checkbox" className="mt-1" checked={pickedPoints.has(p.id)} onChange={() => toggle(pickedPoints, p.id, setPickedPoints)} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{p.title}</span>
                        <span className="text-xs text-muted-foreground">
                          {[p.module, p.test_category, p.priority_suggested].filter(Boolean).join(" · ")}
                          {p.case_ids.length > 0 && ` · ${tt("aa.gen.hasCases", "{{n}} cases", "已有 {{n}} 条用例", { n: p.case_ids.length })}`}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}
        </Card>

        <Card className="space-y-3">
          <h2 className="text-sm font-semibold">{tt("aa.gen.step2", "2. How", "2. 生成方式")}</h2>
          <div className="flex flex-wrap gap-4 text-sm">
            <label className={cn("flex items-center gap-2", scope === "test_points" && "opacity-50")}>
              <input type="checkbox" checked={useRules && scope !== "test_points"} disabled={scope === "test_points"} onChange={(e) => setUseRules(e.target.checked)} />
              {tt("aa.gen.rules", "Rule engine (zero tokens)", "规则引擎（不耗 token）")}
            </label>
            <label className={cn("flex items-center gap-2", !aiAvailable && "opacity-50")}>
              <input type="checkbox" checked={useAi} disabled={!aiAvailable} onChange={(e) => setUseAi(e.target.checked)} />
              {tt("aa.gen.ai", "AI business cases & scenarios", "AI 业务用例与场景")}
            </label>
          </div>
          {aiAvailable === false && (
            <InlineAlert tone="warning">
              {tt("aa.gen.noAi", "No LLM is configured — only rule-based cases can be generated. Configure one under Settings → Models.", "未配置大模型 —— 仅能生成规则用例。可在「设置 → 模型」中配置。")}
            </InlineAlert>
          )}
          {useRules && scope !== "test_points" && (
            <div className="flex flex-wrap gap-1.5">
              {STRATEGIES.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => toggle(strategies, s, setStrategies)}
                  className={cn(
                    "rounded-full border px-2.5 py-0.5 text-xs",
                    strategies.has(s) ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground",
                  )}
                >
                  {designMethodLabel(tt, s)}
                </button>
              ))}
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={tt("aa.gen.perApi", "Max cases per interface", "每个接口最多用例数")}>
              <input type="number" min={1} max={30} className={FORM_INPUT_CLASS} value={perApi} onChange={(e) => setPerApi(Number(e.target.value))} />
            </Field>
            <Field label={tt("aa.gen.budget", "Token budget (optional)", "Token 预算（可选）")}>
              <input
                type="number"
                min={1000}
                className={FORM_INPUT_CLASS}
                value={budget}
                onChange={(e) => setBudget(e.target.value ? Number(e.target.value) : "")}
                placeholder={tt("aa.gen.budgetDefault", "System default", "使用系统默认")}
              />
            </Field>
          </div>
          {useAi && (
            <Field label={tt("aa.gen.hint", "Business notes for AI (optional)", "给 AI 的业务说明（可选）")}>
              <textarea
                className={cn(FORM_INPUT_CLASS, "h-20")}
                value={hint}
                onChange={(e) => setHint(e.target.value)}
                placeholder={tt("aa.gen.hintPh", "e.g. success is body.code == 200; a cart needs login; stock must not go negative", "例如：成功以 body.code == 200 判断；加购需要登录；库存不能为负")}
              />
            </Field>
          )}
        </Card>

        <Card className="space-y-3">
          <h2 className="text-sm font-semibold">{tt("aa.gen.step3", "3. Validate by really running", "3. 实跑验证")}</h2>
          <p className="text-xs text-muted-foreground">
            {tt(
              "aa.gen.validateDesc",
              "Every generated case is executed against the environment. Failures are auto-repaired when the case is wrong, and reported as suspected defects when the service is wrong — never silently “fixed” by changing expectations.",
              "每条生成的用例都会在所选环境中真实执行。用例写错会自动修复；被测服务有问题则报告为疑似缺陷 —— 绝不通过改预期来“修好”。",
            )}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <EnvSelect value={envId} onChange={setEnvId} className="min-w-[240px]" />
            <label className={cn("flex items-center gap-2 text-sm", envId == null && "opacity-50")}>
              <input type="checkbox" checked={validate && envId != null} disabled={envId == null} onChange={(e) => setValidate(e.target.checked)} />
              {tt("aa.gen.validate", "Validate & repair", "验证并修复")}
            </label>
          </div>
          {envId == null && <div className="text-xs text-amber-600">{tt("aa.gen.noEnv", "Without an environment cases stay unvalidated drafts.", "不选择环境时，用例将作为未验证草稿保存。")}</div>}
        </Card>
      </div>

      <div className="space-y-3">
        <Card className="sticky top-0 space-y-3">
          <h2 className="text-sm font-semibold">{tt("aa.gen.summary", "Summary", "汇总")}</h2>
          {preview ? (
            <dl className="grid grid-cols-[1fr_auto] gap-y-1 text-sm">
              <dt className="text-muted-foreground">{tt("aa.gen.pvDefs", "Interfaces", "接口")}</dt>
              <dd className="tabular-nums">{preview.defs}</dd>
              <dt className="text-muted-foreground">{tt("aa.gen.pvRules", "Rule cases", "规则用例")}</dt>
              <dd className="tabular-nums">{preview.rule_cases}</dd>
              <dt className="text-muted-foreground">{tt("aa.gen.pvBatches", "AI batches", "AI 批次")}</dt>
              <dd className="tabular-nums">{preview.ai_batches}</dd>
              <dt className="text-muted-foreground">{tt("aa.gen.pvTokens", "Estimated tokens", "预计 token")}</dt>
              <dd className="tabular-nums">≈ {preview.estimated_tokens.toLocaleString()}</dd>
              <dt className="text-muted-foreground">{tt("aa.gen.pvBudget", "Budget cap", "预算上限")}</dt>
              <dd className="tabular-nums">{preview.budget_tokens.toLocaleString()}</dd>
            </dl>
          ) : (
            <p className="text-xs text-muted-foreground">{tt("aa.gen.pvHint", "Estimate first — it costs no tokens.", "可先估算 —— 估算不消耗 token。")}</p>
          )}
          {preview && preview.estimated_tokens > preview.budget_tokens && (
            <InlineAlert tone="warning">{tt("aa.gen.overBudget", "The estimate exceeds the budget; generation stops when the budget is used up.", "预计用量超过预算，预算耗尽时生成会停止。")}</InlineAlert>
          )}
          {error && <InlineAlert tone="danger">{error}</InlineAlert>}
          <div className="flex gap-2">
            <Button variant="secondary" onClick={estimate} disabled={!ready}>
              <Calculator className="mr-1.5 h-4 w-4" />
              {tt("aa.gen.estimate", "Estimate", "估算")}
            </Button>
            <Button onClick={start} disabled={!ready || busy || (!useRules && !useAi)} className="flex-1">
              <Sparkles className="mr-1.5 h-4 w-4" />
              {busy ? tt("aa.gen.starting", "Starting…", "启动中…") : tt("aa.gen.start", "Generate", "开始生成")}
            </Button>
          </div>
          {scope === "test_points" && !useAi && <div className="text-xs text-amber-600">{tt("aa.gen.pointsNeedAi", "Test-point generation needs AI.", "基于测试点生成需要 AI。")}</div>}
        </Card>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Job view
// ---------------------------------------------------------------------------

function JobCaseRow({ c, onResolved }: { c: ApiCase; onResolved: () => void }) {
  const { tt } = useWaT();
  const gen = c.meta?.gen ?? {};
  const [busy, setBusy] = useState(false);
  const resolve = async (d: "accept_actual" | "keep_expectation" | "discard") => {
    setBusy(true);
    try {
      await resolveUncertain(c.id, d);
      onResolved();
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="py-2">
      <div className="flex flex-wrap items-center gap-2">
        <Link href={`/api-automation/cases/${c.id}`} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline">
          {c.title}
        </Link>
        <span className="text-xs text-muted-foreground">
          {sourceLabel(tt, c.source)} · {designMethodLabel(tt, gen.design_method)}
        </span>
        {c.status !== "draft" && <StatusChip tone={c.status === "published" ? "success" : "neutral"}>{c.status}</StatusChip>}
      </div>
      {gen.reason && <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{gen.reason}</p>}
      {gen.category === "uncertain" && !gen.resolved_by && c.status !== "archived" && (
        <div className="mt-1 flex flex-wrap gap-1.5">
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => resolve("keep_expectation")}>
            {tt("aa.case.keep", "Expectation is right (defect)", "预期正确（是缺陷）")}
          </Button>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => resolve("accept_actual")}>
            {tt("aa.case.accept", "Actual behaviour is right", "实际表现正确")}
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => resolve("discard")}>
            {tt("aa.case.discard", "Discard case", "丢弃用例")}
          </Button>
        </div>
      )}
    </li>
  );
}

function JobView({ jobId, onBack }: { jobId: string; onBack: () => void }) {
  const { tt, lang } = useWaT();
  const [job, setJob] = useState<GenJob | null>(null);
  const [cat, setCat] = useState<string>("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [runIds, setRunIds] = useState<number[] | null>(null);

  const load = useCallback(async () => {
    try {
      setJob(await getGenJob(jobId));
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [jobId]);
  useEffect(() => {
    load();
  }, [load]);
  const active = !!job && (job.status === "running" || job.status === "queued");
  usePolling(load, 2500, active);

  const groups = useMemo(() => {
    const g: Record<string, ApiCase[]> = {};
    for (const c of job?.cases ?? []) {
      const k = c.meta?.gen?.category || "unvalidated";
      (g[k] ??= []).push(c);
    }
    return g;
  }, [job]);
  const cats = CATEGORY_ORDER.filter((k) => groups[k]?.length);
  const currentCat = cat && groups[cat]?.length ? cat : cats[0] ?? "";
  const shown = groups[currentCat] ?? [];

  const publish = async (ids: number[]) => {
    setBusy(true);
    try {
      await bulkCaseStatus(ids, "published");
      await load();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  if (!job) return error ? <InlineAlert tone="danger">{error}</InlineAlert> : <Skeleton className="h-64" />;
  const s = job.stats;
  const pct = s.total ? Math.min(100, Math.round(((s.done ?? 0) / s.total) * 100)) : active ? 5 : 100;
  const publishable = shown.filter((c) => c.status === "draft" || c.status === "validated").map((c) => c.id);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={onBack}>
          <ArrowLeft className="mr-1 h-4 w-4" />
          {tt("aa.gen.back", "All jobs", "全部任务")}
        </Button>
        <span className="font-mono text-sm">{job.id}</span>
        {jobStatusChip(tt, job.status)}
        <span className="text-xs text-muted-foreground">
          {job.created_by} · {fmtTime(job.created_at, lang)}
        </span>
        {active && (
          <Button size="sm" variant="secondary" className="ml-auto" onClick={() => cancelGenJob(job.id).then(load)}>
            <Square className="mr-1 h-3.5 w-3.5" />
            {tt("aa.gen.cancel", "Cancel", "取消")}
          </Button>
        )}
      </div>
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {job.error && <InlineAlert tone="danger">{job.error}</InlineAlert>}

      <Card className="space-y-2">
        <div className="flex items-center justify-between text-sm">
          <span>{phaseLabel(tt, s.phase)}</span>
          <span className="text-xs text-muted-foreground">
            {s.done ?? 0}/{s.total ?? 0} · {tt("aa.gen.tokens", "{{n}} tokens", "{{n}} token", { n: (job.tokens_used || 0).toLocaleString() })}
            {s.llm_calls ? ` · ${tt("aa.gen.calls", "{{n}} LLM calls", "{{n}} 次调用", { n: s.llm_calls })}` : ""}
          </span>
        </div>
        <div className="h-2 overflow-hidden rounded-full bg-muted">
          <div className={cn("h-full bg-primary transition-all", active && "animate-pulse")} style={{ width: `${pct}%` }} />
        </div>
        <div className="flex flex-wrap gap-3 pt-1 text-xs">
          {CATEGORY_ORDER.filter((k) => k !== "unvalidated").map((k) => (
            <span key={k} className="flex items-center gap-1">
              <CategoryChip category={k} />
              <span className="tabular-nums">{(s as Record<string, number | undefined>)[k] ?? 0}</span>
            </span>
          ))}
          {(s.dropped ?? 0) > 0 && <span className="text-muted-foreground">{tt("aa.gen.dropped", "{{n}} invalid AI outputs dropped", "丢弃 {{n}} 条无效 AI 输出", { n: s.dropped ?? 0 })}</span>}
          {(s.pending_expectations ?? 0) > 0 && (
            <Link href="/api-automation/cases?strength=pending" className="text-amber-700 hover:underline dark:text-amber-400">
              {tt("aa.gen.pendingExp", "{{n}} untraceable expected values marked pending review", "{{n}} 个无法溯源的期望值已标记待确认", { n: s.pending_expectations ?? 0 })}
            </Link>
          )}
        </div>
      </Card>

      {cats.length > 0 && (
        <Card className="space-y-3">
          <Tabs value={currentCat} onChange={setCat} tabs={cats.map((k) => ({ key: k, label: categoryLabel(tt, k), count: groups[k].length }))} />
          <p className="text-xs text-muted-foreground">
            {currentCat === "defect"
              ? tt("aa.gen.catDefect", "The case is believed correct but the service failed it — review and turn into defect reports from the execution page.", "用例被判断为正确但服务未通过 —— 请复核，并可在执行页生成缺陷报告。")
              : currentCat === "blocked"
                ? tt("aa.gen.catBlocked", "A setup step (e.g. creating test data) failed with a server error, so the case could not reach the interface under test.", "前置步骤（如造数）返回服务端错误，用例无法到达被测接口。")
                : currentCat === "uncertain"
                  ? tt("aa.gen.catUncertain", "Evidence is ambiguous — decide whether the expectation or the actual behaviour is right.", "证据不足以判断 —— 请确认预期与实际哪一方正确。")
                  : currentCat === "case_issue"
                    ? tt("aa.gen.catIssue", "Repair rounds were used up; the case itself probably still has a problem.", "自动修复轮次已用完，用例本身可能仍有问题。")
                    : currentCat === "env"
                      ? tt("aa.gen.catEnv", "Network, auth or environment problems prevented validation.", "网络、鉴权或环境问题导致无法验证。")
                      : tt("aa.gen.catOk", "Validated against the environment — ready to publish.", "已在环境中实跑验证 —— 可以发布。")}
          </p>
          <div className="flex flex-wrap gap-2">
            {(currentCat === "passed" || currentCat === "repaired") && publishable.length > 0 && (
              <Button size="sm" onClick={() => publish(publishable)} disabled={busy}>
                {tt("aa.gen.publishAll", "Publish {{n}} cases", "发布 {{n}} 条用例", { n: publishable.length })}
              </Button>
            )}
            <Button size="sm" variant="secondary" onClick={() => setRunIds(shown.map((c) => c.id))}>
              <Play className="mr-1 h-3.5 w-3.5" />
              {tt("aa.gen.runGroup", "Run these", "执行这些用例")}
            </Button>
            <Link href={`/api-automation/cases?job=${job.id}`}>
              <Button size="sm" variant="ghost">
                {tt("aa.gen.openLib", "Open in case library", "在用例库中查看")}
              </Button>
            </Link>
          </div>
          <ul className="divide-y divide-border">
            {shown.map((c) => (
              <JobCaseRow key={c.id} c={c} onResolved={load} />
            ))}
          </ul>
        </Card>
      )}

      <Card>
        <h3 className="mb-2 text-sm font-semibold">{tt("aa.gen.log", "Log", "日志")}</h3>
        <div className="max-h-64 space-y-0.5 overflow-y-auto font-mono text-[11px]">
          {job.log.length === 0 && <div className="text-muted-foreground">—</div>}
          {job.log.map((l, i) => (
            <div key={i} className={cn(l.level === "error" ? "text-destructive" : l.level === "warn" ? "text-amber-600" : "text-muted-foreground")}>
              <span className="mr-2 opacity-60">{new Date(l.t * 1000).toLocaleTimeString()}</span>
              {l.msg}
            </div>
          ))}
        </div>
      </Card>
      <ApiRunDialog open={!!runIds} caseIds={runIds ?? []} defaultEnvId={(job.config.env_id as number | null | undefined) ?? null} onClose={() => setRunIds(null)} />
    </div>
  );
}

function JobList({ onOpen }: { onOpen: (id: string) => void }) {
  const { tt, lang } = useWaT();
  const [jobs, setJobs] = useState<GenJob[] | null>(null);
  const load = useCallback(() => {
    listGenJobs(30)
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);
  useEffect(load, [load]);
  usePolling(load, 4000, !!jobs?.some((j) => j.status === "running" || j.status === "queued"));
  if (!jobs) return <Skeleton className="h-32" />;
  if (!jobs.length) return null;
  return (
    <Card>
      <h2 className="mb-2 text-sm font-semibold">{tt("aa.ov.jobs", "Generation jobs", "生成任务")}</h2>
      <table className="w-full text-sm">
        <tbody>
          {jobs.map((j) => (
            <tr key={j.id} className="cursor-pointer border-t border-border first:border-0 hover:bg-muted/40" onClick={() => onOpen(j.id)}>
              <td className="py-2 font-mono text-xs">{j.id}</td>
              <td className="py-2">{jobStatusChip(tt, j.status)}</td>
              <td className="py-2 text-xs text-muted-foreground">
                {j.source_kind === "test_points" ? tt("aa.gen.byPoints", "From test points", "基于测试点") : j.source_kind === "service" ? tt("aa.gen.byService", "Whole service", "整个服务") : tt("aa.gen.byDefs", "Chosen interfaces", "指定接口")}
              </td>
              <td className="py-2 text-xs">
                {tt("aa.gen.rowStats", "{{n}} cases · ✓{{p}} · defects {{d}} · blocked {{b}}", "{{n}} 条 · 通过 {{p}} · 缺陷 {{d}} · 阻塞 {{b}}", {
                  n: j.case_ids.length,
                  p: (j.stats.passed ?? 0) + (j.stats.repaired ?? 0),
                  d: j.stats.defect ?? 0,
                  b: j.stats.blocked ?? 0,
                })}
              </td>
              <td className="py-2 text-xs text-muted-foreground">{tt("aa.gen.tokens", "{{n}} tokens", "{{n}} token", { n: j.tokens_used.toLocaleString() })}</td>
              <td className="py-2 text-right text-xs text-muted-foreground">{fmtTime(j.created_at, lang)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export default function GeneratePage() {
  const { tt } = useWaT();
  const [job, setJob] = useQueryParam("job", "");
  return (
    <ApiShell
      title={tt("aa.gen.title", "Intelligent generation", "智能生成")}
      breadcrumb={job ? <Crumb>{job}</Crumb> : undefined}
      subtitle={tt(
        "aa.gen.subtitle",
        "Rules cover structure (required, types, boundaries, enums, auth, CRUD chains); AI adds business rules and scenarios; every case is validated by actually running it.",
        "规则覆盖结构类用例（必填、类型、边界、枚举、鉴权、CRUD 链路），AI 补充业务规则与场景，每条用例都经过实跑验证。",
      )}
    >
      {job ? (
        <JobView jobId={job} onBack={() => setJob("")} />
      ) : (
        <div className="space-y-4">
          <Wizard onStarted={setJob} />
          <JobList onOpen={setJob} />
        </div>
      )}
    </ApiShell>
  );
}

