"use client";

/**
 * Shared building blocks for the API-automation workspace (接口自动化):
 * page shell + sub-navigation, method badges, case / category chips, the
 * step-result viewer used by debug runs and execution reports, and the
 * environment picker (environments are shared with web automation).
 */
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  Activity,
  Boxes,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Network,
  PlayCircle,
  Server,
  ShieldCheck,
  Sparkles,
  TestTubes,
} from "lucide-react";

import { Button, Dialog, Field, InlineAlert, Select, StatusChip, FORM_INPUT_CLASS, cn, type StatusTone } from "@/shared/ui";
import {
  ApiAutoError,
  createApiRun,
  type AssertionResult,
  type AssertionStrength,
  type CaseRunResult,
  type StepResult,
  type WeakPublishDetail,
} from "@/lib/apiauto-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { useApps, type EnvWithApp } from "@/components/webauto/ops/shared";

export { Card, StatCard, ExecStatusChip, fmtTime, fmtDuration, usePolling, TagList } from "@/components/webauto/ops/shared";

// ---------------------------------------------------------------------------
// Shell
// ---------------------------------------------------------------------------

export const API_SECTIONS = [
  { href: "/api-automation", key: "overview", icon: Activity, exact: true },
  { href: "/api-automation/assets", key: "assets", icon: Boxes },
  { href: "/api-automation/envs", key: "envs", icon: Server },
  { href: "/api-automation/cases", key: "cases", icon: TestTubes },
  { href: "/api-automation/generate", key: "generate", icon: Sparkles },
  { href: "/api-automation/runs", key: "runs", icon: PlayCircle },
  { href: "/api-automation/governance", key: "governance", icon: ShieldCheck },
] as const;

export function apiSectionLabel(tt: WaT, key: string): string {
  switch (key) {
    case "overview":
      return tt("aa.nav.overview", "Overview", "概览");
    case "assets":
      return tt("aa.nav.assets", "Interface assets", "接口资产");
    case "envs":
      return tt("aa.nav.envs", "Environments & auth", "环境与鉴权");
    case "cases":
      return tt("aa.nav.cases", "Cases", "用例库");
    case "generate":
      return tt("aa.nav.generate", "AI generation", "智能生成");
    case "runs":
      return tt("aa.nav.runs", "Executions", "执行记录");
    case "governance":
      return tt("aa.nav.governance", "Governance", "质量治理");
    default:
      return key;
  }
}

export function ApiSubnav() {
  const { tt } = useWaT();
  const pathname = usePathname() || "";
  return (
    <nav
      aria-label={tt("aa.nav.label", "API automation sections", "接口自动化导航")}
      className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border"
    >
      {API_SECTIONS.map((section) => {
        const active = "exact" in section && section.exact ? pathname === section.href : pathname.startsWith(section.href);
        const Icon = section.icon;
        return (
          <Link
            key={section.href}
            href={section.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "-mb-px flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-sm transition-colors",
              active ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="h-4 w-4" />
            {apiSectionLabel(tt, section.key)}
          </Link>
        );
      })}
    </nav>
  );
}

export function ApiShell({
  title,
  subtitle,
  actions,
  children,
  breadcrumb,
  fullHeight = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  breadcrumb?: ReactNode;
  fullHeight?: boolean;
}) {
  const { tt } = useWaT();
  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <div className="shrink-0 space-y-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Network className="h-3.5 w-3.5 text-primary" />
          <Link href="/api-automation" className="hover:text-foreground">
            {tt("aa.title", "API Automation", "接口自动化")}
          </Link>
          {breadcrumb}
        </div>
        <ApiSubnav />
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="truncate text-xl font-semibold">{title}</h1>
            {subtitle && <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      </div>
      <div className={cn("min-h-0 flex-1", fullHeight ? "flex flex-col overflow-hidden" : "overflow-y-auto pr-1")}>{children}</div>
    </div>
  );
}

export function Crumb({ href, children }: { href?: string; children: ReactNode }) {
  return (
    <>
      <span>/</span>
      {href ? (
        <Link href={href} className="hover:text-foreground">
          {children}
        </Link>
      ) : (
        <span className="text-foreground">{children}</span>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// Badges & chips
// ---------------------------------------------------------------------------

const METHOD_CLS: Record<string, string> = {
  GET: "bg-sky-500/10 text-sky-600 dark:text-sky-400",
  POST: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  PUT: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
  PATCH: "bg-violet-500/10 text-violet-600 dark:text-violet-400",
  DELETE: "bg-rose-500/10 text-rose-600 dark:text-rose-400",
};

export function MethodBadge({ method, className }: { method: string; className?: string }) {
  const m = (method || "").toUpperCase();
  return (
    <span
      className={cn(
        "inline-flex min-w-[52px] justify-center rounded-md px-1.5 py-0.5 font-mono text-[11px] font-semibold",
        METHOD_CLS[m] ?? "bg-muted text-muted-foreground",
        className,
      )}
    >
      {m || "—"}
    </span>
  );
}

export function ApiPath({ method, path, className }: { method: string; path: string; className?: string }) {
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-2", className)}>
      <MethodBadge method={method} />
      <span className="truncate font-mono text-[13px]">{path}</span>
    </span>
  );
}

const CASE_TONES: Record<string, StatusTone> = {
  draft: "neutral",
  validated: "info",
  published: "success",
  quarantined: "warning",
  archived: "neutral",
};

export function caseStatusLabel(tt: WaT, status: string): string {
  switch (status) {
    case "draft":
      return tt("aa.caseStatus.draft", "Draft", "草稿");
    case "validated":
      return tt("aa.caseStatus.validated", "Validated", "已验证");
    case "published":
      return tt("aa.caseStatus.published", "Published", "已发布");
    case "quarantined":
      return tt("aa.caseStatus.quarantined", "Quarantined", "已隔离");
    case "archived":
      return tt("aa.caseStatus.archived", "Archived", "已归档");
    default:
      return status || "—";
  }
}

export function CaseStatusChip({ status }: { status: string }) {
  const { tt } = useWaT();
  return <StatusChip tone={CASE_TONES[status] ?? "neutral"}>{caseStatusLabel(tt, status)}</StatusChip>;
}

export function sourceLabel(tt: WaT, source: string): string {
  switch (source) {
    case "manual":
      return tt("aa.source.manual", "Manual", "手工");
    case "rule":
      return tt("aa.source.rule", "Rule", "规则");
    case "ai":
      return tt("aa.source.ai", "AI", "AI");
    case "import":
      return tt("aa.source.import", "Imported", "导入");
    case "record":
      return tt("aa.source.record", "Recorded", "录制");
    default:
      return source || "—";
  }
}

const CATEGORY_TONES: Record<string, StatusTone> = {
  passed: "success",
  repaired: "success",
  defect: "danger",
  blocked: "warning",
  case_issue: "warning",
  env: "warning",
  uncertain: "info",
  unvalidated: "neutral",
};

export function categoryLabel(tt: WaT, category: string): string {
  switch (category) {
    case "passed":
      return tt("aa.cat.passed", "Passed", "验证通过");
    case "repaired":
      return tt("aa.cat.repaired", "Auto-repaired", "已自动修复");
    case "defect":
      return tt("aa.cat.defect", "Suspected defect", "疑似缺陷");
    case "blocked":
      return tt("aa.cat.blocked", "Blocked by dependency", "依赖阻塞");
    case "case_issue":
      return tt("aa.cat.caseIssue", "Case issue", "用例问题");
    case "env":
      return tt("aa.cat.env", "Environment issue", "环境问题");
    case "uncertain":
      return tt("aa.cat.uncertain", "Needs confirmation", "待确认");
    case "unvalidated":
      return tt("aa.cat.unvalidated", "Not validated", "未验证");
    default:
      return category || "—";
  }
}

export function CategoryChip({ category }: { category?: string }) {
  const { tt } = useWaT();
  if (!category) return null;
  return <StatusChip tone={CATEGORY_TONES[category] ?? "neutral"}>{categoryLabel(tt, category)}</StatusChip>;
}

export function designMethodLabel(tt: WaT, method?: string): string {
  switch (method) {
    case "positive":
      return tt("aa.dm.positive", "Positive", "正向");
    case "required":
      return tt("aa.dm.required", "Required field", "必填缺失");
    case "type":
      return tt("aa.dm.type", "Wrong type", "类型错误");
    case "boundary":
      return tt("aa.dm.boundary", "Boundary", "边界值");
    case "enum":
      return tt("aa.dm.enum", "Enum", "枚举");
    case "format":
      return tt("aa.dm.format", "Format", "格式");
    case "auth":
      return tt("aa.dm.auth", "Auth", "鉴权");
    case "crud_chain":
      return tt("aa.dm.crud", "CRUD chain", "CRUD 链路");
    case "data_checks":
      return tt("aa.dm.dataChecks", "Data checks (echo / filter / page size / deleted)", "数据校验（回显/筛选/分页/删除后不存在）");
    case "business":
      return tt("aa.dm.business", "Business rule", "业务规则");
    case "scenario":
      return tt("aa.dm.scenario", "Scenario", "业务场景");
    case "points":
      return tt("aa.dm.points", "Test point", "测试点");
    default:
      return method || "—";
  }
}

// ---------------------------------------------------------------------------
// Assertion strength (P1-D)
// ---------------------------------------------------------------------------

export const STRENGTH_LEVELS = ["none", "status", "business", "data", "cross"] as const;

export function strengthLabel(tt: WaT, level: string): string {
  switch (level) {
    case "none":
      return tt("aa.st.none", "No assertion", "无断言");
    case "status":
      return tt("aa.st.status", "Status only", "仅状态码");
    case "business":
      return tt("aa.st.business", "Business code", "业务码");
    case "data":
      return tt("aa.st.data", "Business data", "业务数据");
    case "cross":
      return tt("aa.st.cross", "Cross-step", "跨接口");
    default:
      return level;
  }
}

export function StrengthChip({ s }: { s?: AssertionStrength }) {
  const { tt } = useWaT();
  if (!s || s.unknown) return <span className="text-xs text-muted-foreground">—</span>;
  const tone = s.index >= 3 ? "success" : s.index === 2 ? "info" : s.index === 1 ? "warning" : "danger";
  return (
    <StatusChip tone={tone} title={s.reasons.join(" · ")}>
      {strengthLabel(tt, s.level)}
    </StatusChip>
  );
}

/** The 409 "weak assertions" detail of a publish request, if that is what failed. */
export function weakPublishDetail(err: unknown): WeakPublishDetail | null {
  if (err instanceof ApiAutoError && err.status === 409) {
    const d = err.detail as WeakPublishDetail | undefined;
    if (d && d.code === "weak_assertions") return d;
  }
  return null;
}

export function WeakPublishList({ detail }: { detail: WeakPublishDetail }) {
  const { tt } = useWaT();
  return (
    <div className="space-y-2 text-sm">
      <p>
        {tt(
          "aa.st.gateDesc",
          "These core cases would pass without checking the business result (required: {{need}}). Add business-code or data assertions, or publish anyway (recorded in the audit log).",
          "以下核心用例即使业务失败也可能通过（要求至少「{{need}}」）。建议补充业务码或数据断言；也可以强制发布（会记入审计日志）。",
          { need: strengthLabel(tt, detail.required) },
        )}
      </p>
      <ul className="max-h-48 space-y-1 overflow-auto text-xs">
        {detail.cases.map((c) => (
          <li key={c.id} className="flex items-center gap-2">
            <span className="text-muted-foreground">#{c.id}</span>
            <span>{c.priority}</span>
            <span className="min-w-0 flex-1 truncate">{c.title}</span>
            <span className="text-muted-foreground">{strengthLabel(tt, c.strength)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Environment picker (shared apps / environments)
// ---------------------------------------------------------------------------

export function useEnvs(): { envs: EnvWithApp[]; loading: boolean } {
  const { envs, loading } = useApps();
  return { envs, loading };
}

export function EnvSelect({
  value,
  onChange,
  allowNone = true,
  className,
}: {
  value: number | null;
  onChange: (id: number | null) => void;
  allowNone?: boolean;
  className?: string;
}) {
  const { tt } = useWaT();
  const { envs } = useEnvs();
  const options = [
    ...(allowNone ? [{ value: "", label: tt("aa.env.none", "No environment", "不指定环境") }] : []),
    ...envs.map((e) => ({ value: String(e.id), label: `${e.appName} · ${e.name}` })),
  ];
  return (
    <Select
      value={value ? String(value) : ""}
      onChange={(v) => onChange(v ? Number(v) : null)}
      options={options}
      placeholder={tt("aa.env.pick", "Choose environment", "选择环境")}
      aria-label={tt("aa.env.pick", "Choose environment", "选择环境")}
      className={className}
    />
  );
}

// ---------------------------------------------------------------------------
// Code / JSON
// ---------------------------------------------------------------------------

export function pretty(value: unknown): string {
  if (value === undefined || value === null || value === "") return "";
  if (typeof value === "string") {
    try {
      return JSON.stringify(JSON.parse(value), null, 2);
    } catch {
      return value;
    }
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function CopyButton({ text, label }: { text: string; label?: string }) {
  const { tt } = useWaT();
  const [done, setDone] = useState(false);
  const copy = () => {
    const finish = () => {
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(finish, () => fallbackCopy(text) && finish());
    } else if (fallbackCopy(text)) finish();
  };
  return (
    <button type="button" onClick={copy} className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
      {done ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
      {done ? tt("aa.copied", "Copied", "已复制") : label ?? tt("aa.copy", "Copy", "复制")}
    </button>
  );
}

/** Copy without the async clipboard API (plain-http deployments are not a secure context). */
function fallbackCopy(text: string): boolean {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok;
}

export function CodeBlock({ value, maxHeight = 320, className }: { value: string; maxHeight?: number; className?: string }) {
  if (!value) return <div className="text-xs text-muted-foreground">—</div>;
  return (
    <pre
      className={cn("overflow-auto rounded-lg bg-muted/60 p-3 font-mono text-[12px] leading-5 whitespace-pre-wrap break-all", className)}
      style={{ maxHeight }}
    >
      {value}
    </pre>
  );
}

// ---------------------------------------------------------------------------
// Step results
// ---------------------------------------------------------------------------

const STEP_TONE: Record<string, StatusTone> = { passed: "success", failed: "danger", error: "danger", skipped: "neutral" };

export function phaseLabel(tt: WaT, phase: string): string {
  if (phase === "setup") return tt("aa.phase.setup", "Setup", "前置");
  if (phase === "teardown") return tt("aa.phase.teardown", "Teardown", "清理");
  return tt("aa.phase.step", "Step", "步骤");
}

export function errorKindLabel(tt: WaT, kind: string): string {
  switch (kind) {
    case "assertion":
      return tt("aa.ek.assertion", "Assertion failed", "断言失败");
    case "case":
      return tt("aa.ek.case", "Case error", "用例错误");
    case "auth":
      return tt("aa.ek.auth", "Authentication failed", "鉴权失败");
    case "env":
      return tt("aa.ek.env", "Network / environment", "网络/环境");
    case "blocked":
      return tt("aa.ek.blocked", "Blocked by policy", "安全策略拦截");
    case "platform":
      return tt("aa.ek.platform", "Platform error", "平台异常");
    default:
      return kind;
  }
}

function AssertionRow({ a }: { a: AssertionResult }) {
  const { tt } = useWaT();
  return (
    <div className={cn("flex items-start gap-2 rounded-md px-2 py-1 text-xs", a.passed ? "" : "bg-destructive/10")}>
      <span className={cn("mt-0.5 font-semibold", a.passed ? "text-emerald-600 dark:text-emerald-400" : "text-destructive")}>{a.passed ? "✓" : "✗"}</span>
      <span className="shrink-0 font-mono text-muted-foreground">{a.type === "envelope" ? tt("aa.step.business", "business", "业务") : a.type}</span>
      {a.envelope && a.type !== "envelope" && (
        <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">{tt("aa.step.business", "business", "业务")}</span>
      )}
      {a.implicit && (
        <span
          className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground"
          title={tt("aa.step.implicitHint", "Added by the service's business success rule", "由服务的业务成功约定自动校验")}
        >
          {tt("aa.step.implicit", "rule", "约定")}
        </span>
      )}
      <span className="min-w-0 break-all">{a.message || (a.target ? `${a.target} ${a.op ?? ""} ${pretty(a.expected)}` : "")}</span>
    </div>
  );
}

export function StepCard({ step, defaultOpen = false }: { step: StepResult; defaultOpen?: boolean }) {
  const { tt } = useWaT();
  const [open, setOpen] = useState(defaultOpen || step.status === "failed" || step.status === "error");
  const [tab, setTab] = useState<"req" | "resp" | "assert" | "curl">(step.status === "failed" ? "assert" : "resp");
  const failed = step.assertions.filter((a) => !a.passed).length;
  return (
    <div className="rounded-lg border border-border">
      <button type="button" onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-3 py-2 text-left">
        {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
        <StatusChip tone={STEP_TONE[step.status] ?? "neutral"}>{phaseLabel(tt, step.phase)}</StatusChip>
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{step.name}</span>
        {step.method && <MethodBadge method={step.method} />}
        {step.response?.status != null && (
          <span className={cn("font-mono text-xs", (step.response.status ?? 0) >= 400 ? "text-destructive" : "text-emerald-600 dark:text-emerald-400")}>
            {step.response.status}
          </span>
        )}
        {step.timings?.total_ms != null && <span className="text-xs text-muted-foreground">{tt("aa.unit.ms", "{{n}}ms", "{{n}}ms", { n: Math.round(step.timings.total_ms) })}</span>}
        {failed > 0 && <span className="text-xs text-destructive">{tt("aa.step.failedAsserts", "{{n}} failed", "{{n}} 项失败", { n: failed })}</span>}
      </button>
      {open && (
        <div className="space-y-2 border-t border-border px-3 py-2">
          <div className="truncate font-mono text-xs text-muted-foreground" title={step.url}>
            {step.url}
          </div>
          {step.error && (
            <div className="rounded-md bg-destructive/10 px-2 py-1 text-xs text-destructive">
              {step.error_kind && <b className="mr-1">[{errorKindLabel(tt, step.error_kind)}]</b>}
              {step.error}
            </div>
          )}
          {step.contract && step.contract.length > 0 && (
            <div className="rounded-md bg-warning-surface px-2 py-1 text-xs text-warning-foreground">
              <b>{tt("aa.step.contract", "Contract warnings", "契约告警")}：</b>
              {step.contract.join("；")}
            </div>
          )}
          <div className="flex gap-3 border-b border-border text-xs">
            {(
              [
                ["resp", tt("aa.step.response", "Response", "响应")],
                ["req", tt("aa.step.request", "Request", "请求")],
                ["assert", tt("aa.step.assertions", "Assertions", "断言") + ` (${step.assertions.length})`],
                ["curl", "cURL"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={cn("-mb-px border-b-2 px-1 py-1", tab === key ? "border-primary text-foreground" : "border-transparent text-muted-foreground")}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === "resp" && (
            <div className="space-y-1">
              {step.response?.headers && Object.keys(step.response.headers).length > 0 && (
                <details className="text-xs">
                  <summary className="cursor-pointer text-muted-foreground">{tt("aa.step.headers", "Headers", "响应头")}</summary>
                  <CodeBlock value={pretty(step.response.headers)} maxHeight={180} />
                </details>
              )}
              <CodeBlock value={pretty(step.response?.body ?? step.response?.text)} />
              {step.response?.truncated && <div className="text-xs text-muted-foreground">{tt("aa.step.truncated", "Body truncated", "响应体已截断")}</div>}
            </div>
          )}
          {tab === "req" && (
            <div className="space-y-1">
              <CodeBlock value={pretty(step.request?.headers)} maxHeight={160} />
              {step.request?.params && Object.keys(step.request.params).length > 0 && <CodeBlock value={pretty(step.request.params)} maxHeight={120} />}
              <CodeBlock value={pretty(step.request?.body ?? step.request?.body_text)} />
              {Object.keys(step.extracted || {}).length > 0 && (
                <div className="text-xs">
                  <span className="text-muted-foreground">{tt("aa.step.extracted", "Extracted", "提取变量")}：</span>
                  <span className="font-mono">{pretty(step.extracted)}</span>
                </div>
              )}
            </div>
          )}
          {tab === "assert" && (
            <div className="space-y-0.5">
              {step.assertions.length === 0 && <div className="text-xs text-muted-foreground">{tt("aa.step.noAsserts", "No assertions", "无断言")}</div>}
              {step.assertions.map((a, i) => (
                <AssertionRow key={i} a={a} />
              ))}
            </div>
          )}
          {tab === "curl" && (
            <div className="space-y-1">
              <div className="flex justify-end">
                <CopyButton text={step.curl} />
              </div>
              <CodeBlock value={step.curl} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function StepList({ steps }: { steps: StepResult[] }) {
  const { tt } = useWaT();
  if (!steps.length) return <div className="text-sm text-muted-foreground">{tt("aa.step.none", "No steps recorded", "没有步骤记录")}</div>;
  const iterations = Array.from(new Set(steps.map((s) => s.iteration)));
  return (
    <div className="space-y-3">
      {iterations.map((it) => (
        <div key={it} className="space-y-1.5">
          {iterations.length > 1 && (
            <div className="text-xs font-medium text-muted-foreground">{tt("aa.step.row", "Data row {{n}}", "数据行 {{n}}", { n: it + 1 })}</div>
          )}
          {steps
            .filter((s) => s.iteration === it)
            .map((s, i) => (
              <StepCard key={`${s.phase}-${s.index}-${i}`} step={s} />
            ))}
        </div>
      ))}
    </div>
  );
}

export function RunResultSummary({ result }: { result: CaseRunResult }) {
  const { tt } = useWaT();
  const tone: StatusTone = result.status === "passed" ? "success" : result.status === "cancelled" ? "neutral" : "danger";
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <StatusChip tone={tone}>
        {result.status === "passed"
          ? tt("aa.res.passed", "Passed", "通过")
          : result.status === "failed"
            ? tt("aa.res.failed", "Failed", "失败")
            : result.status === "error"
              ? tt("aa.res.error", "Error", "异常")
              : result.status}
      </StatusChip>
      {result.error_kind && <span className="text-xs text-muted-foreground">{errorKindLabel(tt, result.error_kind)}</span>}
      <span className="text-xs text-muted-foreground">{tt("aa.unit.ms", "{{n}}ms", "{{n}}ms", { n: Math.round(result.duration_ms) })}</span>
      {result.iterations > 1 && (
        <span className="text-xs text-muted-foreground">{tt("aa.rows", "{{n}} data rows", "{{n}} 组数据", { n: result.iterations })}</span>
      )}
      {result.env?.name && <span className="text-xs text-muted-foreground">@ {result.env.name}</span>}
    </div>
  );
}

export function errMsg(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

// ---------------------------------------------------------------------------
// Tabs (URL-synced when ``param`` is given)
// ---------------------------------------------------------------------------

export function Tabs<K extends string>({
  tabs,
  value,
  onChange,
  className,
}: {
  tabs: { key: K; label: ReactNode; count?: number }[];
  value: K;
  onChange: (key: K) => void;
  className?: string;
}) {
  return (
    <div role="tablist" className={cn("flex flex-wrap gap-1 rounded-lg bg-muted/60 p-1", className)}>
      {tabs.map((t) => (
        <button
          key={t.key}
          type="button"
          role="tab"
          aria-selected={value === t.key}
          onClick={() => onChange(t.key)}
          className={cn(
            "rounded-md px-3 py-1 text-sm transition-colors",
            value === t.key ? "bg-card font-medium text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {t.label}
          {t.count != null && <span className="ml-1.5 text-xs text-muted-foreground tabular-nums">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Read / write one query-string parameter without scrolling (filters, tabs). */
export function useQueryParam(name: string, fallback = ""): [string, (v: string) => void] {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname() || "";
  const value = params?.get(name) ?? fallback;
  const set = useCallback(
    (v: string) => {
      const next = new URLSearchParams(params?.toString() ?? "");
      if (v && v !== fallback) next.set(name, v);
      else next.delete(name);
      const q = next.toString();
      router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
    },
    [params, router, pathname, name, fallback],
  );
  return [value, set];
}

// ---------------------------------------------------------------------------
// Run dialog — start an execution of API cases
// ---------------------------------------------------------------------------

const RUN_STATUS_ORDER = ["validated", "published", "draft", "quarantined", "archived"];
const LAST_RUN_ENV_KEY = "apiauto.lastRunEnv";

function readLastRunEnv(): number | null {
  try {
    const v = window.localStorage.getItem(LAST_RUN_ENV_KEY);
    return v && /^\d+$/.test(v) ? Number(v) : null;
  } catch {
    return null;
  }
}

function writeLastRunEnv(id: number | null) {
  try {
    if (id == null) window.localStorage.removeItem(LAST_RUN_ENV_KEY);
    else window.localStorage.setItem(LAST_RUN_ENV_KEY, String(id));
  } catch {
    /* storage unavailable */
  }
}

/**
 * Default status selection when a whole set (an interface, a filter result) is run:
 * "run all" means all — every status except archived (retired cases); the user can
 * untick statuses. Only when everything is archived are those selected.
 */
export function defaultRunStatuses(present: string[]): Set<string> {
  const live = present.filter((s) => s !== "archived");
  return new Set(live.length ? live : present);
}

/**
 * Start an API run. Either a fixed list (`caseIds`) or a whole set (`cases`, e.g. all
 * cases of one interface) — the latter shows a status picker (all but archived by default).
 * Without `defaultEnvId` the environment of the previous run is preselected. Cases that
 * belong to no application cannot fall back to an application's default environment,
 * so the run is blocked until an environment is chosen.
 */
export function ApiRunDialog({
  open,
  caseIds,
  cases,
  defaultEnvId = null,
  title: defaultTitle = "",
  onClose,
}: {
  open: boolean;
  caseIds?: number[];
  /** a whole set — shows the status picker; `app_id` (when known) enables the "needs an environment" check */
  cases?: { id: number; status: string; app_id?: number | null }[] | null;
  defaultEnvId?: number | null;
  title?: string;
  onClose: () => void;
}) {
  const { tt } = useWaT();
  const router = useRouter();
  const [envId, setEnvId] = useState<number | null>(defaultEnvId);
  const [retries, setRetries] = useState(0);
  const [title, setTitle] = useState(defaultTitle);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const { envs } = useEnvs();
  // a remembered / default environment that no longer exists counts as "none"
  const effectiveEnvId = envId != null && envs.length > 0 && !envs.some((e) => e.id === envId) ? null : envId;

  const statusCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const c of cases ?? []) counts.set(c.status, (counts.get(c.status) ?? 0) + 1);
    return RUN_STATUS_ORDER.filter((s) => counts.has(s))
      .concat([...counts.keys()].filter((s) => !RUN_STATUS_ORDER.includes(s)))
      .map((s) => ({ status: s, n: counts.get(s) ?? 0 }));
  }, [cases]);
  const statusKey = statusCounts.map((x) => x.status).join(",");

  useEffect(() => {
    if (open) {
      setEnvId(defaultEnvId ?? readLastRunEnv());
      setTitle(defaultTitle);
      setError("");
      setPicked(defaultRunStatuses(statusKey ? statusKey.split(",") : []));
    }
  }, [open, defaultEnvId, defaultTitle, statusKey]);

  const runIds = useMemo(
    () => (cases ? cases.filter((c) => picked.has(c.status)).map((c) => c.id) : caseIds ?? []),
    [cases, caseIds, picked],
  );
  const orphanCount = useMemo(
    () => (effectiveEnvId == null && cases ? cases.filter((c) => picked.has(c.status) && c.app_id === null).length : 0),
    [effectiveEnvId, cases, picked],
  );
  const togglePicked = (st: string) =>
    setPicked((cur) => {
      const next = new Set(cur);
      if (next.has(st)) next.delete(st);
      else next.add(st);
      return next;
    });

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const { run_id } = await createApiRun({ case_ids: runIds, env_id: effectiveEnvId, retries, title: title.trim() || undefined });
      writeLastRunEnv(effectiveEnvId);
      onClose();
      router.push(`/api-automation/runs/${encodeURIComponent(run_id)}`);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={tt("aa.run.title", "Run {{n}} cases", "执行 {{n}} 条用例", { n: runIds.length })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {tt("aa.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={start} disabled={busy || !runIds.length || orphanCount > 0}>
            {busy ? tt("aa.run.starting", "Starting…", "启动中…") : tt("aa.run.start", "Run", "开始执行")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {cases && (
          <Field
            label={tt("aa.run.byStatus", "Include cases with status", "按用例状态选择")}
            hint={tt(
              "aa.run.byStatusHint",
              "{{n}} of {{total}} cases selected. All statuses except archived are selected by default — untick the ones you do not want to run.",
              "共 {{total}} 条，已选 {{n}} 条。默认执行全部（已归档的除外），可取消勾选不想执行的状态。",
              { n: runIds.length, total: cases.length },
            )}
          >
            <div className="flex flex-wrap gap-x-4 gap-y-2 pt-1 text-sm">
              {statusCounts.map(({ status, n }) => (
                <label key={status} className="flex cursor-pointer items-center gap-1.5">
                  <input type="checkbox" checked={picked.has(status)} onChange={() => togglePicked(status)} />
                  <span>{caseStatusLabel(tt, status)}</span>
                  <span className="tabular-nums text-muted-foreground">{n}</span>
                </label>
              ))}
            </div>
          </Field>
        )}
        {cases && !runIds.length && (
          <InlineAlert tone="info">{tt("aa.run.noneSelected", "No case matches the selected statuses.", "所选状态下没有用例。")}</InlineAlert>
        )}
        <Field
          label={tt("aa.run.env", "Environment", "执行环境")}
          hint={
            effectiveEnvId == null
              ? tt("aa.run.noEnvHint", "Without an environment each case uses its application's default environment.", "不指定时，每条用例使用其所属应用的默认环境。")
              : undefined
          }
        >
          <EnvSelect value={effectiveEnvId} onChange={setEnvId} />
        </Field>
        {orphanCount > 0 && (
          <InlineAlert tone="danger">
            {tt(
              "aa.run.needEnv",
              "{{n}} cases belong to no application, so there is no default environment to fall back to — choose an environment.",
              "有 {{n}} 条用例未关联应用，没有可用的默认环境，请选择执行环境。",
              { n: orphanCount },
            )}
          </InlineAlert>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tt("aa.run.retries", "Retries on failure", "失败重试次数")} hint={tt("aa.run.retriesHint", "Passing on retry marks the case flaky", "重试后通过的用例记为不稳定")}>
            <input type="number" min={0} max={3} className={FORM_INPUT_CLASS} value={retries} onChange={(e) => setRetries(Number(e.target.value))} />
          </Field>
          <Field label={tt("aa.run.name", "Title (optional)", "标题（可选）")}>
            <input className={FORM_INPUT_CLASS} value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}
