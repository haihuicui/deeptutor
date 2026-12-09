"use client";

/**
 * `/automation/explore` — the explore & generate workbench (X3/X4).
 *
 * Left: target (an environment with start path + test account, or a one-off
 * URL), browser backend, script preferences and generation sources (the same
 * source system as test design). Right: the live run — a step list of every
 * browser action with the page right after it, the agent's narrative, the
 * exploration record and streamed scripts — and the persisted exploration
 * history. Generated scripts land in the script library (`/automation/scripts`)
 * tagged with the environment, so they can be run and organised immediately.
 * Long tasks are registry-owned: re-attach later via ``?task=<id>&kind=...``.
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, CheckCircle2, ListChecks, Loader2, MousePointerClick, Square, XCircle } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, InlineAlert, StatusChip } from "@/shared/ui";
import { browserStorage } from "@/shared/storage";
import { DEFAULT_FORM_CONFIG, buildSources, type TestcaseFormConfig } from "@/components/testcase/TestcaseConfigPanel";
import type { GenerationSource } from "@/lib/testcase-types";
import {
  attachWebautoTask,
  cancelWebautoTask,
  getWebautoEnvironment,
  listExplorationRuns,
  startWebautoExplore,
  startWebautoGenerate,
  type LiveStep,
  type WebautoEvent,
  type WebautoHandle,
  type WebautoStage,
} from "@/lib/webauto-api";
import type { ExplorationRecord, ExplorationRun, StreamedScript, WebautoEnvironment } from "@/lib/webauto-types";
import { EnvBanner } from "@/components/webauto/EnvBanner";
import { BrowserConnectionPanel } from "@/components/webauto/BrowserConnectionPanel";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import { DEFAULT_WEBAUTO_FORM, WebautoConfigPanel, type WebautoFormState } from "@/components/webauto/ConfigPanel";
import { ExplorationRunList, ExplorationView } from "@/components/webauto/ExplorationView";
import { AutomationShell, useApps } from "@/components/webauto/ops/shared";
import { useCapabilityAccess } from "@/components/access/CapabilityAccessContext";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";

const STAGES: Array<{ key: WebautoStage; labelKey: string; fallback: string }> = [
  { key: "exploring", labelKey: "webauto.stage.exploring", fallback: "Exploring pages" },
  { key: "planning", labelKey: "webauto.stage.planning", fallback: "Planning scripts" },
  { key: "generating", labelKey: "webauto.stage.generating", fallback: "Generating scripts" },
  { key: "self_testing", labelKey: "webauto.stage.selfTesting", fallback: "Self-testing scripts" },
];

type RunState = "idle" | "running" | "done" | "error";
type Tab = "run" | "browser";

const FORM_STORAGE_KEY = "webauto.form.v2";

function describeStep(tt: WaT, step: LiveStep): string {
  const a = step.args;
  const target = String(a.selector ?? a.url ?? a.text ?? "");
  switch (step.tool) {
    case "browser_navigate":
      return tt("wa.step.navigate", "Open {{t}}", "打开 {{t}}", { t: target });
    case "browser_click":
      return tt("wa.step.click", "Click {{t}}", "点击 {{t}}", { t: target });
    case "browser_fill":
    case "browser_type":
      return tt("wa.step.fill", "Fill {{t}}", "填写 {{t}}", { t: target });
    case "browser_select":
      return tt("wa.step.select", "Select in {{t}}", "选择 {{t}}", { t: target });
    case "browser_observe":
    case "browser_snapshot":
      return tt("wa.step.observe", "Read the page", "读取页面");
    case "browser_wait":
    case "browser_wait_for":
      return tt("wa.step.wait", "Wait for {{t}}", "等待 {{t}}", { t: target });
    case "browser_back":
      return tt("wa.step.back", "Go back", "后退");
    case "browser_screenshot":
      return tt("wa.step.screenshot", "Take a screenshot", "截图");
    default:
      return `${step.tool} ${target}`.trim();
  }
}

/** Live step list + "page right now" preview (X3). */
function LiveSteps({ steps, running }: { steps: LiveStep[]; running: boolean }) {
  const { tt } = useWaT();
  const [pinned, setPinned] = useState<number | null>(null);
  const listRef = useRef<HTMLOListElement | null>(null);
  useEffect(() => {
    if (pinned == null && listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [steps.length, pinned]);
  if (!steps.length) return null;
  const withFrame = steps.map((s, i) => ({ s, i })).filter(({ s }) => s.frameUrl);
  const shown = pinned != null ? steps[pinned] : withFrame.at(-1)?.s;
  return (
    <section className="grid gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div>
        <h3 className="mb-1.5 flex items-center gap-1.5 text-sm font-medium">
          <MousePointerClick className="h-4 w-4" />
          {tt("wa.wb.steps", "Browser steps ({{n}})", "浏览器操作（{{n}}）", { n: steps.length })}
        </h3>
        <ol ref={listRef} className="max-h-80 overflow-y-auto rounded-lg border border-border text-xs">
          {steps.map((step, i) => (
            <li key={i}>
              <button
                type="button"
                onClick={() => setPinned(pinned === i ? null : i)}
                className={cn("flex w-full items-start gap-2 border-b border-border px-2.5 py-1.5 text-left last:border-b-0", pinned === i ? "bg-primary/10" : "hover:bg-muted/40")}
              >
                <span className="w-5 shrink-0 text-right tabular-nums text-muted-foreground">{i + 1}</span>
                {step.result === undefined ? (
                  <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
                ) : step.ok === false ? (
                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-500" />
                ) : (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                )}
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{describeStep(tt, step)}</span>
                  {step.ok === false && step.result && <span className="block truncate text-red-600/90">{step.result.slice(0, 160)}</span>}
                </span>
              </button>
            </li>
          ))}
        </ol>
      </div>
      <div>
        <h3 className="mb-1.5 flex items-center justify-between text-sm font-medium">
          <span>{pinned != null ? tt("wa.wb.frameAt", "After step {{n}}", "第 {{n}} 步之后", { n: pinned + 1 }) : tt("wa.wb.live", "Live page", "实时页面")}</span>
          {running && pinned == null && <span className="flex items-center gap-1 text-xs font-normal text-primary"><span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary" />LIVE</span>}
        </h3>
        <div className="flex min-h-48 items-center justify-center overflow-hidden rounded-lg border border-border bg-muted/30">
          {shown?.frameUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={shown.frameUrl} alt={describeStep(tt, shown)} className="max-h-80 w-full object-contain object-top" />
          ) : (
            <p className="p-6 text-center text-xs text-muted-foreground">
              {tt("wa.wb.noFrame", "Page previews appear here when exploring with the headless browser.", "使用无头浏览器探索时，这里会显示页面预览。")}
            </p>
          )}
        </div>
        {shown?.url && <p className="mt-1 truncate font-mono text-[11px] text-muted-foreground">{shown.url}</p>}
      </div>
    </section>
  );
}

export default function AutomationPage() {
  const { t } = useTranslation();
  const { tt } = useWaT();
  const searchParams = useSearchParams();
  const attachTaskId = searchParams.get("task") || "";
  const attachKind = searchParams.get("kind") || "";
  const presetPoints = searchParams.get("points") || "";
  const presetUrl = searchParams.get("url") || "";
  const presetEnv = Number(searchParams.get("env") || 0) || null;

  const { envs } = useApps();
  const { has, loading: accessLoading } = useCapabilityAccess();
  const noLlm = !accessLoading && !has("llm");
  const [form, setForm] = useState<WebautoFormState>(() => ({
    ...DEFAULT_WEBAUTO_FORM,
    targetMode: presetUrl ? "url" : "env",
    targetUrl: presetUrl,
    envId: presetEnv,
  }));
  const [sourceConfig, setSourceConfig] = useState<TestcaseFormConfig>(DEFAULT_FORM_CONFIG);
  const [environment, setEnvironment] = useState<WebautoEnvironment | null>(null);

  const [runState, setRunState] = useState<RunState>("idle");
  const [activeStage, setActiveStage] = useState<WebautoStage>("");
  const [doneStages, setDoneStages] = useState<Set<WebautoStage>>(new Set());
  const [notices, setNotices] = useState<string[]>([]);
  const [narrative, setNarrative] = useState("");
  const [error, setError] = useState("");
  const [taskId, setTaskId] = useState("");
  const [steps, setSteps] = useState<LiveStep[]>([]);
  const [generatedFrom, setGeneratedFrom] = useState("");
  const [generatedCount, setGeneratedCount] = useState(0);
  const [rejectedScripts, setRejectedScripts] = useState<
    NonNullable<WebautoEvent["rejected"]>
  >([]);

  const [activeRunId, setActiveRunId] = useState("");
  const [record, setRecord] = useState<ExplorationRecord | null>(null);
  const [recordSummary, setRecordSummary] = useState("");
  const [runs, setRuns] = useState<ExplorationRun[]>([]);
  const [streamedScripts, setStreamedScripts] = useState<StreamedScript[]>([]);
  const [tab, setTab] = useState<Tab>("run");

  const handleRef = useRef<WebautoHandle | null>(null);
  const pointIds = presetPoints
    .split(",")
    .map((raw) => Number(raw.trim()))
    .filter((n) => Number.isFinite(n) && n > 0);

  // Persist the form so a page refresh mid-setup doesn't lose it.
  useEffect(() => {
    const saved = browserStorage.readRaw("local", FORM_STORAGE_KEY);
    if (saved && !presetUrl && !presetEnv) {
      try {
        const parsed = JSON.parse(saved) as { form?: WebautoFormState };
        if (parsed.form) setForm((prev) => ({ ...prev, ...parsed.form }));
      } catch {
        /* ignore corrupt storage */
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    browserStorage.writeRaw("local", FORM_STORAGE_KEY, JSON.stringify({ form }));
  }, [form]);
  // Fall back to the first environment once they load (env mode, none chosen).
  useEffect(() => {
    if (form.targetMode === "env" && envs.length && !envs.some((e) => e.id === form.envId)) {
      const preferred = envs.find((e) => e.is_default) ?? envs[0];
      setForm((prev) => ({ ...prev, envId: preferred.id, credentialId: null }));
    }
  }, [envs, form.targetMode, form.envId]);

  const refreshRuns = useCallback(async () => {
    try {
      setRuns(await listExplorationRuns(10));
    } catch {
      /* keep the stale list */
    }
  }, []);

  useEffect(() => {
    getWebautoEnvironment()
      .then(setEnvironment)
      .catch(() => setEnvironment(null));
    refreshRuns();
  }, [refreshRuns]);

  // ------------------------------------------------------------------
  // WS wiring
  // ------------------------------------------------------------------
  const handlers = () => ({
    onTaskId: (id: string) => setTaskId(id),
    onStage: (stage: WebautoStage, state: "start" | "end") => {
      if (state === "start") setActiveStage(stage);
      else {
        setActiveStage("");
        setDoneStages((prev) => new Set(prev).add(stage));
      }
    },
    onNotice: (message: string) =>
      setNotices((prev) => (prev[prev.length - 1] === message ? prev : [...prev.slice(-19), message])),
    onContent: (chunk: string) => setNarrative((prev) => prev + chunk),
    onToolCall: (tool: string, args: Record<string, unknown>) => {
      if (!tool.startsWith("browser_")) return;
      setSteps((prev) => [...prev, { tool, args, at: Date.now() }]);
    },
    onToolResult: (tool: string, result: string, meta: NonNullable<WebautoEvent["metadata"]>) => {
      if (!tool.startsWith("browser_")) return;
      setSteps((prev) => {
        const idx = [...prev].reverse().findIndex((s) => s.tool === tool && s.result === undefined);
        if (idx < 0) return prev;
        const at = prev.length - 1 - idx;
        const next = [...prev];
        next[at] = {
          ...next[at],
          result,
          ok: meta.ok ?? !result.startsWith("ERROR"),
          url: meta.url,
          frameUrl: meta.frame && meta.frame_run ? `/api/webauto/runs/${encodeURIComponent(meta.frame_run)}/shots/${encodeURIComponent(meta.frame)}` : undefined,
        };
        return next;
      });
    },
    onExploration: (rec: ExplorationRecord, summary: string) => {
      setRecord(rec);
      setRecordSummary(summary);
    },
    onScript: (script: StreamedScript) => setStreamedScripts((prev) => [...prev, script]),
    onExplored: (event: WebautoEvent) => {
      if (event.run_id) setActiveRunId(event.run_id);
      refreshRuns();
    },
    onGenerated: (event: WebautoEvent) => {
      setGeneratedFrom(event.exploration_run_id || event.run_id || "");
      setGeneratedCount(event.count ?? event.scripts?.length ?? 0);
      setRejectedScripts(event.rejected ?? []);
      // The live list was emitted before the self-test ran; show only what
      // actually cleared the delivery gate.
      if (event.scripts) {
        setStreamedScripts(
          event.scripts.map((script) => ({
            script_key: `script-${script.id}`,
            title: script.title,
            module: script.module,
            target_url: script.target_url,
            language: script.language,
            content: script.content,
            notes: script.notes,
            point_ids: script.point_ids,
            case_ids: script.case_ids,
            metadata: { self_test_status: script.self_test_status },
          })),
        );
      }
    },
    onComplete: () => {
      setRunState("done");
      refreshRuns();
    },
    onError: (message: string) => {
      setRunState("error");
      setError(message || t("webauto.runFailed", { defaultValue: "Task failed." }));
      refreshRuns();
    },
  });

  const beginRun = () => {
    handleRef.current?.close();
    setRunState("running");
    setActiveStage("");
    setDoneStages(new Set());
    setNotices([]);
    setNarrative("");
    setError("");
    setSteps([]);
    setStreamedScripts([]);
    setGeneratedFrom("");
    setGeneratedCount(0);
    setRejectedScripts([]);
    setTab("run");
  };

  const sources = (): GenerationSource[] => {
    const built = buildSources(sourceConfig);
    if (sourceConfig.objective.trim()) {
      built.unshift({ kind: "natural_language", payload: sourceConfig.objective.trim() });
    }
    return built;
  };

  const target = () => {
    if (form.targetMode === "env" && form.envId) {
      const env = envs.find((e) => e.id === form.envId);
      const path = form.startPath.trim();
      return {
        target_url: env ? env.base_url + (path ? `/${path.replace(/^\/+/, "")}` : "/") : "",
        env_id: form.envId,
        credential_id: form.credentialId ?? undefined,
        start_path: path,
      };
    }
    return { target_url: form.targetUrl.trim() };
  };

  const startExplore = () => {
    beginRun();
    handleRef.current = startWebautoExplore(
      { ...target(), backend: form.backend, objective: sourceConfig.objective.trim(), sources: sources() },
      handlers(),
    );
  };

  const startGenerate = (explorationRunId?: string) => {
    beginRun();
    if (explorationRunId) setActiveRunId(explorationRunId);
    const request: Parameters<typeof startWebautoGenerate>[0] = {
      backend: form.backend,
      objective: sourceConfig.objective.trim(),
      sources: sources(),
      script_language: form.scriptLanguage,
      num_scripts: form.numScripts,
    };
    const tgt = target();
    if (explorationRunId) {
      request.exploration_run_id = explorationRunId;
      if (form.targetMode === "env" && tgt.env_id) Object.assign(request, { env_id: tgt.env_id, credential_id: tgt.credential_id });
      else if (tgt.target_url) request.target_url = tgt.target_url;
    } else {
      Object.assign(request, tgt);
      if (pointIds.length > 0) request.point_ids = pointIds;
    }
    handleRef.current = startWebautoGenerate(request, handlers());
  };

  const stopRun = () => {
    handleRef.current?.close();
    if (taskId) cancelWebautoTask(taskId).catch(() => undefined);
    setRunState("idle");
    setActiveStage("");
  };

  // Attach mode: ?task=<id>&kind=webauto_explore|webauto_generate
  const attachOnce = useRef(false);
  useEffect(() => {
    if (!attachTaskId || attachOnce.current) return;
    if (attachKind !== "webauto_explore" && attachKind !== "webauto_generate") return;
    attachOnce.current = true;
    beginRun();
    handleRef.current = attachWebautoTask(attachTaskId, attachKind, handlers());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attachTaskId, attachKind]);

  useEffect(() => () => handleRef.current?.close(), []);

  const selectRun = (run: ExplorationRun) => {
    setActiveRunId(run.id);
    setRecord(run.exploration);
    setRecordSummary(run.summary_text);
    setTab("run");
  };

  const running = runState === "running";
  const idle = runState === "idle" && !record && steps.length === 0;

  return (
    <AutomationShell
      fullHeight
      title={tt("wa.wb.title", "Explore & generate", "探索生成")}
      subtitle={t("webauto.subtitle", {
        defaultValue:
          "Explore a live web app in a real browser, then generate deterministic Playwright scripts — grounded in the same sources as test design.",
      })}
    >
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        <div className="shrink-0 space-y-3">
          {noLlm && (
            <InlineAlert tone="warning" title={tt("wa.wb.noLlmTitle", "No AI model available", "没有可用的 AI 模型")}>
              {tt("wa.wb.noLlm", "Exploration and script generation need an LLM model. Ask an administrator to configure one (Settings → Catalog) or grant you access. Scripts, suites and runs work without it.", "探索与脚本生成需要大模型。请联系管理员在「设置 → 模型目录」中配置或为你授权。脚本库、套件与执行不受影响。")}
            </InlineAlert>
          )}
          <EnvBanner environment={environment} onEnvironmentChange={setEnvironment} />
          {pointIds.length > 0 && (
            <InlineAlert tone="info">
              {t("webauto.fromPoints", {
                defaultValue: "Generating from {{count}} reviewed test points. Set the target URL, then start generation.",
                count: pointIds.length,
              })}
            </InlineAlert>
          )}
        </div>

        <div className="grid min-h-0 flex-1 gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          {/* Left: configuration */}
          <div className="min-h-0 overflow-y-auto rounded-xl border border-border p-4">
            <WebautoConfigPanel
              form={form}
              onFormChange={setForm}
              sourceConfig={sourceConfig}
              onSourceConfigChange={setSourceConfig}
              running={running}
              onExplore={startExplore}
              onGenerate={() => startGenerate()}
              browserEnv={environment}
              onOpenConnection={() => setTab("browser")}
              envs={envs}
            />
            {running && (
              <Button className="mt-3 w-full" variant="secondary" icon={<Square className="h-4 w-4" />} onClick={stopRun}>
                {t("webauto.stop", { defaultValue: "Stop (task continues server-side)" })}
              </Button>
            )}
          </div>

          {/* Right: live run + history */}
          <div className="flex min-h-0 flex-col gap-3 overflow-hidden">
            <div className="flex shrink-0 items-center gap-1 border-b border-border">
              {(
                [
                  { key: "run", label: t("webauto.tab.run", { defaultValue: "Run" }) },
                  { key: "browser", label: t("webauto.tab.browser", { defaultValue: "Browser Connection" }) },
                ] as Array<{ key: Tab; label: string }>
              ).map((item) => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setTab(item.key)}
                  className={cn(
                    "-mb-px border-b-2 px-3 py-2 text-sm",
                    tab === item.key ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
              {tab === "run" && (
                <div className="space-y-4">
                  {idle && (
                    <div className="rounded-xl border border-dashed border-border p-6 text-sm text-muted-foreground">
                      <p className="font-medium text-foreground">{tt("wa.wb.howTitle", "How it works", "使用说明")}</p>
                      <ol className="mt-2 list-decimal space-y-1 pl-5">
                        <li>{tt("wa.wb.how1", "Pick an environment (the agent logs in with its test account) and describe what to cover.", "选择环境（智能体会用其测试账号自动登录），并描述要覆盖的功能。")}</li>
                        <li>{tt("wa.wb.how2", "Explore: watch every browser step live. The record is saved and reusable.", "探索：实时查看每一步浏览器操作，探索记录会保存并可复用。")}</li>
                        <li>{tt("wa.wb.how3", "Generate: scripts land in the library linked to the environment — run them right away.", "生成：脚本进入脚本库并关联该环境，可立即执行。")}</li>
                      </ol>
                    </div>
                  )}

                  {(running || doneStages.size > 0) && (
                    <div className="flex flex-wrap items-center gap-2">
                      {STAGES.map((stage) => {
                        const done = doneStages.has(stage.key);
                        const active = activeStage === stage.key;
                        if (!done && !active) return null;
                        return (
                          <StatusChip key={stage.key} tone={active ? "info" : "success"}>
                            {active && <Loader2 className="mr-1 inline h-3 w-3 animate-spin" />}
                            {t(stage.labelKey, { defaultValue: stage.fallback })}
                          </StatusChip>
                        );
                      })}
                      {runState === "done" && <StatusChip tone="success">{t("webauto.done", { defaultValue: "Done" })}</StatusChip>}
                      {runState === "error" && <StatusChip tone="danger">{t("webauto.failed", { defaultValue: "Failed" })}</StatusChip>}
                    </div>
                  )}

                  {error && <InlineAlert tone="danger">{error}</InlineAlert>}

                  {generatedCount > 0 && runState === "done" && (
                    <InlineAlert
                      tone="success"
                      action={
                        <Link href={`/automation/scripts${generatedFrom ? `?run=${encodeURIComponent(generatedFrom)}` : ""}`} className="flex items-center gap-1 text-sm font-medium underline">
                          {tt("wa.wb.viewScripts", "Open in library", "在脚本库中查看")}
                          <ArrowRight className="h-3.5 w-3.5" />
                        </Link>
                      }
                    >
                      {tt("wa.wb.generated", "{{n}} script(s) passed self-test and were delivered.", "已交付 {{n}} 个通过自测的脚本。", { n: generatedCount })}
                    </InlineAlert>
                  )}

                  {runState === "done" && rejectedScripts.length > 0 && (
                    <InlineAlert tone="warning">
                      <div>
                        {tt(
                          "wa.wb.selfTestRejected",
                          "{{n}} script(s) did not pass the self-test and were not delivered (kept in the library, flagged).",
                          "{{n}} 个脚本未通过自测，未交付（保留在脚本库并标红）。",
                          { n: rejectedScripts.length },
                        )}
                      </div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs">
                        {rejectedScripts.slice(0, 8).map((item) => (
                          <li key={item.id}>
                            <span className="font-medium">{item.title}</span>
                            {" — "}
                            {item.self_test_status === "skipped"
                              ? tt("wa.wb.selfTestSkipped", "Not self-tested", "未自测")
                              : item.self_test_note ||
                                tt("wa.wb.selfTestFailed", "Self-test failed", "自测未通过")}
                          </li>
                        ))}
                      </ul>
                    </InlineAlert>
                  )}

                  <LiveSteps steps={steps} running={running} />

                  {notices.length > 0 && (
                    <ul className="space-y-0.5 text-xs text-muted-foreground">
                      {notices.map((notice, index) => (
                        <li key={index}>· {notice}</li>
                      ))}
                    </ul>
                  )}
                  {narrative && (
                    <div className="max-h-72 overflow-y-auto rounded-lg border border-border bg-muted/20 p-3">
                      <RichMarkdownRenderer content={narrative} variant="compact" />
                    </div>
                  )}

                  {streamedScripts.length > 0 && (
                    <section>
                      <h3 className="mb-2 flex items-center gap-1.5 text-sm font-medium">
                        <ListChecks className="h-4 w-4" />
                        {t("webauto.streamedScripts", { defaultValue: "Generated scripts ({{count}})", count: streamedScripts.length })}
                      </h3>
                      <ul className="space-y-1 text-sm">
                        {streamedScripts.map((script) => (
                          <li key={script.script_key} className="rounded-lg border border-border px-3 py-1.5">
                            <span className="font-medium">{script.title}</span> <code className="text-xs text-muted-foreground">{script.language}</code>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {record && <ExplorationView record={record} runId={activeRunId || taskId} summary={recordSummary} />}

                  <ExplorationRunList
                    runs={runs}
                    activeRunId={activeRunId}
                    onSelect={selectRun}
                    onGenerate={(run) => startGenerate(run.id)}
                    generating={running}
                  />
                </div>
              )}

              {tab === "browser" && <BrowserConnectionPanel />}
            </div>
          </div>
        </div>
      </div>
    </AutomationShell>
  );
}
