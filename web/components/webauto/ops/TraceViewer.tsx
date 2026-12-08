"use client";

/**
 * In-app Playwright trace viewer (R3).
 *
 * The backend parses ``trace.zip`` into a compact JSON (actions with the
 * nearest screencast frame, failed-first network log, console). This view is a
 * timeline: pick an action → see the page as it was right after it, with the
 * action's selector and error. Download the zip for the full official viewer.
 */
import { useEffect, useMemo, useState } from "react";
import { AlertCircle, Download, Globe, Terminal } from "lucide-react";

import { InlineAlert, Skeleton, cn } from "@/shared/ui";
import { artifactUrl, getTrace, traceResourceUrl, type TraceData } from "@/lib/webauto-ops-api";
import { useWaT } from "./i18n";
import { stripAnsi } from "./shared";

export function TraceViewer({ runId, itemId, name }: { runId: string; itemId: number; name: string }) {
  const { tt } = useWaT();
  const [trace, setTrace] = useState<TraceData | null>(null);
  const [error, setError] = useState("");
  const [active, setActive] = useState(0);
  const [panel, setPanel] = useState<"network" | "console">("network");

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset when the trace changes
    setTrace(null);
    setError("");
    getTrace(runId, itemId, name)
      .then((data) => {
        setTrace(data);
        // Open on the first failing action — that is what the user came for.
        const failing = data.actions.findIndex((a) => a.error);
        setActive(failing >= 0 ? failing : Math.max(0, data.actions.length - 1));
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [runId, itemId, name]);

  const action = trace?.actions[active];
  // Assertions and hooks carry no snapshot: show the nearest earlier frame.
  const frameStep = useMemo(() => {
    if (!trace) return -1;
    for (let i = active; i >= 0; i--) if (trace.actions[i]?.frame) return i;
    return -1;
  }, [trace, active]);
  const frameUrl = useMemo(() => {
    const frame = frameStep >= 0 ? trace?.actions[frameStep]?.frame : "";
    return frame ? traceResourceUrl(runId, itemId, name, frame) : "";
  }, [trace, frameStep, runId, itemId, name]);

  if (error) return <InlineAlert tone="danger">{error}</InlineAlert>;
  if (!trace) return <Skeleton className="h-80 rounded-lg" />;

  const failedRequests = trace.network.filter((n) => (n.status ?? 0) >= 400 || n.status == null || n.status === -1).length;
  const consoleErrors = trace.console.filter((c) => c.type === "error" || c.type === "pageerror").length;

  return (
    <div className="space-y-3">
      <div className="grid gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <ol className="max-h-[440px] overflow-y-auto rounded-lg border border-border text-xs">
          {trace.actions.map((a, i) => (
            <li key={a.id}>
              <button
                type="button"
                onClick={() => setActive(i)}
                className={cn(
                  "flex w-full items-start gap-2 border-b border-border px-2.5 py-1.5 text-left last:border-b-0",
                  i === active ? "bg-primary/10" : "hover:bg-muted/50",
                  a.error && "text-red-600 dark:text-red-400",
                )}
              >
                <span className="w-5 shrink-0 text-right tabular-nums text-muted-foreground">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{a.title}</span>
                  {a.selector && <span className="block truncate font-mono text-[11px] text-muted-foreground">{a.selector}</span>}
                </span>
                <span className="shrink-0 tabular-nums text-muted-foreground">{a.duration_ms != null ? `${Math.round(a.duration_ms)}ms` : "—"}</span>
              </button>
            </li>
          ))}
        </ol>
        <div className="space-y-2">
          {action?.error && (
            <div className="flex gap-2 rounded-lg border border-red-500/30 bg-red-500/5 p-2 text-xs text-red-700 dark:text-red-300">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <pre className="whitespace-pre-wrap break-words font-mono">{stripAnsi(action.error)}</pre>
            </div>
          )}
          <div className="flex min-h-60 items-center justify-center overflow-hidden rounded-lg border border-border bg-muted/30">
            {frameUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={frameUrl} alt={action?.title ?? ""} className="max-h-[400px] w-full object-contain" />
            ) : (
              <p className="p-6 text-xs text-muted-foreground">{tt("wa.trace.noFrame", "No screenshot for this step.", "该步骤没有截图。")}</p>
            )}
          </div>
          <p className="text-[11px] text-muted-foreground">
            {tt("wa.trace.frameHint", "Page right after step {{n}} (+{{t}}ms).", "第 {{n}} 步执行后的页面（+{{t}}ms）。", { n: frameStep + 1, t: Math.round(trace.actions[frameStep]?.offset_ms ?? 0) })}
          </p>
        </div>
      </div>

      <div className="rounded-lg border border-border">
        <div className="flex items-center gap-1 border-b border-border px-2 text-xs">
          <button type="button" onClick={() => setPanel("network")} className={cn("-mb-px flex items-center gap-1 border-b-2 px-2 py-1.5", panel === "network" ? "border-primary font-medium" : "border-transparent text-muted-foreground")}>
            <Globe className="h-3.5 w-3.5" />
            {tt("wa.trace.network", "Network", "网络")} ({trace.network_total})
            {failedRequests > 0 && <span className="text-red-600">· {failedRequests} ✗</span>}
          </button>
          <button type="button" onClick={() => setPanel("console")} className={cn("-mb-px flex items-center gap-1 border-b-2 px-2 py-1.5", panel === "console" ? "border-primary font-medium" : "border-transparent text-muted-foreground")}>
            <Terminal className="h-3.5 w-3.5" />
            {tt("wa.trace.console", "Console", "控制台")} ({trace.console.length})
            {consoleErrors > 0 && <span className="text-red-600">· {consoleErrors} ✗</span>}
          </button>
          <a href={artifactUrl(runId, itemId, name)} download className="ml-auto flex items-center gap-1 py-1.5 text-primary hover:underline">
            <Download className="h-3.5 w-3.5" />
            trace.zip
          </a>
        </div>
        <div className="max-h-56 overflow-y-auto font-mono text-[11px]">
          {panel === "network" &&
            (trace.network.length === 0 ? (
              <p className="p-3 text-muted-foreground">{tt("wa.trace.noNetwork", "No requests recorded.", "没有记录到请求。")}</p>
            ) : (
              <table className="w-full">
                <tbody>
                  {trace.network.map((n, i) => {
                    const bad = (n.status ?? 0) >= 400 || n.status == null || n.status === -1;
                    return (
                      <tr key={i} className={cn("border-b border-border/60", bad && "text-red-600 dark:text-red-400")}>
                        <td className="px-2 py-0.5">{n.method}</td>
                        <td className="px-2 py-0.5 tabular-nums">{n.status ?? "—"}</td>
                        <td className="max-w-0 truncate px-2 py-0.5" title={n.url}>{n.url}</td>
                        <td className="whitespace-nowrap px-2 py-0.5 text-right tabular-nums text-muted-foreground">{Math.round(n.time_ms)}ms</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ))}
          {panel === "console" &&
            (trace.console.length === 0 ? (
              <p className="p-3 text-muted-foreground">{tt("wa.trace.noConsole", "Console was clean.", "控制台没有输出。")}</p>
            ) : (
              <ul>
                {trace.console.map((c, i) => (
                  <li key={i} className={cn("border-b border-border/60 px-2 py-0.5", (c.type === "error" || c.type === "pageerror") && "text-red-600 dark:text-red-400", c.type === "warning" && "text-amber-600")}>
                    <span className="mr-2 text-muted-foreground">[{c.type}]</span>
                    {c.text}
                  </li>
                ))}
              </ul>
            ))}
        </div>
      </div>
    </div>
  );
}
