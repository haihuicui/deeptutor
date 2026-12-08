"use client";

/**
 * `/api-automation/cases` — case library: filters (service / interface / status /
 * source / tag / generation job / strength / text), multi-select with bulk run /
 * publish / quarantine / archive / delete, and "run the whole filter result".
 */
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Play, Plus, Search, ShieldPlus, TestTubes, Trash2 } from "lucide-react";

import { Button, ConfirmDialog, EmptyState, InlineAlert, Select, Skeleton, FILTER_INPUT_CLASS, cn } from "@/shared/ui";
import {
  bulkCaseStatus,
  deleteCases,
  getDef,
  listApiTags,
  listCases,
  listServices,
  type ApiCase,
  type ApiDefDetail,
  type ApiService,
  type CaseQuery,
  type WeakPublishDetail,
} from "@/lib/apiauto-api";
import { useWaT } from "@/components/webauto/ops/i18n";
import {
  ApiPath,
  ApiRunDialog,
  ApiShell,
  CaseStatusChip,
  CategoryChip,
  ExecStatusChip,
  STRENGTH_LEVELS,
  StrengthChip,
  TagList,
  WeakPublishList,
  caseStatusLabel,
  designMethodLabel,
  errMsg,
  fmtTime,
  sourceLabel,
  strengthLabel,
  useQueryParam,
  weakPublishDetail,
} from "./shared";
import { StrengthenLauncher } from "./Strengthen";

const PAGE = 50;
const STATUSES = ["draft", "validated", "published", "quarantined", "archived"];
const SOURCES = ["manual", "rule", "ai", "import", "record"];

export default function CasesPage() {
  const { tt, lang } = useWaT();
  const [service, setService] = useQueryParam("service", "");
  const [status, setStatus] = useQueryParam("status", "");
  const [source, setSource] = useQueryParam("source", "");
  const [tag, setTag] = useQueryParam("tag", "");
  const [job, setJob] = useQueryParam("job", "");
  const [strength, setStrength] = useQueryParam("strength", "");
  const [defParam, setDefParam] = useQueryParam("def", "");
  const defId = /^\d+$/.test(defParam) ? Number(defParam) : null;
  const [defInfo, setDefInfo] = useState<ApiDefDetail | null>(null);
  const [runAll, setRunAll] = useState<{ id: number; status: string; app_id: number | null }[] | null>(null);
  const [weak, setWeak] = useState<WeakPublishDetail | null>(null);
  const [q, setQ] = useQueryParam("q", "");
  const [page, setPage] = useState(0);
  const [qDraft, setQDraft] = useState(q);
  const [cases, setCases] = useState<ApiCase[] | null>(null);
  const [total, setTotal] = useState(0);
  const [services, setServices] = useState<ApiService[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [runIds, setRunIds] = useState<number[] | null>(null);
  const [strengthenIds, setStrengthenIds] = useState<number[] | null>(null);
  const [confirmDel, setConfirmDel] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const filters = useMemo<CaseQuery>(
    () => ({ service_id: service ? Number(service) : null, def_id: defId, status, source, tag, gen_job_id: job, q, strength }),
    [service, defId, status, source, tag, job, q, strength],
  );

  const load = useCallback(async () => {
    try {
      const res = await listCases({ ...filters, limit: PAGE, offset: page * PAGE });
      setCases(res.cases);
      setTotal(res.total);
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [filters, page]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    setPage(0);
    setSelected(new Set());
  }, [filters]);
  useEffect(() => {
    if (defId == null) return;
    let alive = true;
    getDef(defId)
      .then((d) => alive && setDefInfo(d))
      .catch(() => alive && setDefInfo(null));
    return () => {
      alive = false;
    };
  }, [defId]);

  /** every case of the current filter result (all pages) → run dialog with a status picker */
  const openRunAll = async () => {
    setBusy(true);
    try {
      const res = await listCases({ ...filters, limit: 2000, offset: 0 });
      setRunAll(res.cases.map((c) => ({ id: c.id, status: c.status, app_id: c.app_id })));
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    listServices().then(setServices).catch(() => undefined);
    listApiTags().then(setTags).catch(() => undefined);
  }, []);
  useEffect(() => {
    const t = setTimeout(() => {
      if (qDraft !== q) setQ(qDraft);
    }, 350);
    return () => clearTimeout(t);
  }, [qDraft, q, setQ]);

  const allOnPage = useMemo(() => (cases ?? []).map((c) => c.id), [cases]);
  const allChecked = allOnPage.length > 0 && allOnPage.every((id) => selected.has(id));
  const toggle = (id: number) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const bulk = async (st: string, force = false) => {
    setBusy(true);
    try {
      await bulkCaseStatus(Array.from(selected), st, force);
      setSelected(new Set());
      setWeak(null);
      await load();
    } catch (err) {
      const w = weakPublishDetail(err);
      if (w) setWeak(w);
      else setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await deleteCases(Array.from(selected));
      setSelected(new Set());
      setConfirmDel(false);
      await load();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const ids = Array.from(selected);
  return (
    <ApiShell
      title={tt("aa.cases.title", "Case library", "用例库")}
      subtitle={tt(
        "aa.cases.subtitle",
        "Declarative YAML cases (Python for edge cases) with versions, datasets and traceability to interfaces and test points.",
        "声明式 YAML 用例（复杂场景可用 Python），支持版本、数据驱动，并可追溯到接口与测试点。",
      )}
      actions={
        <Link href="/api-automation/cases/new">
          <Button size="sm">
            <Plus className="mr-1.5 h-4 w-4" />
            {tt("aa.cases.new", "New case", "新建用例")}
          </Button>
        </Link>
      }
    >
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <input
              className={cn(FILTER_INPUT_CLASS, "w-full pl-9")}
              value={qDraft}
              onChange={(e) => setQDraft(e.target.value)}
              placeholder={tt("aa.cases.search", "Search title…", "搜索用例标题…")}
            />
          </div>
          <Select
            value={service}
            onChange={setService}
            aria-label={tt("aa.cases.fService", "Service", "服务")}
            options={[{ value: "", label: tt("aa.assets.allServices", "All services", "全部服务") }, ...services.map((s) => ({ value: String(s.id), label: s.name }))]}
          />
          <Select
            value={status}
            onChange={setStatus}
            aria-label={tt("aa.cases.fStatus", "Status", "状态")}
            options={[{ value: "", label: tt("aa.cases.allStatus", "All statuses", "全部状态") }, ...STATUSES.map((s) => ({ value: s, label: caseStatusLabel(tt, s) }))]}
          />
          <Select
            value={source}
            onChange={setSource}
            aria-label={tt("aa.cases.fSource", "Source", "来源")}
            options={[{ value: "", label: tt("aa.cases.allSources", "All sources", "全部来源") }, ...SOURCES.map((s) => ({ value: s, label: sourceLabel(tt, s) }))]}
          />
          <Select
            value={strength}
            onChange={setStrength}
            aria-label={tt("aa.cases.fStrength", "Assertion strength", "断言强度")}
            options={[
              { value: "", label: tt("aa.cases.allStrength", "Any assertion strength", "全部断言强度") },
              { value: "weak", label: tt("aa.cases.weak", "Weak (no business check)", "弱断言（未校验业务）") },
              { value: "pending", label: tt("aa.cases.pendingExp", "Has expectations pending review", "有待确认的期望") },
              ...STRENGTH_LEVELS.map((l) => ({ value: l, label: strengthLabel(tt, l) })),
            ]}
          />
          {tags.length > 0 && (
            <Select
              value={tag}
              onChange={setTag}
              aria-label={tt("aa.cases.fTag", "Tag", "标签")}
              options={[{ value: "", label: tt("aa.cases.allTags", "All tags", "全部标签") }, ...tags.map((t) => ({ value: t, label: t }))]}
            />
          )}
          {job && (
            <button type="button" onClick={() => setJob("")} className="rounded-full bg-muted px-2 py-1 text-xs">
              {tt("aa.cases.jobFilter", "Job {{id}} ×", "生成任务 {{id}} ×", { id: job })}
            </button>
          )}
          {defId != null && (
            <button
              type="button"
              onClick={() => setDefParam("")}
              className="inline-flex max-w-[420px] items-center gap-1.5 rounded-full bg-muted px-2 py-1 text-xs"
              title={tt("aa.cases.defFilterClear", "Clear the interface filter", "清除接口筛选")}
            >
              <span className="shrink-0 text-muted-foreground">{tt("aa.cases.defFilter", "Interface", "接口")}</span>
              {defInfo && defInfo.id === defId ? <ApiPath method={defInfo.method} path={defInfo.path} className="min-w-0" /> : <span>#{defId}</span>}
              <span aria-hidden>×</span>
            </button>
          )}
          {total > 0 && (
            <Button size="sm" variant="secondary" onClick={openRunAll} disabled={busy}>
              <Play className="mr-1 h-3.5 w-3.5" />
              {tt("aa.cases.runFiltered", "Run all {{n}}", "执行筛选结果（{{n}}）", { n: total })}
            </Button>
          )}
        </div>

        {selected.size > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-primary/30 bg-primary/5 px-3 py-2 text-sm">
            <span>{tt("aa.cases.selected", "{{n}} selected", "已选 {{n}} 条", { n: selected.size })}</span>
            <Button size="sm" onClick={() => setRunIds(ids)} disabled={busy}>
              <Play className="mr-1 h-3.5 w-3.5" />
              {tt("aa.cases.run", "Run", "执行")}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setStrengthenIds(ids)} disabled={busy}>
              <ShieldPlus className="mr-1 h-3.5 w-3.5" />
              {tt("aa.sx.btn", "AI strengthen assertions", "AI 增强断言")}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => bulk("published")} disabled={busy}>
              {tt("aa.cases.publish", "Publish", "发布")}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => bulk("quarantined")} disabled={busy}>
              {tt("aa.cases.quarantine", "Quarantine", "隔离")}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => bulk("archived")} disabled={busy}>
              {tt("aa.cases.archive", "Archive", "归档")}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => bulk("draft")} disabled={busy}>
              {tt("aa.cases.toDraft", "Back to draft", "退回草稿")}
            </Button>
            <Button size="sm" variant="danger" onClick={() => setConfirmDel(true)} disabled={busy}>
              <Trash2 className="mr-1 h-3.5 w-3.5" />
              {tt("aa.delete", "Delete", "删除")}
            </Button>
          </div>
        )}

        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {!cases ? (
          <Skeleton className="h-72" />
        ) : cases.length === 0 ? (
          <EmptyState
            icon={<TestTubes className="h-8 w-8" />}
            title={tt("aa.cases.empty", "No cases", "没有用例")}
            description={tt("aa.cases.emptyDesc", "Generate cases from interface assets, import a Postman collection, or write one by hand.", "可从接口资产智能生成、导入 Postman 集合，或手工编写。")}
            action={
              <Link href="/api-automation/generate">
                <Button>{tt("aa.ov.generate", "Generate cases", "智能生成用例")}</Button>
              </Link>
            }
          />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                <tr>
                  <th className="w-8 px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={tt("aa.cases.selectAll", "Select all", "全选")}
                      checked={allChecked}
                      onChange={() => setSelected(allChecked ? new Set() : new Set(allOnPage))}
                    />
                  </th>
                  <th className="px-3 py-2 font-normal">{tt("aa.cases.colTitle", "Case", "用例")}</th>
                  <th className="px-3 py-2 font-normal">{tt("aa.cases.colStatus", "Status", "状态")}</th>
                  <th className="hidden px-3 py-2 font-normal md:table-cell">{tt("aa.cases.colStrength", "Assertions", "断言强度")}</th>
                  <th className="hidden px-3 py-2 font-normal md:table-cell">{tt("aa.cases.colSource", "Source", "来源")}</th>
                  <th className="px-3 py-2 font-normal">{tt("aa.cases.colLast", "Last run", "最近结果")}</th>
                  <th className="hidden px-3 py-2 text-right font-normal lg:table-cell">{tt("aa.cases.colUpdated", "Updated", "更新时间")}</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => {
                  const gen = c.meta?.gen;
                  return (
                    <tr key={c.id} className="border-t border-border hover:bg-muted/30">
                      <td className="px-3 py-2">
                        <input type="checkbox" aria-label={`#${c.id}`} checked={selected.has(c.id)} onChange={() => toggle(c.id)} />
                      </td>
                      <td className="max-w-[460px] px-3 py-2">
                        <Link href={`/api-automation/cases/${c.id}`} className="block truncate font-medium hover:underline">
                          {c.title}
                        </Link>
                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                          <span>#{c.id}</span>
                          <span>{c.priority}</span>
                          {c.kind === "python" && <span className="rounded bg-muted px-1">{tt("aa.kind.python", "Python", "Python")}</span>}
                          {gen?.design_method && <span>{designMethodLabel(tt, gen.design_method)}</span>}
                          <TagList tags={c.tags.slice(0, 4)} onClick={setTag} />
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-col items-start gap-1">
                          <CaseStatusChip status={c.status} />
                          {gen?.category && c.status === "draft" && <CategoryChip category={gen.category} />}
                        </div>
                      </td>
                      <td className="hidden px-3 py-2 md:table-cell">
                        <StrengthChip s={c.strength} />
                      </td>
                      <td className="hidden px-3 py-2 text-xs text-muted-foreground md:table-cell">{sourceLabel(tt, c.source)}</td>
                      <td className="px-3 py-2">{c.last_status ? <ExecStatusChip status={c.last_status} /> : <span className="text-xs text-muted-foreground">—</span>}</td>
                      <td className="hidden px-3 py-2 text-right text-xs text-muted-foreground lg:table-cell">{fmtTime(c.updated_at, lang)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {total > PAGE && (
          <div className="flex items-center justify-end gap-2 text-sm">
            <span className="text-muted-foreground">
              {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} / {total}
            </span>
            <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {tt("aa.prev", "Previous", "上一页")}
            </Button>
            <Button size="sm" variant="secondary" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
              {tt("aa.next", "Next", "下一页")}
            </Button>
          </div>
        )}
        {cases && total <= PAGE && <div className="text-xs text-muted-foreground">{tt("aa.cases.count", "{{n}} cases", "共 {{n}} 条用例", { n: total })}</div>}
      </div>
      <ApiRunDialog open={!!runIds} caseIds={runIds ?? []} onClose={() => setRunIds(null)} />
      <ApiRunDialog
        open={!!runAll}
        cases={runAll}
        title={defId != null && defInfo && defInfo.id === defId ? `${defInfo.method} ${defInfo.path}` : ""}
        onClose={() => setRunAll(null)}
      />
      {strengthenIds && (
        <StrengthenLauncher
          caseIds={strengthenIds}
          onClose={() => {
            setStrengthenIds(null);
            load();
          }}
        />
      )}
      <ConfirmDialog
        open={confirmDel}
        tone="danger"
        busy={busy}
        title={tt("aa.cases.deleteTitle", "Delete {{n}} cases?", "删除 {{n}} 条用例？", { n: selected.size })}
        confirmLabel={tt("aa.delete", "Delete", "删除")}
        onConfirm={remove}
        onCancel={() => setConfirmDel(false)}
      >
        {tt("aa.cases.deleteDesc", "Versions and datasets are deleted too. Execution history is kept.", "版本与数据集一并删除，执行记录保留。")}
      </ConfirmDialog>
      <ConfirmDialog
        open={!!weak}
        tone="danger"
        busy={busy}
        title={tt("aa.st.gateTitle", "Weak assertions on core cases", "核心用例断言强度不足")}
        confirmLabel={tt("aa.st.force", "Publish anyway", "仍然发布")}
        onConfirm={() => bulk("published", true)}
        onCancel={() => setWeak(null)}
      >
        {weak && <WeakPublishList detail={weak} />}
      </ConfirmDialog>
    </ApiShell>
  );
}
