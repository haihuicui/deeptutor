"use client";

/**
 * `/automation/scripts/[id]` — one script as a versioned asset (X6, S2).
 *
 * Main column: code (view / edit with a version note), version history with a
 * diff against the current content and one-click restore, and this script's
 * executions. Side column: app / environment / tags, stability, provenance.
 * AI repair shows the proposed fix as a diff; applying it creates a "repair"
 * version, and the user re-runs to confirm — nothing is trusted silently.
 */
import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Archive, ArchiveRestore, ChevronRight, Download, History, Pencil, Play, Save, Sparkles, X } from "lucide-react";

import { Button, Dialog, EmptyState, InlineAlert, Select, Skeleton, StatusChip, cn, FORM_INPUT_CLASS } from "@/shared/ui";
import { repairScript, scriptExportUrl, updateScript, type RepairSuggestion } from "@/lib/webauto-api";
import {
  getScript,
  getStability,
  listExecRuns,
  listScriptVersions,
  restoreScriptVersion,
  setScriptMeta,
  type ExecRun,
  type ScriptVersion,
} from "@/lib/webauto-ops-api";
import type { WebScript } from "@/lib/webauto-types";
import { useWaT, type WaT } from "./i18n";
import {
  AutomationShell,
  Card,
  ExecStatusChip,
  RunDialog,
  ScriptStatusChip,
  SelfTestChip,
  StabilityStrip,
  TagList,
  envOptions,
  fmtDuration,
  fmtTime,
  runDuration,
  triggerLabel,
  useApps,
} from "./shared";

const MonacoCodeEditor = dynamic(() => import("@/components/common/MonacoCodeEditor").then((m) => m.MonacoCodeEditor), { ssr: false });
const MonacoDiffViewer = dynamic(() => import("@/components/common/MonacoCodeEditor").then((m) => m.MonacoDiffViewer), { ssr: false });

type Tab = "code" | "versions" | "runs";

function versionSourceLabel(tt: WaT, source: string) {
  switch (source) {
    case "generated":
      return tt("wa.ver.generated", "AI generated", "AI 生成");
    case "edit":
      return tt("wa.ver.edit", "Manual edit", "手动编辑");
    case "repair":
      return tt("wa.ver.repair", "AI repair", "AI 修复");
    case "restore":
      return tt("wa.ver.restore", "Restored", "版本恢复");
    case "manual":
      return tt("wa.ver.manual", "Created manually", "手动创建");
    default:
      return source;
  }
}

function RepairDialog({
  script,
  open,
  onClose,
  onApplied,
  from,
}: {
  script: WebScript;
  open: boolean;
  onClose: () => void;
  onApplied: () => void;
  from?: { run_id: string; item_id: number };
}) {
  const { tt } = useWaT();
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState<RepairSuggestion | null>(null);
  const [error, setError] = useState("");
  const [applying, setApplying] = useState(false);

  const fromRun = from?.run_id;
  const fromItem = from?.item_id;
  useEffect(() => {
    if (!open) return;
    let alive = true;
    setSuggestion(null);
    setError("");
    setLoading(true);
    repairScript(script.id, fromRun && fromItem != null ? { run_id: fromRun, item_id: fromItem } : {})
      .then((s) => alive && setSuggestion(s))
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [open, script.id, fromRun, fromItem]);

  const apply = async () => {
    if (!suggestion) return;
    setApplying(true);
    try {
      await updateScript(script.id, {
        content: suggestion.content,
        version_source: "repair",
        version_notes: suggestion.notes.slice(0, 500),
      });
      onApplied();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setApplying(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="xl"
      busy={applying}
      title={tt("wa.repair.title", "AI repair proposal", "AI 修复建议")}
      description={tt("wa.repair.desc", "Based on the latest failure's error, log and page snapshot. Review the diff — applying saves a new version as a draft.", "依据最近一次失败的错误、日志与页面快照生成。请审阅差异——应用后会保存为新版本（草稿）。")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button onClick={apply} loading={applying} disabled={!suggestion} icon={<Sparkles className="h-4 w-4" />}>
            {tt("wa.repair.apply", "Apply as new version", "应用为新版本")}
          </Button>
        </div>
      }
    >
      {loading && (
        <div className="space-y-2">
          <p className="text-sm text-muted-foreground">{tt("wa.repair.loading", "Analysing the failure…", "正在分析失败原因…")}</p>
          <Skeleton className="h-72 rounded-lg" />
        </div>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {suggestion && (
        <div className="space-y-3">
          {suggestion.notes && <p className="whitespace-pre-wrap text-sm">{suggestion.notes}</p>}
          {suggestion.issues.length > 0 && (
            <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
              {suggestion.issues.map((issue, i) => (
                <li key={i}>{issue}</li>
              ))}
            </ul>
          )}
          <div className="overflow-hidden rounded-lg border border-border">
            <MonacoDiffViewer original={script.content} modified={suggestion.content} language={script.language} height={420} />
          </div>
        </div>
      )}
    </Dialog>
  );
}

export { RepairDialog };

export default function ScriptDetailPage({ scriptId }: { scriptId: number }) {
  const { tt, lang } = useWaT();
  const { apps, envs } = useApps();
  const [script, setScript] = useState<WebScript | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("code");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [versions, setVersions] = useState<ScriptVersion[]>([]);
  const [compare, setCompare] = useState<ScriptVersion | null>(null);
  const [runs, setRuns] = useState<ExecRun[]>([]);
  const [stability, setStability] = useState<{ recent: string[]; pass_rate: number | null; flaky: number } | null>(null);
  const [runOpen, setRunOpen] = useState(false);
  const [repairOpen, setRepairOpen] = useState(false);
  const [tagInput, setTagInput] = useState("");
  const [metaOpen, setMetaOpen] = useState(false);
  const [meta, setMeta] = useState({ title: "", module: "", notes: "" });

  const load = useCallback(async () => {
    try {
      const s = await getScript(scriptId);
      setScript(s);
      setError("");
      getStability([scriptId]).then((st) => setStability(st[String(scriptId)] ?? null)).catch(() => undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [scriptId]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (tab === "versions") listScriptVersions(scriptId).then(setVersions).catch(() => undefined);
    if (tab === "runs") listExecRuns({ script_id: scriptId, limit: 50 }).then((d) => setRuns(d.runs)).catch(() => undefined);
  }, [tab, scriptId, script?.version]);

  if (error && !script) {
    return (
      <AutomationShell title={tt("wa.script.notFound", "Script not found", "脚本不存在")}>
        <InlineAlert tone="danger">{error}</InlineAlert>
      </AutomationShell>
    );
  }
  if (!script) {
    return (
      <AutomationShell title="…">
        <Skeleton className="h-96 rounded-xl" />
      </AutomationShell>
    );
  }

  const env = envs.find((e) => e.id === script.env_id);
  const app = apps.find((a) => a.id === script.app_id);

  const save = async () => {
    setSaving(true);
    try {
      await updateScript(script.id, { content: draft, version_notes: note.trim() });
      setEditing(false);
      setNote("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const changeEnv = async (value: string) => {
    const target = envs.find((e) => String(e.id) === value);
    await setScriptMeta(script.id, { env_id: target?.id ?? null, app_id: target?.app_id ?? script.app_id ?? null }).catch(() => undefined);
    load();
  };

  const addTag = async () => {
    const extra = tagInput.split(/[,，\s]+/).map((t) => t.trim()).filter(Boolean);
    if (!extra.length) return;
    await setScriptMeta(script.id, { tags: [...new Set([...script.tags, ...extra])] }).catch(() => undefined);
    setTagInput("");
    load();
  };

  const removeTag = async (tag: string) => {
    await setScriptMeta(script.id, { tags: script.tags.filter((t) => t !== tag) }).catch(() => undefined);
    load();
  };

  const lastFailed = script.status === "failed" || (stability?.recent.at(-1) ?? "") === "failed";

  return (
    <AutomationShell
      breadcrumb={
        <>
          <ChevronRight className="h-3 w-3" />
          <Link href="/automation/scripts" className="hover:text-foreground">{tt("wa.nav.scripts", "Scripts", "脚本库")}</Link>
          <ChevronRight className="h-3 w-3" />
          <span className="max-w-60 truncate">{script.title}</span>
        </>
      }
      title={
        <span className="flex items-center gap-2">
          {script.title || `#${script.id}`}
          <button type="button" aria-label={tt("wa.common.edit", "Edit", "编辑")} className="text-muted-foreground hover:text-foreground" onClick={() => { setMeta({ title: script.title, module: script.module, notes: script.notes }); setMetaOpen(true); }}>
            <Pencil className="h-4 w-4" />
          </button>
        </span>
      }
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <ScriptStatusChip status={script.status} />
          <SelfTestChip status={script.self_test_status} note={script.self_test_note} />
          <StatusChip tone="neutral">v{script.version}</StatusChip>
          <code className="text-xs">{script.language}</code>
          {script.module && <span className="text-xs">· {script.module}</span>}
        </span>
      }
      actions={
        <>
          {lastFailed && (
            <Button size="sm" variant="secondary" icon={<Sparkles className="h-4 w-4" />} onClick={() => setRepairOpen(true)}>
              {tt("wa.script.repair", "AI repair", "AI 修复")}
            </Button>
          )}
          <a href={scriptExportUrl(script.id)} download>
            <Button size="sm" variant="ghost" icon={<Download className="h-4 w-4" />}>{tt("wa.scripts.export", "Export", "导出")}</Button>
          </a>
          <Button
            size="sm"
            variant="ghost"
            icon={script.status === "archived" ? <ArchiveRestore className="h-4 w-4" /> : <Archive className="h-4 w-4" />}
            onClick={async () => {
              await updateScript(script.id, { status: script.status === "archived" ? "draft" : "archived" });
              load();
            }}
          >
            {script.status === "archived" ? tt("wa.script.unarchive", "Unarchive", "取消归档") : tt("wa.scripts.archive", "Archive", "归档")}
          </Button>
          <Button size="sm" icon={<Play className="h-4 w-4" />} onClick={() => setRunOpen(true)} disabled={editing}>
            {tt("wa.scripts.run", "Run", "执行")}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_280px]">
        <div className="min-w-0 space-y-3">
          <div className="flex items-center gap-1 border-b border-border">
            {(
              [
                ["code", tt("wa.script.code", "Code", "代码")],
                ["versions", tt("wa.script.versions", "Versions", "版本历史")],
                ["runs", tt("wa.script.runs", "Executions", "执行记录")],
              ] as Array<[Tab, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={cn("-mb-px border-b-2 px-3 py-2 text-sm", tab === key ? "border-primary font-medium" : "border-transparent text-muted-foreground hover:text-foreground")}
              >
                {label}
              </button>
            ))}
          </div>

          {error && <InlineAlert tone="danger">{error}</InlineAlert>}

          {tab === "code" && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-xs text-muted-foreground">
                  {tt("wa.script.envHint", "Runs with BASE_URL and the environment variables of the chosen environment.", "执行时注入所选环境的 BASE_URL 与环境变量。")}
                </p>
                {editing ? (
                  <div className="flex items-center gap-2">
                    <input className={cn(FORM_INPUT_CLASS, "w-64 py-1 text-xs")} value={note} onChange={(e) => setNote(e.target.value)} placeholder={tt("wa.script.notePh", "What changed? (version note)", "修改说明（版本备注）")} />
                    <Button size="sm" variant="ghost" icon={<X className="h-3.5 w-3.5" />} onClick={() => setEditing(false)}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
                    <Button size="sm" icon={<Save className="h-3.5 w-3.5" />} loading={saving} disabled={draft === script.content} onClick={save}>{tt("wa.common.save", "Save", "保存")}</Button>
                  </div>
                ) : (
                  <Button size="sm" variant="secondary" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => { setDraft(script.content); setEditing(true); }}>
                    {tt("wa.common.edit", "Edit", "编辑")}
                  </Button>
                )}
              </div>
              <div className="overflow-hidden rounded-lg border border-border">
                <MonacoCodeEditor value={editing ? draft : script.content} onChange={editing ? setDraft : undefined} readOnly={!editing} language={script.language} height="calc(100vh - 360px)" />
              </div>
              {editing && <p className="text-xs text-muted-foreground">{tt("wa.script.editNote", "Saving creates version v{{n}} and resets the status to draft until the next passing run.", "保存后生成 v{{n}} 版本，状态重置为草稿，直到下一次执行通过。", { n: script.version + 1 })}</p>}
            </div>
          )}

          {tab === "versions" && (
            <div className="grid gap-3 xl:grid-cols-[260px_minmax(0,1fr)]">
              <ul className="space-y-1">
                {versions.map((v) => (
                  <li key={v.id}>
                    <button
                      type="button"
                      onClick={() => setCompare(v)}
                      className={cn("w-full rounded-lg border px-3 py-2 text-left text-sm transition-colors", compare?.id === v.id ? "border-primary bg-primary/5" : "border-border hover:bg-muted/50")}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-medium">v{v.version}{v.version === script.version && <span className="ml-1 text-xs text-primary">{tt("wa.ver.current", "current", "当前")}</span>}</span>
                        <span className="text-xs text-muted-foreground">{fmtTime(v.created_at, lang)}</span>
                      </div>
                      <p className="text-xs text-muted-foreground">{versionSourceLabel(tt, v.source)}{v.author ? ` · ${v.author}` : ""}</p>
                      {v.notes && <p className="mt-0.5 line-clamp-2 text-xs">{v.notes}</p>}
                    </button>
                  </li>
                ))}
              </ul>
              <div>
                {compare ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <p className="text-sm">{tt("wa.ver.diff", "v{{a}} (left) vs current v{{b}} (right)", "v{{a}}（左）对比当前 v{{b}}（右）", { a: compare.version, b: script.version })}</p>
                      {compare.version !== script.version && (
                        <Button
                          size="sm"
                          variant="secondary"
                          icon={<History className="h-3.5 w-3.5" />}
                          onClick={async () => {
                            await restoreScriptVersion(script.id, compare.version);
                            setCompare(null);
                            load();
                          }}
                        >
                          {tt("wa.ver.restoreBtn", "Restore this version", "恢复此版本")}
                        </Button>
                      )}
                    </div>
                    <div className="overflow-hidden rounded-lg border border-border">
                      <MonacoDiffViewer original={compare.content} modified={script.content} language={script.language} height={480} />
                    </div>
                  </div>
                ) : (
                  <EmptyState compact title={tt("wa.ver.pick", "Pick a version to compare", "选择一个版本进行对比")} description={tt("wa.ver.pickDesc", "Every edit, AI repair and restore is kept as a version.", "每次编辑、AI 修复和恢复都会保留为一个版本。")} />
                )}
              </div>
            </div>
          )}

          {tab === "runs" && (
            runs.length === 0 ? (
              <EmptyState compact title={tt("wa.runs.empty", "No executions yet", "还没有执行记录")} />
            ) : (
              <table className="w-full text-sm">
                <tbody className="divide-y divide-border">
                  {runs.map((run) => {
                    const item = run.script_item;
                    return (
                      <tr key={run.id} className="hover:bg-muted/30">
                        <td className="py-2 pr-2"><ExecStatusChip status={item?.flaky ? "flaky" : item?.status ?? run.status} /></td>
                        <td className="max-w-0 py-2 pr-2">
                          <Link href={`/automation/runs/${run.id}`} className="block truncate hover:text-primary">{run.title || run.id}</Link>
                        </td>
                        <td className="whitespace-nowrap py-2 pr-2 text-xs text-muted-foreground">{triggerLabel(tt, run.trigger)}</td>
                        <td className="whitespace-nowrap py-2 pr-2 text-xs text-muted-foreground">{fmtDuration(item?.duration_s ?? runDuration(run))}</td>
                        <td className="whitespace-nowrap py-2 text-right text-xs text-muted-foreground">{fmtTime(run.created_at, lang)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )
          )}
        </div>

        <aside className="space-y-3">
          <Card className="space-y-3">
            <div>
              <p className="mb-1 text-xs font-medium text-muted-foreground">{tt("wa.scripts.env", "App · environment", "应用 · 环境")}</p>
              <Select
                aria-label={tt("wa.scripts.env", "App · environment", "应用 · 环境")}
                className="w-full"
                value={script.env_id ? String(script.env_id) : ""}
                onChange={changeEnv}
                options={[{ value: "", label: app ? `${app.name} · —` : tt("wa.scripts.unassigned", "Unassigned", "未归属") }, ...envOptions(tt, envs, { allowNone: false })]}
              />
              {env && <p className="mt-1 truncate font-mono text-[11px] text-muted-foreground">{env.base_url}</p>}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-muted-foreground">{tt("wa.scripts.tags", "Tags", "标签")}</p>
              <div className="flex flex-wrap gap-1">
                {script.tags.map((tag) => (
                  <span key={tag} className="inline-flex items-center gap-0.5 rounded-md bg-muted px-1.5 py-0.5 text-[11px]">
                    #{tag}
                    <button type="button" aria-label={tt("wa.common.remove", "Remove", "移除")} onClick={() => removeTag(tag)} className="text-muted-foreground hover:text-destructive">
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
              <form className="mt-1.5" onSubmit={(e) => { e.preventDefault(); addTag(); }}>
                <input className={cn(FORM_INPUT_CLASS, "py-1 text-xs")} value={tagInput} onChange={(e) => setTagInput(e.target.value)} placeholder={tt("wa.script.addTagPh", "Add tag + Enter", "输入标签后回车")} />
              </form>
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-muted-foreground">{tt("wa.scripts.stability", "Stability", "稳定性")}</p>
              <StabilityStrip recent={stability?.recent ?? []} passRate={stability?.pass_rate} />
              {(stability?.flaky ?? 0) > 0 && <p className="mt-1 text-xs text-amber-600">{tt("wa.script.flakyCount", "{{n}} flaky run(s) recently", "近期 {{n}} 次不稳定", { n: stability?.flaky })}</p>}
            </div>
          </Card>
          <Card className="space-y-2 text-xs">
            <p className="font-medium text-muted-foreground">{tt("wa.script.provenance", "Provenance", "来源")}</p>
            {script.run_id ? (
              <p>
                {tt("wa.script.fromExplore", "Generated from exploration", "生成自探索任务")}{" "}
                <Link href={`/automation/scripts?run=${encodeURIComponent(script.run_id)}`} className="font-mono text-primary hover:underline">{script.run_id.slice(-14)}</Link>
              </p>
            ) : (
              <p className="text-muted-foreground">{tt("wa.script.manualSrc", "Created manually", "手动创建")}</p>
            )}
            {script.point_ids.length > 0 && <p>{tt("webauto.library.points", "Traced from test points: {{ids}}", "溯源测试点：{{ids}}", { ids: script.point_ids.join(", ") })}</p>}
            {script.target_url && <p className="truncate font-mono text-muted-foreground" title={script.target_url}>{script.target_url}</p>}
            <p className="text-muted-foreground">{tt("wa.script.created", "Created {{t}}", "创建于 {{t}}", { t: fmtTime(script.created_at, lang) })}</p>
            {script.notes && <p className="whitespace-pre-wrap border-t border-border pt-2">{script.notes}</p>}
          </Card>
        </aside>
      </div>

      <RunDialog open={runOpen} onClose={() => setRunOpen(false)} scriptIds={[script.id]} defaultEnvId={script.env_id} title={script.title} />
      <RepairDialog script={script} open={repairOpen} onClose={() => setRepairOpen(false)} onApplied={load} />
      <Dialog
        open={metaOpen}
        onClose={() => setMetaOpen(false)}
        title={tt("wa.script.editMeta", "Edit details", "编辑信息")}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setMetaOpen(false)}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
            <Button
              disabled={!meta.title.trim()}
              onClick={async () => {
                await updateScript(script.id, meta);
                setMetaOpen(false);
                load();
              }}
            >
              {tt("wa.common.save", "Save", "保存")}
            </Button>
          </div>
        }
      >
        <div className="space-y-3">
          <label className="block text-sm font-medium">
            {tt("wa.scripts.titleField", "Title", "标题")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={meta.title} onChange={(e) => setMeta({ ...meta, title: e.target.value })} />
          </label>
          <label className="block text-sm font-medium">
            {tt("wa.script.module", "Module", "模块")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={meta.module} onChange={(e) => setMeta({ ...meta, module: e.target.value })} />
          </label>
          <label className="block text-sm font-medium">
            {tt("wa.script.notes", "Notes", "备注")}
            <textarea className={cn(FORM_INPUT_CLASS, "mt-1 min-h-20")} value={meta.notes} onChange={(e) => setMeta({ ...meta, notes: e.target.value })} />
          </label>
        </div>
      </Dialog>
    </AutomationShell>
  );
}
