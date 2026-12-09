"use client";

/**
 * `/automation/scripts` — the script library as a filterable asset table (X5).
 *
 * Filters (app / status / language / tag / text) are mirrored in the URL so a
 * filtered view can be shared; bulk actions cover the daily chores (run, tag,
 * move to an app, archive, export, delete). The stability strip shows each
 * script's recent verdicts so flaky scripts stand out without opening them.
 */
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Archive, Download, FileCode2, Play, Plus, RefreshCw, Search, Tag, Trash2, X } from "lucide-react";

import { Button, ConfirmDialog, Dialog, EmptyState, InlineAlert, Select, Skeleton, cn, FILTER_INPUT_CLASS, FORM_INPUT_CLASS } from "@/shared/ui";
import { deleteScripts, exportScriptsZip } from "@/lib/webauto-api";
import { bulkScriptMeta, createScript, listTags, queryScripts } from "@/lib/webauto-ops-api";
import type { WebScript } from "@/lib/webauto-types";
import { useWaT } from "./i18n";
import {
  AutomationShell,
  RunDialog,
  SandboxBanner,
  ScriptStatusChip,
  SelfTestChip,
  StabilityStrip,
  TagList,
  envOptions,
  fmtTime,
  useApps,
} from "./shared";

const MonacoCodeEditor = dynamic(() => import("@/components/common/MonacoCodeEditor").then((m) => m.MonacoCodeEditor), { ssr: false });

const PAGE = 50;

const TEMPLATE_TS = `import { test, expect } from '@playwright/test';

// BASE_URL comes from the selected environment; never hard-code hosts.
const BASE = process.env.BASE_URL ?? '';

test('home page loads', async ({ page }) => {
  await page.goto(BASE + '/');
  await expect(page).toHaveTitle(/.+/);
});
`;

const TEMPLATE_PY = `import os
from playwright.sync_api import Page, expect

BASE = os.environ.get("BASE_URL", "")


def test_home_page_loads(page: Page):
    page.goto(BASE + "/")
    expect(page).to_have_title(lambda t: len(t) > 0)
`;

function NewScriptDialog({ open, onClose, onCreated, defaultAppId }: { open: boolean; onClose: () => void; onCreated: (s: WebScript) => void; defaultAppId?: number }) {
  const { tt } = useWaT();
  const { apps, envs } = useApps();
  const [title, setTitle] = useState("");
  const [language, setLanguage] = useState<"typescript" | "python">("typescript");
  const [envId, setEnvId] = useState("");
  const [tags, setTags] = useState("");
  const [content, setContent] = useState(TEMPLATE_TS);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (open) {
      setTitle("");
      setLanguage("typescript");
      setContent(TEMPLATE_TS);
      setTags("");
      const env = envs.find((e) => e.app_id === defaultAppId && e.is_default) ?? envs.find((e) => e.app_id === defaultAppId);
      setEnvId(env ? String(env.id) : "");
      setError("");
    }
  }, [open, defaultAppId, envs]);
  const env = envs.find((e) => String(e.id) === envId);
  const save = async () => {
    setBusy(true);
    try {
      const script = await createScript({
        title: title.trim(),
        language,
        content,
        env_id: env?.id ?? null,
        app_id: env?.app_id ?? (defaultAppId || null),
        tags: tags.split(/[,，\s]+/).map((t) => t.trim()).filter(Boolean),
      });
      onCreated(script);
      onClose();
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
      size="xl"
      title={tt("wa.scripts.new", "New script", "新建脚本")}
      description={tt("wa.scripts.newDesc", "Write or paste a Playwright test. It starts as a draft — run it once to validate.", "编写或粘贴 Playwright 测试；新建后为草稿，执行通过即为已验证。")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button onClick={save} loading={busy} disabled={!title.trim() || !content.trim()}>{tt("wa.common.create", "Create", "创建")}</Button>
        </div>
      }
    >
      <div className="space-y-3">
        <div className="grid gap-3 md:grid-cols-[2fr_1fr_1.5fr]">
          <label className="block text-sm font-medium">
            {tt("wa.scripts.titleField", "Title", "标题")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
          </label>
          <div className="text-sm font-medium">
            {tt("webauto.scriptLanguage", "Script language", "脚本语言")}
            <Select
              aria-label={tt("webauto.scriptLanguage", "Script language", "脚本语言")}
              className="mt-1 w-full"
              value={language}
              onChange={(v) => {
                const lang = v as "typescript" | "python";
                if (content === TEMPLATE_TS || content === TEMPLATE_PY) setContent(lang === "python" ? TEMPLATE_PY : TEMPLATE_TS);
                setLanguage(lang);
              }}
              options={[
                { value: "typescript", label: "TypeScript" },
                { value: "python", label: "Python" },
              ]}
            />
          </div>
          <div className="text-sm font-medium">
            {tt("wa.scripts.env", "App · environment", "应用 · 环境")}
            <Select
              aria-label={tt("wa.scripts.env", "App · environment", "应用 · 环境")}
              className="mt-1 w-full"
              value={envId}
              onChange={setEnvId}
              options={[{ value: "", label: apps.length ? tt("wa.scripts.unassigned", "Unassigned", "未归属") : tt("wa.scripts.noApps", "No apps yet", "暂无应用") }, ...envOptions(tt, envs, { allowNone: false })]}
            />
          </div>
        </div>
        <label className="block text-sm font-medium">
          {tt("wa.scripts.tags", "Tags", "标签")}
          <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={tags} onChange={(e) => setTags(e.target.value)} placeholder={tt("wa.scripts.tagsPh", "smoke, checkout (comma separated)", "smoke, 下单（逗号分隔）")} />
        </label>
        <div className="overflow-hidden rounded-lg border border-border">
          <MonacoCodeEditor value={content} onChange={setContent} language={language} height={360} />
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

function TagDialog({ open, mode, onClose, onApply }: { open: boolean; mode: "add" | "remove"; onClose: () => void; onApply: (tags: string[]) => void }) {
  const { tt } = useWaT();
  const [value, setValue] = useState("");
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- clear on reopen
    if (open) setValue("");
  }, [open]);
  const tags = value.split(/[,，\s]+/).map((t) => t.trim()).filter(Boolean);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="sm"
      title={mode === "add" ? tt("wa.scripts.addTags", "Add tags", "添加标签") : tt("wa.scripts.removeTags", "Remove tags", "移除标签")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button disabled={!tags.length} onClick={() => onApply(tags)}>{tt("wa.common.apply", "Apply", "应用")}</Button>
        </div>
      }
    >
      <input className={FORM_INPUT_CLASS} value={value} onChange={(e) => setValue(e.target.value)} placeholder="smoke, regression" autoFocus />
    </Dialog>
  );
}

export default function ScriptsPage() {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const params = useSearchParams();
  const { apps, envs } = useApps();

  const q = params.get("q") ?? "";
  const appFilter = params.get("app") ?? "";
  const status = params.get("status") ?? "";
  const language = params.get("lang") ?? "";
  const tag = params.get("tag") ?? "";
  const runFilter = params.get("run") ?? "";
  const sort = (params.get("sort") ?? "updated") as "updated" | "title" | "status" | "created";
  const page = Math.max(0, Number(params.get("page") || 0));

  const [search, setSearch] = useState(q);
  const [scripts, setScripts] = useState<WebScript[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [runOpen, setRunOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const [tagDialog, setTagDialog] = useState<null | "add" | "remove">(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [moveApp, setMoveApp] = useState("");

  const setParam = useCallback(
    (patch: Record<string, string>) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(patch)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      if (!("page" in patch)) next.delete("page");
      router.replace(`/automation/scripts${next.size ? `?${next}` : ""}`, { scroll: false });
    },
    [params, router],
  );

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await queryScripts({
        q,
        status,
        language,
        tag,
        run_id: runFilter,
        app_id: appFilter === "" ? undefined : Number(appFilter),
        sort,
        include_archived: status === "archived" || status === "",
        with_stability: true,
        limit: PAGE,
        offset: page * PAGE,
      });
      setScripts(data.scripts);
      setTotal(data.total);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [q, status, language, tag, runFilter, appFilter, sort, page]);

  useEffect(() => {
    load();
    setSelected(new Set());
  }, [load]);
  useEffect(() => {
    listTags().then(setTags).catch(() => undefined);
  }, [scripts]);
  useEffect(() => setSearch(q), [q]);

  const appName = useMemo(() => new Map(apps.map((a) => [a.id, a.name])), [apps]);
  const envName = useMemo(() => new Map(envs.map((e) => [e.id, e.name])), [envs]);
  const ids = [...selected];
  const allChecked = scripts.length > 0 && scripts.every((s) => selected.has(s.id));

  const bulk = async (body: Parameters<typeof bulkScriptMeta>[0]) => {
    try {
      await bulkScriptMeta(body);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const doExport = async () => {
    const blob = await exportScriptsZip(ids);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "webauto-scripts.zip";
    a.click();
    URL.revokeObjectURL(url);
  };

  const filtersActive = Boolean(q || appFilter || status || language || tag || runFilter);

  return (
    <AutomationShell
      title={tt("wa.scripts.title", "Script library", "脚本库")}
      subtitle={tt("wa.scripts.subtitle", "Versioned Playwright scripts, organised by app and tag.", "按应用与标签管理、带版本历史的 Playwright 脚本。")}
      actions={
        <>
          <Button size="sm" variant="ghost" icon={<RefreshCw className="h-4 w-4" />} onClick={load}>{tt("wa.common.refresh", "Refresh", "刷新")}</Button>
          <Button size="sm" variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={() => setNewOpen(true)}>{tt("wa.scripts.new", "New script", "新建脚本")}</Button>
          <Link href="/automation/explore"><Button size="sm">{tt("wa.overview.newScripts", "Generate scripts", "生成脚本")}</Button></Link>
        </>
      }
    >
      <div className="space-y-3">
        <SandboxBanner compact />
        {/* Filter bar */}
        <div className="flex flex-wrap items-center gap-2">
          <form
            className="relative min-w-52 flex-1"
            onSubmit={(e) => {
              e.preventDefault();
              setParam({ q: search.trim() });
            }}
          >
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <input className={cn(FILTER_INPUT_CLASS, "w-full pl-9")} value={search} onChange={(e) => setSearch(e.target.value)} onBlur={() => search.trim() !== q && setParam({ q: search.trim() })} placeholder={tt("wa.scripts.search", "Search title, module, notes…", "搜索标题、模块、备注…")} />
          </form>
          <Select aria-label={tt("wa.scripts.app", "App", "应用")} className="w-40" value={appFilter} onChange={(v) => setParam({ app: v })} options={[{ value: "", label: tt("wa.scripts.allApps", "All apps", "全部应用") }, { value: "0", label: tt("wa.scripts.unassigned", "Unassigned", "未归属") }, ...apps.map((a) => ({ value: String(a.id), label: a.name }))]} />
          <Select
            aria-label={tt("wa.scripts.status", "Status", "状态")}
            className="w-32"
            value={status}
            onChange={(v) => setParam({ status: v })}
            options={[
              { value: "", label: tt("wa.scripts.allStatus", "All status", "全部状态") },
              { value: "draft", label: tt("wa.scriptStatus.draft", "Draft", "草稿") },
              { value: "validated", label: tt("wa.scriptStatus.validated", "Validated", "已验证") },
              { value: "failed", label: tt("wa.scriptStatus.failed", "Failing", "验证失败") },
              { value: "archived", label: tt("wa.scriptStatus.archived", "Archived", "已归档") },
            ]}
          />
          <Select aria-label={tt("webauto.scriptLanguage", "Script language", "脚本语言")} className="w-36" value={language} onChange={(v) => setParam({ lang: v })} options={[{ value: "", label: tt("wa.scripts.allLang", "All languages", "全部语言") }, { value: "typescript", label: "TypeScript" }, { value: "python", label: "Python" }]} />
          <Select aria-label={tt("wa.scripts.tags", "Tags", "标签")} className="w-32" value={tag} onChange={(v) => setParam({ tag: v })} options={[{ value: "", label: tt("wa.scripts.allTags", "All tags", "全部标签") }, ...tags.map((t) => ({ value: t, label: `#${t}` }))]} />
          <Select
            aria-label={tt("wa.scripts.sort", "Sort", "排序")}
            className="w-44"
            value={sort}
            onChange={(v) => setParam({ sort: v === "updated" ? "" : v })}
            options={[
              { value: "updated", label: tt("wa.scripts.sortUpdated", "Recently updated", "最近更新") },
              { value: "created", label: tt("wa.scripts.sortCreated", "Recently created", "最近创建") },
              { value: "title", label: tt("wa.scripts.sortTitle", "Title", "标题") },
              { value: "status", label: tt("wa.scripts.sortStatus", "Status", "状态") },
            ]}
          />
          {filtersActive && (
            <Button size="sm" variant="ghost" icon={<X className="h-3.5 w-3.5" />} onClick={() => router.replace("/automation/scripts")}>
              {tt("wa.common.clearFilters", "Clear", "清除筛选")}
            </Button>
          )}
        </div>
        {runFilter && (
          <InlineAlert tone="info">
            {tt("wa.scripts.fromRun", "Showing scripts generated by exploration {{id}}.", "正在显示探索任务 {{id}} 生成的脚本。", { id: runFilter })}
          </InlineAlert>
        )}

        {/* Bulk bar */}
        {selected.size > 0 && (
          <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-sm">
            <span className="font-medium">{tt("wa.scripts.selected", "{{n}} selected", "已选 {{n}} 个", { n: selected.size })}</span>
            <Button size="sm" icon={<Play className="h-3.5 w-3.5" />} onClick={() => setRunOpen(true)}>{tt("wa.scripts.run", "Run", "执行")}</Button>
            <Button size="sm" variant="secondary" icon={<Tag className="h-3.5 w-3.5" />} onClick={() => setTagDialog("add")}>{tt("wa.scripts.addTags", "Add tags", "添加标签")}</Button>
            <Button size="sm" variant="ghost" onClick={() => setTagDialog("remove")}>{tt("wa.scripts.removeTags", "Remove tags", "移除标签")}</Button>
            <Select
              aria-label={tt("wa.scripts.moveTo", "Move to app", "移动到应用")}
              className="w-40"
              value={moveApp}
              placeholder={tt("wa.scripts.moveTo", "Move to app", "移动到应用")}
              onChange={(v) => {
                setMoveApp("");
                bulk({ ids, app_id: Number(v) });
              }}
              options={[{ value: "0", label: tt("wa.scripts.unassigned", "Unassigned", "未归属") }, ...apps.map((a) => ({ value: String(a.id), label: a.name }))]}
            />
            <Button size="sm" variant="ghost" icon={<Archive className="h-3.5 w-3.5" />} onClick={() => bulk({ ids, status: "archived" })}>{tt("wa.scripts.archive", "Archive", "归档")}</Button>
            <Button size="sm" variant="ghost" icon={<Download className="h-3.5 w-3.5" />} onClick={doExport}>{tt("wa.scripts.export", "Export", "导出")}</Button>
            <Button size="sm" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirmDelete(true)}>{tt("wa.common.delete", "Delete", "删除")}</Button>
            <button type="button" className="ml-auto text-xs text-muted-foreground hover:text-foreground" onClick={() => setSelected(new Set())}>
              {tt("wa.scripts.clearSel", "Clear selection", "取消选择")}
            </button>
          </div>
        )}

        {error && <InlineAlert tone="danger">{error}</InlineAlert>}

        {loading && scripts.length === 0 ? (
          <Skeleton className="h-64 rounded-xl" />
        ) : scripts.length === 0 ? (
          <EmptyState
            icon={<FileCode2 className="h-8 w-8" />}
            title={filtersActive ? tt("wa.scripts.noMatch", "No scripts match these filters", "没有符合筛选条件的脚本") : tt("wa.scripts.empty", "No scripts yet", "还没有脚本")}
            description={filtersActive ? undefined : tt("wa.scripts.emptyDesc", "Let the agent explore an environment and generate scripts, or write one yourself.", "让智能体探索环境并生成脚本，或者手动新建。")}
            action={!filtersActive ? <Link href="/automation/explore"><Button>{tt("wa.overview.newScripts", "Generate scripts", "生成脚本")}</Button></Link> : undefined}
          />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full min-w-[860px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
                <tr>
                  <th className="w-9 px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={tt("wa.scripts.selectAll", "Select all", "全选")}
                      checked={allChecked}
                      onChange={() => setSelected(allChecked ? new Set() : new Set(scripts.map((s) => s.id)))}
                    />
                  </th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.titleField", "Title", "标题")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.env", "App · environment", "应用 · 环境")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.status", "Status", "状态")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.stability", "Stability", "稳定性")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.lastRun", "Last run", "最近执行")}</th>
                  <th className="px-2 py-2 text-right font-medium">{tt("wa.scripts.updated", "Updated", "更新时间")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {scripts.map((script) => (
                  <tr key={script.id} className={cn("hover:bg-muted/30", selected.has(script.id) && "bg-primary/5")}>
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        aria-label={script.title}
                        checked={selected.has(script.id)}
                        onChange={() =>
                          setSelected((prev) => {
                            const next = new Set(prev);
                            if (next.has(script.id)) next.delete(script.id);
                            else next.add(script.id);
                            return next;
                          })
                        }
                      />
                    </td>
                    <td className="max-w-[360px] px-2 py-2">
                      <Link href={`/automation/scripts/${script.id}`} className="block truncate font-medium hover:text-primary">
                        {script.title || `#${script.id}`}
                      </Link>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                        <code className="rounded bg-muted px-1">{script.language === "python" ? "py" : "ts"}</code>
                        <span>v{script.version}</span>
                        {script.module && <span className="truncate">· {script.module}</span>}
                        <TagList tags={script.tags} onClick={(t) => setParam({ tag: t })} />
                      </div>
                    </td>
                    <td className="px-2 py-2 text-xs">
                      {script.app_id ? (
                        <span>
                          {appName.get(script.app_id) ?? `#${script.app_id}`}
                          {script.env_id && <span className="text-muted-foreground"> · {envName.get(script.env_id) ?? `#${script.env_id}`}</span>}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">{tt("wa.scripts.unassigned", "Unassigned", "未归属")}</span>
                      )}
                    </td>
                    <td className="px-2 py-2">
                      <div className="flex flex-wrap items-center gap-1">
                        <ScriptStatusChip status={script.status} />
                        <SelfTestChip status={script.self_test_status} note={script.self_test_note} />
                        {script.stale && <span className="ml-1 text-[11px] text-amber-600" title={tt("wa.scripts.staleHint", "Its source test points changed since generation", "生成后其来源测试点已变更")}>{tt("wa.scripts.stale", "stale", "待更新")}</span>}
                      </div>
                    </td>
                    <td className="px-2 py-2">
                      <StabilityStrip recent={script.stability?.recent ?? []} passRate={script.stability?.pass_rate} />
                    </td>
                    <td className="whitespace-nowrap px-2 py-2 text-xs text-muted-foreground">{fmtTime(script.last_run?.at, lang)}</td>
                    <td className="whitespace-nowrap px-2 py-2 text-right text-xs text-muted-foreground">{fmtTime(script.updated_at, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {total > PAGE && (
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>{tt("wa.common.range", "{{a}}–{{b}} of {{n}}", "第 {{a}}–{{b}} 条，共 {{n}} 条", { a: page * PAGE + 1, b: Math.min(total, (page + 1) * PAGE), n: total })}</span>
            <div className="flex gap-1">
              <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setParam({ page: String(page - 1) })}>{tt("wa.common.prev", "Previous", "上一页")}</Button>
              <Button size="sm" variant="secondary" disabled={(page + 1) * PAGE >= total} onClick={() => setParam({ page: String(page + 1) })}>{tt("wa.common.next", "Next", "下一页")}</Button>
            </div>
          </div>
        )}
      </div>

      <RunDialog open={runOpen} onClose={() => setRunOpen(false)} scriptIds={ids} title={tt("wa.scripts.batchTitle", "Batch run ({{n}} scripts)", "批量执行（{{n}} 个脚本）", { n: ids.length })} />
      <NewScriptDialog open={newOpen} onClose={() => setNewOpen(false)} defaultAppId={appFilter ? Number(appFilter) : undefined} onCreated={(s) => router.push(`/automation/scripts/${s.id}`)} />
      <TagDialog
        open={tagDialog !== null}
        mode={tagDialog ?? "add"}
        onClose={() => setTagDialog(null)}
        onApply={(list) => {
          bulk(tagDialog === "add" ? { ids, add_tags: list } : { ids, remove_tags: list });
          setTagDialog(null);
        }}
      />
      <ConfirmDialog
        open={confirmDelete}
        tone="danger"
        title={tt("wa.scripts.deleteQ", "Delete {{n}} script(s)?", "删除 {{n}} 个脚本？", { n: ids.length })}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          await deleteScripts(ids).catch(() => undefined);
          setConfirmDelete(false);
          load();
        }}
        onCancel={() => setConfirmDelete(false)}
      >
        {tt("wa.scripts.deleteNote", "Version history is deleted too. Past execution reports are kept.", "版本历史将一并删除；历史执行报告会保留。")}
      </ConfirmDialog>
    </AutomationShell>
  );
}
