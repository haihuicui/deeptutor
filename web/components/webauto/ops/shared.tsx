"use client";

/**
 * Shared building blocks for the automation workspace (X1/X2):
 * the page shell with its sub-navigation, status chips, the stability strip,
 * the sandbox-readiness banner, environment pickers and the "run" dialog that
 * every surface (script list, script detail, suites) reuses — one way to start
 * an execution everywhere.
 */
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  AppWindow,
  Ban,
  CheckCircle2,
  CircleDashed,
  Clock,
  Compass,
  FileCode2,
  Globe,
  Layers,
  ListChecks,
  Loader2,
  Play,
  Settings2,
  TriangleAlert,
  XCircle,
} from "lucide-react";

import { Button, cn, Dialog, InlineAlert, Select, StatusChip, type StatusTone } from "@/shared/ui";
import {
  createExecRun,
  getWaSettings,
  listApps,
  type ExecItemStatus,
  type ExecStatus,
  type SandboxStatus,
  type WaApp,
  type WaEnv,
} from "@/lib/webauto-ops-api";
import { useWaT, type WaT } from "./i18n";

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

export function fmtTime(ts: number | null | undefined, lang = "zh"): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const now = Date.now();
  const diff = (now - d.getTime()) / 1000;
  const zh = lang.startsWith("zh");
  if (diff < 60) return zh ? "刚刚" : "just now";
  if (diff < 3600) return zh ? `${Math.floor(diff / 60)} 分钟前` : `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400 && d.getDate() === new Date().getDate())
    return d.toLocaleTimeString(zh ? "zh-CN" : "en-US", { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleString(zh ? "zh-CN" : "en-US", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  return `${m}m${Math.round(seconds % 60)}s`;
}

// eslint-disable-next-line no-control-regex
const ANSI_RE = /\u001b\[[0-9;]*[A-Za-z]/g;

/** Strip terminal colour codes (Playwright's reporter colours its messages;
 *  runs recorded before the server-side strip still carry them). */
export function stripAnsi(text: string | null | undefined): string {
  return (text ?? "").replace(ANSI_RE, "");
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function runDuration(run: { started_at: number | null; finished_at: number | null }): number | null {
  if (!run.started_at) return null;
  return (run.finished_at ?? Date.now() / 1000) - run.started_at;
}

// ---------------------------------------------------------------------------
// Status chips
// ---------------------------------------------------------------------------

const EXEC_TONES: Record<string, StatusTone> = {
  queued: "neutral",
  running: "info",
  passed: "success",
  flaky: "warning",
  failed: "danger",
  error: "danger",
  timeout: "danger",
  cancelled: "neutral",
  skipped: "neutral",
};

export function execStatusLabel(tt: WaT, status: string): string {
  switch (status) {
    case "queued":
      return tt("wa.status.queued", "Queued", "排队中");
    case "running":
      return tt("wa.status.running", "Running", "执行中");
    case "passed":
      return tt("wa.status.passed", "Passed", "通过");
    case "flaky":
      return tt("wa.status.flaky", "Flaky", "不稳定");
    case "failed":
      return tt("wa.status.failed", "Failed", "失败");
    case "error":
      return tt("wa.status.error", "Error", "异常");
    case "timeout":
      return tt("wa.status.timeout", "Timed out", "超时");
    case "cancelled":
      return tt("wa.status.cancelled", "Cancelled", "已取消");
    case "skipped":
      return tt("wa.status.skipped", "Skipped", "跳过");
    default:
      return status || "—";
  }
}

function execIcon(status: string) {
  const cls = "h-3 w-3";
  switch (status) {
    case "running":
      return <Loader2 className={cn(cls, "animate-spin")} />;
    case "queued":
      return <Clock className={cls} />;
    case "passed":
      return <CheckCircle2 className={cls} />;
    case "flaky":
      return <TriangleAlert className={cls} />;
    case "cancelled":
      return <Ban className={cls} />;
    case "failed":
    case "error":
    case "timeout":
      return <XCircle className={cls} />;
    default:
      return <CircleDashed className={cls} />;
  }
}

export function ExecStatusChip({ status, className }: { status: ExecStatus | ExecItemStatus | string; className?: string }) {
  const { tt } = useWaT();
  return (
    <StatusChip tone={EXEC_TONES[status] ?? "neutral"} icon={execIcon(status)} className={className}>
      {execStatusLabel(tt, status)}
    </StatusChip>
  );
}

const SCRIPT_TONES: Record<string, StatusTone> = {
  draft: "neutral",
  validated: "success",
  failed: "danger",
  archived: "neutral",
};

export function scriptStatusLabel(tt: WaT, status: string): string {
  switch (status) {
    case "draft":
      return tt("wa.scriptStatus.draft", "Draft", "草稿");
    case "validated":
      return tt("wa.scriptStatus.validated", "Validated", "已验证");
    case "failed":
      return tt("wa.scriptStatus.failed", "Failing", "验证失败");
    case "archived":
      return tt("wa.scriptStatus.archived", "Archived", "已归档");
    default:
      return status;
  }
}

export function ScriptStatusChip({ status }: { status: string }) {
  const { tt } = useWaT();
  return <StatusChip tone={SCRIPT_TONES[status] ?? "neutral"}>{scriptStatusLabel(tt, status)}</StatusChip>;
}

/** Generation-time self-test verdict (delivery gate). */
export function SelfTestChip({ status, note }: { status?: string; note?: string }) {
  const { tt } = useWaT();
  switch (status) {
    case "passed":
      return (
        <StatusChip tone="success" title={note}>
          {tt("wa.selfTest.passed", "Self-tested", "已自测")}
        </StatusChip>
      );
    case "failed":
      return (
        <StatusChip tone="danger" title={note}>
          {tt("wa.selfTest.failed", "Self-test failed", "自测未通过")}
        </StatusChip>
      );
    case "skipped":
      return (
        <StatusChip tone="warning" title={note}>
          {tt("wa.selfTest.skipped", "Self-test skipped", "未自测")}
        </StatusChip>
      );
    default:
      return (
        <StatusChip tone="neutral" title={note}>
          {tt("wa.selfTest.notTested", "Not self-tested", "未自测")}
        </StatusChip>
      );
  }
}

export function triggerLabel(tt: WaT, trigger: string): string {
  switch (trigger) {
    case "manual":
      return tt("wa.trigger.manual", "Manual", "手动");
    case "schedule":
      return tt("wa.trigger.schedule", "Scheduled", "定时");
    case "ci":
      return tt("wa.trigger.ci", "CI", "CI");
    case "rerun":
      return tt("wa.trigger.rerun", "Re-run", "重跑");
    default:
      return trigger;
  }
}

/** Recent-verdict strip: one bar per run, oldest → newest (S1/X5). */
export function StabilityStrip({
  recent,
  passRate,
  className,
}: {
  recent: string[];
  passRate?: number | null;
  className?: string;
}) {
  const { tt } = useWaT();
  if (!recent.length)
    return <span className={cn("text-xs text-muted-foreground", className)}>{tt("wa.stability.none", "No runs yet", "尚未执行")}</span>;
  return (
    <span
      className={cn("inline-flex items-center gap-1.5", className)}
      title={tt("wa.stability.title", "Last {{n}} runs", "最近 {{n}} 次执行", { n: recent.length })}
    >
      <span className="inline-flex items-end gap-px">
        {recent.map((status, index) => (
          <span
            key={index}
            className={cn(
              "inline-block h-3.5 w-1.5 rounded-sm",
              status === "passed"
                ? "bg-emerald-500"
                : status === "flaky"
                  ? "bg-amber-400"
                  : status === "cancelled"
                    ? "bg-muted-foreground/30"
                    : "bg-red-500",
            )}
          />
        ))}
      </span>
      {passRate != null && (
        <span className="text-xs tabular-nums text-muted-foreground">{Math.round(passRate * 100)}%</span>
      )}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Shell + sub navigation
// ---------------------------------------------------------------------------

export const AUTOMATION_SECTIONS = [
  { href: "/automation", key: "overview", icon: Activity, exact: true },
  { href: "/automation/apps", key: "apps", icon: AppWindow },
  { href: "/automation/explore", key: "explore", icon: Compass },
  { href: "/automation/scripts", key: "scripts", icon: FileCode2 },
  { href: "/automation/suites", key: "suites", icon: Layers },
  { href: "/automation/runs", key: "runs", icon: ListChecks },
] as const;

export function sectionLabel(tt: WaT, key: string): string {
  switch (key) {
    case "overview":
      return tt("wa.nav.overview", "Overview", "概览");
    case "apps":
      return tt("wa.nav.apps", "Apps & environments", "应用与环境");
    case "explore":
      return tt("wa.nav.explore", "Explore & generate", "探索生成");
    case "scripts":
      return tt("wa.nav.scripts", "Scripts", "脚本库");
    case "suites":
      return tt("wa.nav.suites", "Suites", "测试套件");
    case "runs":
      return tt("wa.nav.runs", "Executions", "执行记录");
    default:
      return key;
  }
}

export function AutomationSubnav() {
  const { tt } = useWaT();
  const pathname = usePathname() || "";
  return (
    <nav
      aria-label={tt("wa.nav.label", "Web automation sections", "Web 自动化导航")}
      className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border"
    >
      {AUTOMATION_SECTIONS.map((section) => {
        const active = "exact" in section && section.exact ? pathname === section.href : pathname.startsWith(section.href);
        const Icon = section.icon;
        return (
          <Link
            key={section.href}
            href={section.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "-mb-px flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-sm transition-colors",
              active
                ? "border-primary font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="h-4 w-4" />
            {sectionLabel(tt, section.key)}
          </Link>
        );
      })}
      <Link
        href="/settings/automation"
        className="-mb-px ml-auto flex items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm text-muted-foreground hover:text-foreground"
      >
        <Settings2 className="h-4 w-4" />
        {tt("wa.nav.settings", "Settings", "设置")}
      </Link>
    </nav>
  );
}

/** Warns when scripts cannot run yet (sandbox toolchain missing). */
export function SandboxBanner({ compact = false }: { compact?: boolean }) {
  const { tt } = useWaT();
  const [sandbox, setSandbox] = useState<SandboxStatus | null>(null);
  useEffect(() => {
    getWaSettings()
      .then((data) => setSandbox(data.sandbox))
      .catch(() => setSandbox(null));
  }, []);
  if (!sandbox || sandbox.typescript_ready || sandbox.python_ready) return null;
  return (
    <InlineAlert
      tone="warning"
      title={compact ? undefined : tt("wa.sandbox.notReadyTitle", "Execution environment not initialised", "执行环境尚未初始化")}
      action={
        <Link href="/settings/automation" className="text-sm font-medium underline">
          {tt("wa.sandbox.goSetup", "Initialise", "去初始化")}
        </Link>
      }
    >
      {tt(
        "wa.sandbox.notReady",
        "Scripts cannot run until the Playwright toolchain and browser are installed in the sandbox.",
        "沙箱中尚未安装 Playwright 工具链和浏览器，脚本暂时无法执行。",
      )}
    </InlineAlert>
  );
}

export function AutomationShell({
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
  /** Children manage their own scrolling (workbench / split views). */
  fullHeight?: boolean;
}) {
  const { tt } = useWaT();
  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <div className="shrink-0 space-y-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Globe className="h-3.5 w-3.5 text-primary" />
          <Link href="/automation" className="hover:text-foreground">
            {tt("Web Automation", "Web Automation", "Web 自动化")}
          </Link>
          {breadcrumb}
        </div>
        <AutomationSubnav />
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="truncate text-xl font-semibold">{title}</h1>
            {subtitle && <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      </div>
      <div className={cn("min-h-0 flex-1", fullHeight ? "flex flex-col overflow-hidden" : "overflow-y-auto pr-1")}>
        {children}
      </div>
    </div>
  );
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("rounded-xl border border-border bg-card p-4", className)}>{children}</div>;
}

export function StatCard({
  label,
  value,
  hint,
  tone,
  href,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "success" | "danger" | "warning";
  href?: string;
}) {
  const body = (
    <div className="rounded-xl border border-border bg-card p-4 transition-colors hover:border-primary/40">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p
        className={cn(
          "mt-1 text-2xl font-semibold tabular-nums",
          tone === "success" && "text-emerald-600 dark:text-emerald-400",
          tone === "danger" && "text-red-600 dark:text-red-400",
          tone === "warning" && "text-amber-600 dark:text-amber-400",
        )}
      >
        {value}
      </p>
      {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

// ---------------------------------------------------------------------------
// Data hooks
// ---------------------------------------------------------------------------

export function useApps() {
  const [apps, setApps] = useState<WaApp[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    try {
      setApps(await listApps());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  const envs = useMemo(() => apps.flatMap((app) => app.envs.map((env) => ({ ...env, appName: app.name }))), [apps]);
  return { apps, envs, loading, error, refresh };
}

/** Re-run ``fn`` every ``ms`` while ``active`` (cleared on unmount). */
export function usePolling(fn: () => void | Promise<void>, ms: number, active: boolean) {
  const ref = useRef(fn);
  useEffect(() => {
    ref.current = fn;
  });
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void ref.current(), ms);
    return () => clearInterval(timer);
  }, [ms, active]);
}

// ---------------------------------------------------------------------------
// Environment pickers
// ---------------------------------------------------------------------------

export type EnvWithApp = WaEnv & { appName: string };

export function envOptions(tt: WaT, envs: EnvWithApp[], { allowNone = true } = {}) {
  return [
    ...(allowNone ? [{ value: "", label: tt("wa.env.scriptDefault", "Script default / none", "脚本默认 / 不指定") }] : []),
    ...envs.map((env) => ({ value: String(env.id), label: `${env.appName} · ${env.name}` })),
  ];
}

export function credentialOptions(tt: WaT, env: WaEnv | undefined) {
  if (!env) return [{ value: "", label: tt("wa.cred.none", "No account", "不使用账号") }];
  return [
    { value: "", label: tt("wa.cred.default", "Default account", "默认账号") },
    ...env.credentials.map((cred) => ({
      value: String(cred.id),
      label: `${cred.label}${cred.username ? ` (${cred.username})` : ""}`,
    })),
  ];
}

// ---------------------------------------------------------------------------
// Run dialog — the single way to start an execution (R1)
// ---------------------------------------------------------------------------

export function RunDialog({
  open,
  onClose,
  scriptIds,
  defaultEnvId,
  title,
  onStarted,
}: {
  open: boolean;
  onClose: () => void;
  scriptIds: number[];
  defaultEnvId?: number | null;
  title?: string;
  /** Called with the new execution id; default navigates to its report. */
  onStarted?: (runId: string) => void;
}) {
  const { tt } = useWaT();
  const router = useRouter();
  const { envs } = useApps();
  const [envId, setEnvId] = useState("");
  const [credId, setCredId] = useState("");
  const [retries, setRetries] = useState("1");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (open) {
      setEnvId(defaultEnvId ? String(defaultEnvId) : "");
      setCredId("");
      setError("");
    }
  }, [open, defaultEnvId]);

  const env = envs.find((e) => String(e.id) === envId);

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const { run_id } = await createExecRun({
        script_ids: scriptIds,
        env_id: envId ? Number(envId) : null,
        credential_id: credId ? Number(credId) : null,
        retries: Number(retries),
        title: title ?? "",
      });
      onClose();
      if (onStarted) onStarted(run_id);
      else router.push(`/automation/runs/${run_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={tt("wa.run.title", "Run {{n}} script(s)", "执行 {{n}} 个脚本", { n: scriptIds.length })}
      description={tt(
        "wa.run.desc",
        "Runs in the isolated sandbox. Screenshots, video and a trace are kept for every failed attempt.",
        "在隔离沙箱中执行；每次失败的尝试都会保留截图、录像与 Trace。",
      )}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {tt("wa.common.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={start} loading={busy} icon={<Play className="h-4 w-4" />}>
            {tt("wa.run.start", "Start", "开始执行")}
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <div>
          <label className="mb-1 block text-sm font-medium">{tt("wa.run.env", "Environment", "执行环境")}</label>
          <Select
            aria-label={tt("wa.run.env", "Environment", "执行环境")}
            className="w-full"
            value={envId}
            onChange={(v) => {
              setEnvId(v);
              setCredId("");
            }}
            options={envOptions(tt, envs)}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            {env
              ? tt("wa.run.envHint", "BASE_URL = {{url}}", "BASE_URL = {{url}}", { url: env.base_url })
              : tt("wa.run.noEnvHint", "Each script runs against its own environment (or the URL written in it).", "每个脚本使用其所属环境（或脚本内写定的地址）。")}
          </p>
        </div>
        {env && env.login.mode !== "none" && (
          <div>
            <label className="mb-1 block text-sm font-medium">{tt("wa.run.account", "Test account", "测试账号")}</label>
            <Select
              aria-label={tt("wa.run.account", "Test account", "测试账号")}
              className="w-full"
              value={credId}
              onChange={setCredId}
              options={credentialOptions(tt, env)}
            />
          </div>
        )}
        <div>
          <label className="mb-1 block text-sm font-medium">{tt("wa.run.retries", "Retries on failure", "失败重试次数")}</label>
          <Select
            aria-label={tt("wa.run.retries", "Retries on failure", "失败重试次数")}
            className="w-full"
            value={retries}
            onChange={setRetries}
            options={["0", "1", "2", "3"].map((n) => ({ value: n, label: n }))}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            {tt("wa.run.retriesHint", "A script that fails then passes on retry is marked flaky.", "失败后重试通过的脚本会被标记为“不稳定”。")}
          </p>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

/** Tag pills (compact, wraps). */
export function TagList({ tags, onClick }: { tags: string[]; onClick?: (tag: string) => void }) {
  if (!tags.length) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {tags.map((tag) => (
        <button
          key={tag}
          type="button"
          disabled={!onClick}
          onClick={(e) => {
            e.stopPropagation();
            e.preventDefault();
            onClick?.(tag);
          }}
          className="rounded-md bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground enabled:hover:bg-primary/10 enabled:hover:text-primary"
        >
          #{tag}
        </button>
      ))}
    </span>
  );
}
