"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  ClipboardCheck,
  ClipboardCopy,
  FlaskConical,
  Layers,
  ListChecks,
  Loader2,
  Play,
  RotateCcw,
  Square,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, Dialog, InlineAlert, StatusChip } from "@/shared/ui";
import { browserStorage } from "@/shared/storage";
import {
  attachTestcaseTask,
  cancelTestcaseTask,
  startTestcaseAnalysis,
  startTestcaseGeneration,
  type GenerationEvent,
  type GenerationHandle,
  type GenerationStage,
} from "@/lib/testcase-api";
import type {
  GenerationSourceRef,
  StreamedScenario,
  TestCase,
  TestPoint,
} from "@/lib/testcase-types";
import { TestcaseCard } from "@/components/testcase/TestcaseCard";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import {
  buildSources,
  DEFAULT_FORM_CONFIG,
  TestcaseConfigPanel,
  type TestcaseFormConfig,
} from "@/components/testcase/TestcaseConfigPanel";

const ANALYSIS_STAGES: Array<{ key: GenerationStage; labelKey: string; fallback: string }> = [
  { key: "exploring", labelKey: "testcase.stage.exploring", fallback: "Researching" },
  { key: "modeling", labelKey: "testcase.stage.modeling", fallback: "Scenario modeling" },
  { key: "extracting", labelKey: "testcase.stage.extracting", fallback: "Extracting test points" },
];

const GENERATION_STAGES: Array<{ key: GenerationStage; labelKey: string; fallback: string }> = [
  ...ANALYSIS_STAGES,
  { key: "generating", labelKey: "testcase.stage.generating", fallback: "Generating cases" },
];

type RunState = "idle" | "running" | "done" | "error";

const STORAGE_KEY = "testcase.designForm.v1";

/**
 * `/test-design` — the guided test-case generation workbench.
 *
 * Left: generation brief (objective, sources, type mix, count) plus the
 * generation-mode selector. Right: the live run — review mode streams the
 * scenario tree and extracted test points (then hands off to the review
 * workbench); direct mode streams case cards end to end.
 */
export default function TestDesignPage() {
  const { t } = useTranslation();
  const searchParams = useSearchParams();
  const attachTaskId = searchParams.get("task") || "";
  const [config, setConfig] = useState<TestcaseFormConfig>(DEFAULT_FORM_CONFIG);
  // Attached tasks drive their own stage order — an analyze task attaches
  // with kind "analyze" regardless of the form's current mode.
  const [attachedKind, setAttachedKind] = useState<"" | "analyze" | "generate" | "expert_review">("");
  const [runState, setRunState] = useState<RunState>("idle");
  const [activeStage, setActiveStage] = useState<GenerationStage>("");
  const [doneStages, setDoneStages] = useState<Set<GenerationStage>>(new Set());
  const [preface, setPreface] = useState("");
  const [cases, setCases] = useState<TestCase[]>([]);
  const [streamedPoints, setStreamedPoints] = useState<TestPoint[]>([]);
  const [scenarios, setScenarios] = useState<StreamedScenario[]>([]);
  // Which stage's content the right pane shows. "" = follow the live stage;
  // a manual stepper click pins the view until "back to live" or a new run.
  const [viewStage, setViewStage] = useState<GenerationStage | "">("");
  const manualViewRef = useRef(false);
  const [analysisBatchId, setAnalysisBatchId] = useState("");
  const [notices, setNotices] = useState<string[]>([]);
  const [sources, setSources] = useState<GenerationSourceRef[]>([]);
  const [summary, setSummary] = useState<GenerationEvent | null>(null);
  const [error, setError] = useState("");
  const [currentTaskId, setCurrentTaskId] = useState("");
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const [stageDurations, setStageDurations] = useState<Record<string, number>>({});
  const stageStartRef = useRef<Record<string, number>>({});
  const [elapsedTick, setElapsedTick] = useState(0);
  const handleRef = useRef<GenerationHandle | null>(null);
  const localTaskIdRef = useRef<string | null>(null);
  const resultsEndRef = useRef<HTMLDivElement | null>(null);

  const running = runState === "running";
  const reviewMode = attachedKind ? attachedKind === "analyze" : config.mode === "review";
  const stageOrder = reviewMode ? ANALYSIS_STAGES : GENERATION_STAGES;
  const itemCount = reviewMode ? streamedPoints.length : cases.length;
  const lastDoneStage = useMemo(() => {
    for (let i = stageOrder.length - 1; i >= 0; i--) {
      if (doneStages.has(stageOrder[i].key)) return stageOrder[i].key;
    }
    return "";
  }, [stageOrder, doneStages]);
  // The stage whose content the pane shows: a pinned click wins, then the
  // live stage, then (between/after stages) the most recent finished one.
  const resolvedStage: GenerationStage | "" = viewStage || activeStage || lastDoneStage;
  const sourceCount = useMemo(() => buildSources(config).length, [config]);
  const canStart = useMemo(
    () =>
      !running &&
      (config.objective.trim() !== "" || sourceCount > 0) &&
      config.caseTypes.length > 0,
    [config, running, sourceCount],
  );

  // One-time onboarding for the two-mode flow.
  useEffect(() => {
    if (browserStorage.readRaw("local", "testcase.onboarded.v1")) return;
    setShowOnboarding(true);
  }, []);

  // Persist the form state so a revisit restores the last brief. Mode /
  // counts / type mix live in local storage; the heavy pasted texts live in
  // session storage (per tab, cleared on close) via the same boundary.
  // Goes through the shared storage boundary (architecture contract).
  useEffect(() => {
    try {
      const raw = browserStorage.readRaw("local", STORAGE_KEY);
      if (!raw) return;
      const saved = JSON.parse(raw) as Partial<TestcaseFormConfig>;
      setConfig((cur) => ({
        ...cur,
        mode: saved.mode === "direct" ? "direct" : cur.mode,
        countAuto: saved.countAuto ?? cur.countAuto,
        count: typeof saved.count === "number" ? saved.count : cur.count,
        caseTypes: Array.isArray(saved.caseTypes) && saved.caseTypes.length
          ? (saved.caseTypes as TestcaseFormConfig["caseTypes"])
          : cur.caseTypes,
        priority: (saved.priority as TestcaseFormConfig["priority"]) ?? cur.priority,
        kbNames: Array.isArray(saved.kbNames) ? saved.kbNames : cur.kbNames,
        wikiSpaceIds: Array.isArray(saved.wikiSpaceIds) ? saved.wikiSpaceIds : cur.wikiSpaceIds,
      }));
      const sessionRaw = browserStorage.readRaw("session", "testcase.designTexts.v1");
      if (sessionRaw) {
        const texts = JSON.parse(sessionRaw) as Partial<TestcaseFormConfig>;
        setConfig((cur) => ({
          ...cur,
          objective: typeof texts.objective === "string" ? texts.objective : cur.objective,
          requirementText:
            typeof texts.requirementText === "string" ? texts.requirementText : cur.requirementText,
          openapiText: typeof texts.openapiText === "string" ? texts.openapiText : cur.openapiText,
          existingCasesText:
            typeof texts.existingCasesText === "string"
              ? texts.existingCasesText
              : cur.existingCasesText,
        }));
      }
    } catch {
      /* malformed cache — ignore */
    }
  }, []);

  useEffect(() => {
    try {
      browserStorage.writeRaw(
        "local",
        STORAGE_KEY,
        JSON.stringify({
          mode: config.mode,
          countAuto: config.countAuto,
          count: config.count,
          caseTypes: config.caseTypes,
          priority: config.priority,
          kbNames: config.kbNames,
          wikiSpaceIds: config.wikiSpaceIds,
        }),
      );
      browserStorage.writeRaw(
        "session",
        "testcase.designTexts.v1",
        JSON.stringify({
          objective: config.objective,
          requirementText: config.requirementText,
          openapiText: config.openapiText,
          existingCasesText: config.existingCasesText,
        }),
      );
    } catch {
      /* storage full / unavailable — ignore */
    }
  }, [config]);

  useEffect(() => {
    // Keep the newest card in view while a run streams in.
    resultsEndRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [cases.length, streamedPoints.length]);

  useEffect(
    () => () => {
      handleRef.current?.close();
    },
    [],
  );

  // Tick once a second while running so the elapsed readout updates.
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setElapsedTick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [running]);

  const stop = useCallback(() => {
    // Real server-side cancellation (registry task aborts at its next
    // await); falling back to a client-side detach when no id is known yet.
    if (currentTaskId) {
      void cancelTestcaseTask(currentTaskId).catch(() => {});
    }
    handleRef.current?.close();
    handleRef.current = null;
    setRunState(itemCount > 0 ? "done" : "idle");
  }, [itemCount, currentTaskId]);

  const sharedHandlers = {
    onTaskId: (taskId: string) => {
      setCurrentTaskId(taskId);
      localTaskIdRef.current = taskId;
      // Persist the run in the URL — a refresh or revisit re-attaches.
      try {
        window.history.replaceState(null, "", `?task=${taskId}`);
      } catch {
        /* history unavailable */
      }
    },
    onCancelled: () => {
      setRunState("done");
      setActiveStage("");
      setNotices((prev) => [
        ...prev.slice(-19),
        t("testcase.taskCancelled", { defaultValue: "Task cancelled" }),
      ]);
    },
    onStage: (stage: GenerationStage, state: "start" | "end") => {
      if (state === "start") {
        setActiveStage(stage);
        stageStartRef.current[stage] = Date.now();
        // Follow the run forward — unless the user pinned a stage by hand.
        if (!manualViewRef.current) setViewStage(stage);
      } else {
        setDoneStages((prev) => new Set(prev).add(stage));
        setActiveStage((current) => (current === stage ? "" : current));
        const startedAt = stageStartRef.current[stage];
        if (startedAt) {
          setStageDurations((prev) => ({
            ...prev,
            [stage]: Math.round((Date.now() - startedAt) / 1000),
          }));
        }
      }
    },
    onPreface: (chunk: string) => setPreface((prev) => prev + chunk),
    onNotice: (message: string) => setNotices((prev) => [...prev.slice(-19), message]),
    onSources: (incoming: GenerationSourceRef[]) =>
      setSources((prev) => {
        // Merge + de-dupe on the stable identity of a reference.
        const seen = new Set(
          prev.map((ref) => `${ref.type ?? ""}:${ref.title ?? ""}:${ref.page ?? ""}`),
        );
        const merged = [...prev];
        for (const ref of incoming) {
          const key = `${ref.type ?? ""}:${ref.title ?? ""}:${ref.page ?? ""}`;
          if (seen.has(key)) continue;
          seen.add(key);
          merged.push(ref);
        }
        return merged;
      }),
    onError: (message: string) => {
      if (message === "cancelled") return; // onCancelled already handled it
      setError(message);
      setRunState("error");
      setActiveStage("");
    },
  };

  // Terminal frames can outrun the final stage_end while the socket drains;
  // never leave the stepper spinning on a finished run.
  const markRunComplete = useCallback(() => {
    setRunState("done");
    setActiveStage("");
    setDoneStages(new Set(stageOrder.map((s) => s.key)));
  }, [stageOrder]);

  // Re-attach to a registry task (?task=<id>): the bus history replays, so
  // the run state rebuilds from the streamed frames. Runs once per task id.
  // A locally started run writes its own id into the URL — that param must
  // NOT trigger a second subscription to the same task, or every streamed
  // chunk renders twice.
  const attachedOnceRef = useRef("");
  useEffect(() => {
    if (!attachTaskId || attachedOnceRef.current === attachTaskId) return;
    if (attachTaskId === localTaskIdRef.current) return;
    attachedOnceRef.current = attachTaskId;
    handleRef.current?.close();
    setRunState("running");
    setActiveStage("");
    setDoneStages(new Set());
    setPreface("");
    setCases([]);
    setStreamedPoints([]);
    setScenarios([]);
    setViewStage("");
    manualViewRef.current = false;
    setAnalysisBatchId("");
    setNotices([]);
    setSources([]);
    setSummary(null);
    setError("");
    handleRef.current = attachTestcaseTask(attachTaskId, {
      ...sharedHandlers,
      onTaskId: (id, kind) => {
        setCurrentTaskId(id);
        setAttachedKind(kind || "");
      },
      onScenarioMap: (scenarios) => setScenarios(scenarios),
      onTestPoint: (point) => setStreamedPoints((prev) => [...prev, point]),
      onCase: (testCase) =>
        setCases((prev) => [...prev, { ...testCase, status: "draft" }]),
      onAnalysisSummary: (event) => {
        setSummary(event);
        if (event.analysis_batch_id) setAnalysisBatchId(event.analysis_batch_id);
      },
      onBatchSummary: (event) => setSummary(event),
      onComplete: markRunComplete,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attachTaskId]);

  const start = useCallback(() => {
    handleRef.current?.close();
    setRunState("running");
    setActiveStage("");
    setDoneStages(new Set());
    setPreface("");
    setCases([]);
    setStreamedPoints([]);
    setScenarios([]);
    setViewStage("");
    manualViewRef.current = false;
    setAnalysisBatchId("");
    setNotices([]);
    setSources([]);
    setSummary(null);
    setError("");
    setStageDurations({});
    stageStartRef.current = {};

    if (config.mode === "review") {
      handleRef.current = startTestcaseAnalysis(
        {
          objective: config.objective.trim(),
          sources: buildSources(config),
          count: config.countAuto ? 0 : config.count,
          case_types: config.caseTypes,
          priority: config.priority,
        },
        {
          ...sharedHandlers,
          onScenarioMap: (scenarios) => setScenarios(scenarios),
          onTestPoint: (point) => setStreamedPoints((prev) => [...prev, point]),
          onAnalysisSummary: (event) => {
            setSummary(event);
            if (event.analysis_batch_id) setAnalysisBatchId(event.analysis_batch_id);
          },
          onComplete: markRunComplete,
        },
      );
      return;
    }

    handleRef.current = startTestcaseGeneration(
      {
        objective: config.objective.trim(),
        sources: buildSources(config),
        count: config.countAuto ? 0 : config.count,
        case_types: config.caseTypes,
        per_type_counts: Object.fromEntries(
          Object.entries(config.perTypeCounts).filter(
            (entry): entry is [string, number] => typeof entry[1] === "number",
          ),
        ),
        priority: config.priority,
      },
      {
        ...sharedHandlers,
        // Direct mode runs the analysis stages inline — capture their
        // frames too so the exploring / modeling / extracting stage views
        // have content, not just the final case stream.
        onScenarioMap: (scenarios) => setScenarios(scenarios),
        onTestPoint: (point) => setStreamedPoints((prev) => [...prev, point]),
        onCase: (testCase) =>
          setCases((prev) => [...prev, { ...testCase, status: "draft" }]),
        onBatchSummary: (event) => setSummary(event),
        onComplete: markRunComplete,
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config]);

  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <header className="flex items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <FlaskConical className="h-5 w-5" aria-hidden />
        </span>
        <div>
          <h1 className="text-lg font-semibold text-foreground">
            {t("testcase.designTitle", { defaultValue: "Test Design Workbench" })}
          </h1>
          <p className="text-xs text-muted-foreground">
            {t("testcase.designSubtitle", {
              defaultValue: "Describe your test objective; the AI researches the material and generates structured test cases.",
            })}
          </p>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(320px,400px)_1fr]">
        {/* Left: generation brief */}
        <aside className="min-h-0 overflow-y-auto rounded-2xl border border-border bg-card p-4">
          <TestcaseConfigPanel value={config} onChange={setConfig} disabled={running} />
          {sourceCount > 0 && (
            <p className="mt-3 text-xs text-muted-foreground">
              {t("testcase.sourcesSelected", {
                defaultValue: "{{count}} generation sources selected",
                count: sourceCount,
              })}
            </p>
          )}
          <div className="mt-3 flex items-center gap-2">
            {running ? (
              <Button
                variant="secondary"
                icon={<Square className="h-4 w-4" />}
                onClick={() => setConfirmingCancel(true)}
              >
                {t("testcase.cancelTask", { defaultValue: "Cancel task" })}
              </Button>
            ) : (
              <Button
                icon={<Play className="h-4 w-4" />}
                disabled={!canStart}
                onClick={start}
              >
                {reviewMode
                  ? t("testcase.startAnalysis", { defaultValue: "Extract test points" })
                  : t("testcase.start", { defaultValue: "Start generating" })}
              </Button>
            )}
            {runState === "done" && reviewMode && (
              <Link
                href={analysisBatchId ? `/test-points?batch=${encodeURIComponent(analysisBatchId)}` : "/test-points"}
                className="inline-flex items-center gap-1.5 rounded-xl border border-border px-4 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <ClipboardCheck className="h-4 w-4" aria-hidden />
                {t("testcase.gotoReview", { defaultValue: "Go to review" })}
              </Link>
            )}
            {runState === "done" && !reviewMode && (
              <Link
                href="/cases"
                className="inline-flex items-center gap-1.5 rounded-xl border border-border px-4 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <ListChecks className="h-4 w-4" aria-hidden />
                {t("testcase.gotoLibrary", { defaultValue: "Go to case library" })}
              </Link>
            )}
          </div>
          {error && (
            <div className="mt-3 space-y-2">
              <InlineAlert tone="danger">{error}</InlineAlert>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<RotateCcw className="h-3.5 w-3.5" />}
                  onClick={start}
                  disabled={!canStart}
                >
                  {t("testcase.retry", { defaultValue: "Retry" })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<ClipboardCopy className="h-3.5 w-3.5" />}
                  onClick={() => {
                    const text = `task_id: ${currentTaskId || "-"}
error: ${error}`;
                    void navigator.clipboard?.writeText(text).catch(() => {});
                  }}
                >
                  {t("testcase.copyDiagnostics", { defaultValue: "Copy diagnostics" })}
                </Button>
              </div>
            </div>
          )}
        </aside>

        {/* Right: live run */}
        <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-border bg-card">
          {/* Stage stepper — each started stage is a button that switches
              the pane below to that stage's content. */}
          <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
            {stageOrder.map(({ key, labelKey, fallback }, i) => {
              const done = doneStages.has(key);
              const active = activeStage === key;
              const started = done || active;
              const viewing = runState !== "idle" && resolvedStage === key;
              return (
                <div key={key} className="flex items-center gap-2">
                  {i > 0 && <span className="h-px w-6 bg-border" aria-hidden />}
                  <button
                    type="button"
                    disabled={!started}
                    onClick={() => {
                      manualViewRef.current = true;
                      setViewStage(key);
                    }}
                    aria-pressed={viewing}
                    className={cn(
                      "flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors",
                      active && "bg-primary/10 text-primary",
                      done && "text-success-foreground",
                      !started && "cursor-not-allowed text-muted-foreground/60",
                      started && !active && "hover:bg-muted",
                      viewing && "ring-1 ring-primary/40",
                    )}
                  >
                    {active ? (
                      <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                    ) : (
                      <span
                        className={cn(
                          "h-1.5 w-1.5 rounded-full",
                          done ? "bg-success" : "bg-muted-foreground/40",
                        )}
                        aria-hidden
                      />
                    )}
                    {t(labelKey, { defaultValue: fallback })}
                    {stageDurations[key] != null && (
                      <span className="text-[10px] text-muted-foreground/70">
                        {stageDurations[key]}s
                      </span>
                    )}
                  </button>
                </div>
              );
            })}
            {running && manualViewRef.current && viewStage && viewStage !== activeStage && (
              <button
                type="button"
                onClick={() => {
                  manualViewRef.current = false;
                  setViewStage("");
                }}
                className="ml-2 rounded-full border border-primary/30 px-2.5 py-1 text-[11px] text-primary hover:bg-primary/10"
              >
                {t("testcase.backToLive", { defaultValue: "Back to live stage" })}
              </button>
            )}
            {running && (
              <StatusChip tone="info" className="ml-auto">
                {(config.countAuto ? `${itemCount}` : `${itemCount}/${config.count}`) +
                  ` · ${elapsedTick}s`}
              </StatusChip>
            )}
          </div>

          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
            {runState === "idle" && (
              <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
                <Layers className="h-10 w-10 text-muted-foreground/40" aria-hidden />
                <p className="max-w-sm text-sm text-muted-foreground">
                  {reviewMode
                    ? t("testcase.emptyHintReview", {
                        defaultValue:
                          "Fill in the test objective and sources on the left, then click \"Extract test points\". Scenarios and test points will stream in here in real time; when finished, continue to the review.",
                      })
                    : t("testcase.emptyHint", {
                        defaultValue:
                          "Fill in the test objective and sources on the left, then click \"Start generating\". Cases will stream in here one by one in real time.",
                      })}
                </p>
              </div>
            )}

            {runState !== "idle" && !resolvedStage && <StagePlaceholder active />}

            {/* 调研 — research summary + references */}
            {runState !== "idle" && resolvedStage === "exploring" && (
              <>
                {preface ? (
                  <div className="rounded-xl bg-muted/60 px-4 py-3 text-sm leading-relaxed text-foreground">
                    <RichMarkdownRenderer content={preface} variant="compact" />
                  </div>
                ) : (
                  <StagePlaceholder active={activeStage === "exploring"} />
                )}
                {sources.length > 0 && (
                  <div className="rounded-xl border border-border bg-muted px-4 py-3">
                    <p className="mb-2 text-xs font-medium text-foreground">
                      {t("testcase.referencesTitle", { defaultValue: "References" })}
                    </p>
                    <AggregatedSources sources={sources} />
                  </div>
                )}
              </>
            )}

            {/* 场景建模 — the business scenario tree */}
            {runState !== "idle" && resolvedStage === "modeling" && (
              <>
                {scenarios.length > 0 ? (
                  <>
                    <StatusChip tone="info">
                      {t("testcase.scenarioCount", {
                        defaultValue: "{{count}} business scenarios created",
                        count: scenarios.length,
                      })}
                    </StatusChip>
                    {scenarios.map((scenario, index) => (
                      <ScenarioCard
                        key={scenario.scenario_key ?? index}
                        scenario={scenario}
                      />
                    ))}
                  </>
                ) : (
                  <StagePlaceholder active={activeStage === "modeling"} />
                )}
              </>
            )}

            {/* 提取测试点 — streamed point cards */}
            {runState !== "idle" && resolvedStage === "extracting" && (
              <>
                {streamedPoints.map((point, index) => (
                  <div
                    key={point.point_key ?? index}
                    className="rounded-2xl border border-border bg-card px-4 py-3 shadow-sm"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-medium leading-snug text-foreground">
                        {point.title}
                      </h3>
                      {point.needs_attention === true && (
                        <StatusChip tone="warning">
                          {t("testpoint.attention", { defaultValue: "Needs attention" })}
                        </StatusChip>
                      )}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
                      <StatusChip tone="neutral">{point.priority_suggested}</StatusChip>
                      <StatusChip tone="neutral">
                        {t(`testcase.category.${point.test_category}`, {
                          defaultValue: point.test_category,
                        })}
                      </StatusChip>
                      {point.module && (
                        <span className="text-muted-foreground">{point.module}</span>
                      )}
                    </div>
                  </div>
                ))}
                {streamedPoints.length === 0 && (
                  <StagePlaceholder active={activeStage === "extracting"} />
                )}
                {summary && runState === "done" && reviewMode && (
                  <div className="rounded-xl border border-success/30 bg-success-surface px-4 py-3 text-sm text-success-foreground">
                    {t("testcase.analysisDone", {
                      defaultValue:
                        "Extraction complete: {{scenarios}} scenarios, {{points}} test points ({{attention}} need attention). Generate cases after the review.",
                      scenarios: summary.scenario_count ?? scenarios.length,
                      points: summary.point_count ?? streamedPoints.length,
                      attention: summary.needs_attention_count ?? 0,
                    })}
                  </div>
                )}
              </>
            )}

            {/* 生成用例 — streamed case cards */}
            {runState !== "idle" && resolvedStage === "generating" && (
              <>
                {cases.map((testCase, index) => (
                  <TestcaseCard
                    key={testCase.case_id ?? index}
                    testCase={testCase}
                    ordinal={index + 1}
                    isNew={index === cases.length - 1 && running}
                  />
                ))}
                {cases.length === 0 && (
                  <StagePlaceholder active={activeStage === "generating"} />
                )}
                {summary && runState === "done" && !reviewMode && (
                  <div className="rounded-xl border border-success/30 bg-success-surface px-4 py-3 text-sm text-success-foreground">
                    {t("testcase.runDone", {
                      defaultValue: "Generation complete: {{completed}}/{{requested}} cases saved as drafts.",
                      completed: summary.completed ?? cases.length,
                      requested: summary.requested ?? config.count,
                    })}
                  </div>
                )}
              </>
            )}

            {notices.length > 0 && running && (
              <p className="text-xs text-muted-foreground/80">
                {notices[notices.length - 1]}
              </p>
            )}
            <div ref={resultsEndRef} />
          </div>
        </section>
      </div>

      {confirmingCancel && (
        <Dialog
          open
          alert
          title={t("testcase.cancelTaskTitle", { defaultValue: "Cancel task" })}
          onClose={() => setConfirmingCancel(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setConfirmingCancel(false)}>
                {t("Cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                variant="danger"
                onClick={() => {
                  setConfirmingCancel(false);
                  stop();
                }}
              >
                {t("testcase.cancelTaskConfirm", { defaultValue: "Confirm cancellation" })}
              </Button>
            </>
          }
        >
          <p className="text-sm text-muted-foreground">
            {t("testcase.cancelTaskHint", {
              defaultValue:
                "The task will be cancelled on the server; test points/cases already produced are kept. You can revisit it anytime in the Task Center.",
            })}
          </p>
        </Dialog>
      )}

      {showOnboarding && (
        <Dialog
          open
          title={t("testcase.onboardTitle", { defaultValue: "Test design in three steps" })}
          onClose={() => {
            browserStorage.writeRaw("local", "testcase.onboarded.v1", "1");
            setShowOnboarding(false);
          }}
          footer={
            <Button
              onClick={() => {
                browserStorage.writeRaw("local", "testcase.onboarded.v1", "1");
                setShowOnboarding(false);
              }}
            >
              {t("testcase.onboardGotIt", { defaultValue: "Got it" })}
            </Button>
          }
        >
          <ol className="space-y-3 text-sm text-muted-foreground">
            <li>
              <span className="font-medium text-foreground">
                {t("testcase.onboard1Title", { defaultValue: "1. Prepare the material" })}
              </span>
              <br />
              {t("testcase.onboard1", {
                defaultValue: "Fill in the test objective, paste requirements documents, or attach knowledge bases / knowledge Wikis.",
              })}
            </li>
            <li>
              <span className="font-medium text-foreground">
                {t("testcase.onboard2Title", { defaultValue: "2. Extract test points (review first, recommended)" })}
              </span>
              <br />
              {t("testcase.onboard2", {
                defaultValue:
                  "The AI first analyzes the requirements and extracts test points with source quotes; you can also choose to generate cases directly.",
              })}
            </li>
            <li>
              <span className="font-medium text-foreground">
                {t("testcase.onboard3Title", { defaultValue: "3. Review and generate" })}
              </span>
              <br />
              {t("testcase.onboard3", {
                defaultValue:
                  "Approve, edit, or reject test points in Test Point Review, then select them and generate cases in one click — cases are automatically linked to their source quotes.",
              })}
            </li>
          </ol>
        </Dialog>
      )}
    </div>
  );
}


interface SourceGroup {
  key: string;
  type: string;
  label: string;
  count: number;
  pages: Array<string | number>;
  url?: string;
}

/** Empty-stage hint: spinner copy while the stage runs, plain copy after. */
function StagePlaceholder({ active }: { active: boolean }) {
  const { t } = useTranslation();
  return (
    <p className="flex items-center gap-2 text-xs text-muted-foreground">
      {active && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />}
      {active
        ? t("testcase.stageWorking", {
            defaultValue: "In progress — content will stream in here…",
          })
        : t("testcase.stageEmpty", {
            defaultValue: "This stage produced no content.",
          })}
    </p>
  );
}

/** One business scenario from the modeling stage. */
function ScenarioCard({ scenario }: { scenario: StreamedScenario }) {
  const { t } = useTranslation();
  const flowKind = scenario.flow_kind || "main";
  return (
    <div className="rounded-2xl border border-border bg-card px-4 py-3 shadow-sm">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium leading-snug text-foreground">
          {scenario.name}
        </h3>
        <StatusChip
          tone={flowKind === "main" ? "info" : flowKind === "exception" ? "warning" : "neutral"}
        >
          {t(`testcase.flowKind.${flowKind}`, { defaultValue: flowKind })}
        </StatusChip>
        {scenario.module && (
          <span className="text-xs text-muted-foreground">{scenario.module}</span>
        )}
      </div>
      {scenario.main_flow && (
        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
          {scenario.main_flow}
        </p>
      )}
      {!!scenario.edge_flows?.length && (
        <ul className="mt-1.5 space-y-0.5 text-xs text-muted-foreground/90">
          {scenario.edge_flows.map((flow, i) => (
            <li key={i}>· {flow}</li>
          ))}
        </ul>
      )}
      {!!scenario.actors?.length && (
        <p className="mt-1.5 text-[11px] text-muted-foreground/70">
          {t("testcase.scenarioActors", { defaultValue: "Actors" })}:{" "}
          {scenario.actors.join(", ")}
        </p>
      )}
    </div>
  );
}

/**
 * The raw stream carries one ref per retrieved chunk — noise. Group by
 * document (kb + title) so the panel answers "which documents were used"
 * instead of "which chunks".
 */
function AggregatedSources({ sources }: { sources: GenerationSourceRef[] }) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);

  const groups = useMemo(() => {
    const map = new Map<string, SourceGroup>();
    for (const ref of sources) {
      const label = ref.title ?? ref.kb_name ?? ref.url ?? "—";
      const key = `${ref.type ?? ""}|${ref.kb_name ?? ""}|${label}`;
      const existing = map.get(key);
      if (existing) {
        existing.count += 1;
        if (ref.page !== undefined && ref.page !== "" && !existing.pages.includes(ref.page)) {
          existing.pages.push(ref.page);
        }
      } else {
        map.set(key, {
          key,
          type: ref.type ?? "",
          label,
          count: 1,
          pages: ref.page !== undefined && ref.page !== "" ? [ref.page] : [],
          url: ref.url,
        });
      }
    }
    return [...map.values()].sort((a, b) => b.count - a.count);
  }, [sources]);

  const shown = expanded ? groups : groups.slice(0, 6);
  return (
    <div>
      <ul className="space-y-1">
        {shown.map((group) => (
          <li key={group.key} className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="shrink-0 rounded-full border border-border bg-background px-2 py-0.5 text-[10px] text-muted-foreground">
              {t(`testcase.refType.${group.type}`, { defaultValue: group.type || "Source" })}
            </span>
            <span className="min-w-0 truncate" title={group.url ?? group.label}>
              {group.label}
            </span>
            <span className="shrink-0 rounded-full bg-background px-1.5 py-0.5 text-[10px] text-muted-foreground/80">
              {t("testcase.refHits", {
                defaultValue: "{{count}} references",
                count: group.count,
              })}
            </span>
            {group.pages.length > 0 && (
              <span className="shrink-0 text-muted-foreground/70">
                {t("testcase.refPages", {
                  defaultValue: "p. {{pages}}",
                  pages: group.pages.slice(0, 5).join("/"),
                })}
              </span>
            )}
          </li>
        ))}
      </ul>
      {groups.length > 6 && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="mt-1.5 text-[11px] text-primary hover:underline"
        >
          {expanded
            ? t("testcase.refCollapse", { defaultValue: "Collapse" })
            : t("testcase.refMore", {
                defaultValue: "Show all ({{count}} sources)",
                count: groups.length,
              })}
        </button>
      )}
    </div>
  );
}
