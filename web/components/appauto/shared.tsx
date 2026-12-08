"use client";

/**
 * Shared building blocks for App automation (App 自动化 — port of 但问智测 mobile testing):
 * page shell + sub-navigation, status chips, the authenticated image used for
 * screenshots, and a small data-loading hook.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  Bug,
  FolderGit2,
  Joystick,
  PlayCircle,
  ShoppingBag,
  Smartphone,
  Loader2,
  CheckCircle2,
  XCircle,
  Clock,
  Ban,
  TriangleAlert,
  CircleDashed,
} from "lucide-react";

import { Select, StatusChip, cn, type SelectProps, type StatusTone } from "@/shared/ui";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { aaBlob, errText } from "@/lib/appauto-api";

export { Card, StatCard, usePolling } from "@/components/webauto/ops/shared";
export { useWaT };
export type { WaT };

// ---------------------------------------------------------------------------
// Shell
// ---------------------------------------------------------------------------

export const APP_SECTIONS = [
  { href: "/app-automation", key: "overview", icon: Activity, exact: true },
  { href: "/app-automation/devices", key: "devices", icon: Smartphone },
  { href: "/app-automation/projects", key: "projects", icon: FolderGit2 },
  { href: "/app-automation/session", key: "session", icon: Joystick },
  { href: "/app-automation/runs", key: "runs", icon: PlayCircle },
  { href: "/app-automation/findings", key: "findings", icon: Bug },
  { href: "/app-automation/range", key: "range", icon: ShoppingBag },
] as const;

export function appSectionLabel(tt: WaT, key: string): string {
  switch (key) {
    case "overview":
      return tt("ap.nav.overview", "Overview", "概览");
    case "devices":
      return tt("ap.nav.devices", "Computers & devices", "电脑与设备");
    case "projects":
      return tt("ap.nav.projects", "Test projects", "测试项目");
    case "session":
      return tt("ap.nav.session", "Device session", "设备会话");
    case "runs":
      return tt("ap.nav.runs", "Executions", "执行记录");
    case "findings":
      return tt("ap.nav.findings", "Findings", "问题");
    case "range":
      return tt("ap.nav.range", "Practice app", "靶场应用");
    default:
      return key;
  }
}

export function AppSubnav() {
  const { tt } = useWaT();
  const pathname = usePathname() || "";
  return (
    <nav
      aria-label={tt("ap.nav.label", "App automation sections", "App 自动化导航")}
      className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border"
    >
      {APP_SECTIONS.map((section) => {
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
            {appSectionLabel(tt, section.key)}
          </Link>
        );
      })}
    </nav>
  );
}

export function AppShell({
  title,
  subtitle,
  actions,
  children,
  breadcrumb,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  breadcrumb?: ReactNode;
}) {
  const { tt } = useWaT();
  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <div className="shrink-0 space-y-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Smartphone className="h-3.5 w-3.5 text-primary" />
          <Link href="/app-automation" className="hover:text-foreground">
            {tt("ap.title", "App Automation", "App 自动化")}
          </Link>
          {breadcrumb}
        </div>
        <AppSubnav />
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="truncate text-xl font-semibold">{title}</h1>
            {subtitle && <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto pr-1">{children}</div>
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

/** ``Select`` with the required accessible name defaulted from the placeholder / first option. */
export function Pick(props: Omit<SelectProps, "aria-label"> & { label?: string }) {
  const { label, ...rest } = props;
  const name = label || rest.placeholder || (typeof rest.options[0]?.label === "string" ? (rest.options[0].label as string) : "") || "select";
  return <Select {...(rest as Omit<SelectProps, "aria-label">)} aria-label={name} />;
}

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

/** Backend timestamps are ISO-8601 UTC strings (``2026-11-12T08:00:00Z``). */
export function fmtAt(iso: string | null | undefined, lang = "zh"): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const diff = (Date.now() - d.getTime()) / 1000;
  const zh = lang.startsWith("zh");
  if (diff >= 0 && diff < 60) return zh ? "刚刚" : "just now";
  if (diff >= 0 && diff < 3600) return zh ? `${Math.floor(diff / 60)} 分钟前` : `${Math.floor(diff / 60)} min ago`;
  return d.toLocaleString(zh ? "zh-CN" : "en-US", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function fmtMs(ms: number | null | undefined): string {
  if (!ms && ms !== 0) return "—";
  if (ms < 1000) return `${ms} ms`;
  const s = Math.round(ms / 100) / 10;
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  return `${m} m ${Math.round(s % 60)} s`;
}

export function fmtSize(n: number | null | undefined): string {
  if (!n) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

// ---------------------------------------------------------------------------
// Status chips
// ---------------------------------------------------------------------------

const RUN_TONES: Record<string, StatusTone> = {
  queued: "neutral",
  running: "info",
  passed: "success",
  flaky: "warning",
  failed: "danger",
  error: "danger",
  canceled: "neutral",
  skipped: "neutral",
};

export function runStatusLabel(tt: WaT, status: string): string {
  switch (status) {
    case "queued":
      return tt("ap.status.queued", "Queued", "排队中");
    case "running":
      return tt("ap.status.running", "Running", "执行中");
    case "passed":
      return tt("ap.status.passed", "Passed", "通过");
    case "flaky":
      return tt("ap.status.flaky", "Flaky", "重试后通过");
    case "failed":
      return tt("ap.status.failed", "Failed", "失败");
    case "error":
      return tt("ap.status.error", "Error", "出错");
    case "canceled":
      return tt("ap.status.canceled", "Canceled", "已取消");
    case "skipped":
      return tt("ap.status.skipped", "Skipped", "跳过");
    default:
      return status || "—";
  }
}

function runIcon(status: string) {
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
    case "canceled":
      return <Ban className={cls} />;
    case "failed":
    case "error":
      return <XCircle className={cls} />;
    default:
      return <CircleDashed className={cls} />;
  }
}

export function RunStatusChip({ status, className }: { status: string; className?: string }) {
  const { tt } = useWaT();
  return (
    <StatusChip tone={RUN_TONES[status] ?? "neutral"} icon={runIcon(status)} className={className}>
      {runStatusLabel(tt, status)}
    </StatusChip>
  );
}

const DEVICE_TONES: Record<string, StatusTone> = { online: "success", busy: "info", unauthorized: "warning", offline: "neutral" };

export function DeviceStateChip({ state }: { state: string }) {
  const { tt } = useWaT();
  const label =
    state === "online"
      ? tt("ap.dev.online", "Idle", "空闲")
      : state === "busy"
        ? tt("ap.dev.busy", "Busy", "执行中")
        : state === "unauthorized"
          ? tt("ap.dev.unauthorized", "Allow USB debugging on the phone", "等手机上点允许")
          : tt("ap.dev.offline", "Offline", "离线");
  return <StatusChip tone={DEVICE_TONES[state] ?? "neutral"}>{label}</StatusChip>;
}

export function NodeOnlineChip({ online }: { online: boolean }) {
  const { tt } = useWaT();
  return <StatusChip tone={online ? "success" : "neutral"}>{online ? tt("ap.node.online", "Online", "在线") : tt("ap.node.offline", "Offline", "离线")}</StatusChip>;
}

export function Totals({ totals }: { totals: { total?: number; passed?: number; failed?: number; flaky?: number; skipped?: number } | null | undefined }) {
  const { tt } = useWaT();
  if (!totals || !totals.total) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-xs tabular-nums">
      <span>{tt("ap.totals.total", "{{n}} flows", "{{n}} 条", { n: totals.total })}</span>
      <span className="text-emerald-600 dark:text-emerald-400">✓ {totals.passed ?? 0}</span>
      {(totals.failed ?? 0) > 0 && <span className="text-red-600 dark:text-red-400">✗ {totals.failed}</span>}
      {(totals.flaky ?? 0) > 0 && <span className="text-amber-600 dark:text-amber-400">~ {totals.flaky}</span>}
      {(totals.skipped ?? 0) > 0 && <span className="text-muted-foreground">− {totals.skipped}</span>}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Data helpers
// ---------------------------------------------------------------------------

/** Load once on mount (and on ``reload()``); keeps the last good value while reloading. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const ref = useRef(fn);
  ref.current = fn;
  const reload = useCallback(async () => {
    try {
      const v = await ref.current();
      setData(v);
      setError("");
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    setLoading(true);
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, loading, reload, setData };
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** Screenshot that needs the session cookie / workspace scope: fetched as a blob. */
export function AuthImage({ path, alt = "", className, onClick }: { path: string; alt?: string; className?: string; onClick?: (url: string) => void }) {
  const [res, setRes] = useState<{ path: string; url: string; failed: boolean }>({ path: "", url: "", failed: false });
  useEffect(() => {
    let alive = true;
    let made = "";
    aaBlob(path)
      .then((b) => {
        if (!alive) return;
        made = URL.createObjectURL(b);
        setRes({ path, url: made, failed: false });
      })
      .catch(() => alive && setRes({ path, url: "", failed: true }));
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [path]);
  const cur = res.path === path ? res : { url: "", failed: false };
  if (cur.failed) return <div className={cn("flex items-center justify-center bg-muted text-xs text-muted-foreground", className)}>×</div>;
  if (!cur.url) return <div className={cn("flex items-center justify-center bg-muted", className)}><Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /></div>;
  const url = cur.url;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={alt} className={cn(className, onClick && "cursor-zoom-in")} onClick={onClick ? () => onClick(url) : undefined} />;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">{children}</div>;
}

export function Toast({ msg, tone = "info", onDone }: { msg: string; tone?: "info" | "danger" | "success"; onDone: () => void }) {
  useEffect(() => {
    if (!msg) return;
    const t = setTimeout(onDone, 3500);
    return () => clearTimeout(t);
  }, [msg, onDone]);
  if (!msg) return null;
  return (
    <div
      role="status"
      className={cn(
        "fixed bottom-6 right-6 z-[100] max-w-md rounded-lg border px-4 py-2 text-sm shadow-lg",
        tone === "danger" ? "border-destructive/30 bg-destructive/10 text-destructive" : tone === "success" ? "border-success/30 bg-success-surface text-success-foreground" : "border-border bg-card",
      )}
    >
      {msg}
    </div>
  );
}

/** Tiny toast state helper: ``const [toast, show] = useToast()`` → ``show("...", "danger")``. */
export function useToast(): [ReactNode, (msg: string, tone?: "info" | "danger" | "success") => void] {
  const [state, setState] = useState<{ msg: string; tone: "info" | "danger" | "success" }>({ msg: "", tone: "info" });
  const done = useCallback(() => setState({ msg: "", tone: "info" }), []);
  const show = useCallback((msg: string, tone: "info" | "danger" | "success" = "info") => setState({ msg, tone }), []);
  return [<Toast key="t" msg={state.msg} tone={state.tone} onDone={done} />, show];
}
