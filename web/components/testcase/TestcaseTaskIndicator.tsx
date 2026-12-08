"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Clock, Loader2, RotateCcw, X, XCircle } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import { notify } from "@/lib/notifications";
import { cancelTestcaseTask, listTestcaseTasks, retryTestcaseTask } from "@/lib/testcase-api";
import type { TestcaseTask } from "@/lib/testcase-types";

const POLL_RUNNING_MS = 5_000;
const POLL_IDLE_MS = 30_000;

export function taskHref(task: TestcaseTask): string {
  // Wiki builds live on the wiki page; running/queued tasks re-attach to the
  // live view; a finished analysis deep-links into the review workbench, a
  // finished generation into the case library.
  if (task.kind === "wiki") return "/wiki";
  if (task.status === "running" || task.status === "queued")
    return `/test-design?task=${encodeURIComponent(task.id)}`;
  if (task.kind === "analyze") {
    const batchId = (task.summary?.payload as Record<string, unknown> | undefined)
      ?.analysis_batch_id;
    return batchId
      ? `/test-points?batch=${encodeURIComponent(String(batchId))}`
      : "/test-points";
  }
  return "/cases";
}

/**
 * Global testcase task indicator — a floating pill on workspace pages that
 * shows in-flight analysis/generation runs (they live server-side in the
 * task registry and survive page navigation). Expands to a small recent-run
 * list on click.
 */
export default function TestcaseTaskIndicator() {
  const { t } = useTranslation();
  const [tasks, setTasks] = useState<TestcaseTask[]>([]);
  const [running, setRunning] = useState(0);
  const [queued, setQueued] = useState(0);
  const [open, setOpen] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Last known status per task id — drives the completion toasts. */
  const prevStatusRef = useRef<Map<string, string>>(new Map());

  const poll = useCallback(async () => {
    try {
      const data = await listTestcaseTasks(10);
      // Notify on transitions into a terminal state. Tasks the indicator has
      // never seen (first poll after page load) stay silent — the toast is
      // for work the user kicked off and walked away from, not history.
      for (const task of data.tasks) {
        const prev = prevStatusRef.current.get(task.id);
        const wasActive = prev === "running" || prev === "queued";
        if (wasActive && task.status === "completed") {
          notify(
            t("testcase.taskDoneToast", {
              defaultValue: "Task finished: {{objective}}",
              objective: task.objective || task.id,
            }),
            { tone: "success" },
          );
        } else if (wasActive && task.status === "failed") {
          notify(
            t("testcase.taskFailedToast", {
              defaultValue: "Task failed: {{objective}}",
              objective: task.objective || task.id,
            }),
            { tone: "error", durationMs: 6000 },
          );
        }
      }
      prevStatusRef.current = new Map(data.tasks.map((task) => [task.id, task.status]));
      setTasks(data.tasks);
      setRunning(data.running);
      const queuedCount = data.tasks.filter((task) => task.status === "queued").length;
      setQueued(queuedCount);
      return data.running + queuedCount;
    } catch {
      return 0;
    }
  }, [t]);

  useEffect(() => {
    let cancelled = false;
    const loop = async () => {
      const active = await poll();
      if (cancelled) return;
      timerRef.current = setTimeout(
        () => void loop(),
        active > 0 ? POLL_RUNNING_MS : POLL_IDLE_MS,
      );
    };
    void loop();
    return () => {
      cancelled = true;
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [poll]);

  if (running === 0 && queued === 0 && tasks.length === 0) return null;

  return (
    <div className="fixed bottom-4 right-4 z-40 flex flex-col items-end gap-2">
      {open && tasks.length > 0 && (
        <div className="w-80 overflow-hidden rounded-2xl border border-border bg-card shadow-lg">
          <p className="border-b border-border px-3 py-2 text-xs font-medium text-foreground">
            {t("testcase.tasksTitle", { defaultValue: "Task Center" })}
          </p>
          <ul className="max-h-72 overflow-y-auto">
            {tasks.map((task) => (
              <li key={task.id} className="group flex items-center">
                <Link
                  href={taskHref(task)}
                  onClick={() => setOpen(false)}
                  className="flex min-w-0 flex-1 items-center gap-2 px-3 py-2 text-xs transition-colors hover:bg-muted"
                >
                  {task.status === "running" ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden />
                  ) : task.status === "queued" ? (
                    <Clock className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                  ) : task.status === "completed" ? (
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-success" aria-hidden />
                  ) : (
                    <XCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden />
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-foreground">
                      {task.objective || task.id}
                    </span>
                    <span className="text-[10px] text-muted-foreground">
                      {t(`testcase.taskKind.${task.kind}`, { defaultValue: task.kind })}
                      {" · "}
                      {task.status === "queued"
                        ? t("testcase.taskStatus.queued", { defaultValue: "Queued" })
                        : task.status === "running"
                        ? t("testcase.taskProgress", {
                            defaultValue: "Running · {{cases}} cases / {{points}} test points",
                            cases: task.progress?.cases ?? 0,
                            points: task.progress?.points ?? 0,
                          })
                        : t(`testcase.taskStatus.${task.status}`, {
                            defaultValue: task.status,
                          })}
                    </span>
                    {task.status === "failed" && task.error ? (
                      <span className="block truncate text-[10px] text-destructive">
                        {task.error}
                      </span>
                    ) : null}
                  </span>
                </Link>
                {(task.status === "running" || task.status === "queued") && (
                  <button
                    type="button"
                    onClick={() => {
                      void cancelTestcaseTask(task.id)
                        .then(() => poll())
                        .catch(() => {});
                    }}
                    className="mr-2 shrink-0 rounded-lg p-1 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
                    aria-label={t("testcase.cancelTask", { defaultValue: "Cancel task" })}
                    title={t("testcase.cancelTask", { defaultValue: "Cancel task" })}
                  >
                    <X className="h-3.5 w-3.5" aria-hidden />
                  </button>
                )}
                {(task.status === "failed" || task.status === "cancelled") && (
                  <button
                    type="button"
                    onClick={() => {
                      void retryTestcaseTask(task.id)
                        .then(() => poll())
                        .catch(() => {});
                    }}
                    className="mr-2 shrink-0 rounded-lg p-1 text-muted-foreground transition-colors hover:bg-primary/10 hover:text-primary"
                    aria-label={t("testcase.retryTask", { defaultValue: "Retry task" })}
                    title={t("testcase.retryTask", { defaultValue: "Retry task" })}
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "flex items-center gap-2 rounded-full border border-border bg-card px-3.5 py-2 text-xs font-medium shadow-lg transition-colors hover:bg-muted",
          running + queued > 0 ? "text-primary" : "text-muted-foreground",
        )}
      >
        {running + queued > 0 ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
        ) : (
          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />
        )}
        {running + queued > 0
          ? t("testcase.tasksRunning", {
              defaultValue: "{{count}} tasks running",
              count: running + queued,
            })
          : t("testcase.tasksIdle", { defaultValue: "Task Center" })}
      </button>
    </div>
  );
}
