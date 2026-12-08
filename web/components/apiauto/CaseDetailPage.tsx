"use client";

/**
 * `/api-automation/cases/[id]` (and `/cases/new`) — case workbench:
 *   editor (YAML DSL / Python) + validate + debug run with step evidence,
 *   side panel: info & traceability, generation verdict (resolve 待确认),
 *   versions (diff / rollback), datasets, run history, AI edit.
 */
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Bug, CheckCircle2, History, Play, Save, ShieldPlus, Sparkles, Wand2 } from "lucide-react";

import { Button, ConfirmDialog, Dialog, Field, InlineAlert, Select, Skeleton, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import {
  ApiAutoError,
  aiEditCase,
  createCase,
  createDataset,
  debugAdhoc,
  debugCase,
  deleteDataset,
  getCase,
  getDef,
  listCaseVersions,
  resolveUncertain,
  rollbackCase,
  updateCase,
  updateDataset,
  validateDsl,
  type AiEditProposal,
  type ApiCaseDetail,
  type ApiDefDetail,
  type CaseRunResult,
  type CaseVersion,
  type Dataset,
  type WeakPublishDetail,
} from "@/lib/apiauto-api";
import { useWaT } from "@/components/webauto/ops/i18n";
import {
  ApiPath,
  ApiRunDialog,
  ApiShell,
  Card,
  CaseStatusChip,
  CategoryChip,
  Crumb,
  EnvSelect,
  ExecStatusChip,
  RunResultSummary,
  StepList,
  Tabs,
  designMethodLabel,
  errMsg,
  fmtDuration,
  fmtTime,
  pretty,
  sourceLabel,
  StrengthChip,
  WeakPublishList,
  weakPublishDetail,
} from "./shared";
import { ExpectationsPanel, StrengthenLauncher } from "./Strengthen";

const MonacoCodeEditor = dynamic(() => import("@/components/common/MonacoCodeEditor").then((m) => m.MonacoCodeEditor), { ssr: false });
const MonacoDiffViewer = dynamic(() => import("@/components/common/MonacoCodeEditor").then((m) => m.MonacoDiffViewer), { ssr: false });

const DSL_TEMPLATE = `name: 新用例
tags: [smoke]
priority: P1
# auth: buyer_login          # 引用环境下的鉴权配置
variables:
  pet_id: 1
steps:
  - name: 查询
    api: GET /pet/{petId}
    request:
      method: GET
      url: "{{svc.default}}/pet/{{pet_id}}"
    extract:
      name: "$.name"
    assert:
      - status: 200
      - { jsonpath: "$.id", equals: "{{pet_id}}" }
      - schema: response
`;

const PY_TEMPLATE = `from apiauto import ctx

r = ctx.request("GET", "/pet/1")
ctx.check(r.status == 200, "status is 200")
ctx.check(r.json().get("id") == 1, "returns the requested pet")
`;

function yamlQuote(s: string) {
  return /^[\w./{}-]+$/.test(s) ? s : JSON.stringify(s);
}

function templateForDef(def: ApiDefDetail): string {
  const svc = def.service?.name ? `{{svc.${def.service.name.replace(/[^\w-]/g, "_")}}}` : "{{svc.default}}";
  const url = def.path.replace(/\{(\w+)\}/g, "{{$1}}");
  const pathVars = def.params.filter((p) => p.in === "path").map((p) => `  ${p.name}: ${JSON.stringify(p.example ?? 1)}`);
  const ok = Object.keys(def.responses).find((c) => c.startsWith("2")) ?? "200";
  const lines = [
    `name: ${yamlQuote(`${def.summary || def.operation_id || def.path} - 正向`)}`,
    `tags: [${def.tags.map(yamlQuote).join(", ")}]`,
    "priority: P1",
    ...(def.security.length ? ["# auth: <鉴权配置名称>"] : []),
    ...(pathVars.length ? ["variables:", ...pathVars] : []),
    "steps:",
    `  - name: ${yamlQuote(def.summary || `${def.method} ${def.path}`)}`,
    `    api: ${def.method} ${def.path}`,
    "    request:",
    `      method: ${def.method}`,
    `      url: "${svc}${url}"`,
  ];
  if (def.body?.example !== undefined) {
    lines.push(`      json: ${JSON.stringify(def.body.example)}`);
  }
  lines.push("    assert:", `      - status: ${/^\d+$/.test(ok) ? ok : 200}`, "      - schema: response");
  return lines.join("\n") + "\n";
}

// ---------------------------------------------------------------------------
// Side panels
// ---------------------------------------------------------------------------

function InfoPanel({ c, onChanged }: { c: ApiCaseDetail; onChanged: (c: ApiCaseDetail) => void }) {
  const { tt, lang } = useWaT();
  const gen = c.meta?.gen;
  const [title, setTitle] = useState(c.title);
  const [tags, setTags] = useState(c.tags.join(", "));
  const [priority, setPriority] = useState(c.priority);
  const [req, setReq] = useState(c.requirement_ref);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    setTitle(c.title);
    setTags(c.tags.join(", "));
    setPriority(c.priority);
    setReq(c.requirement_ref);
  }, [c]);

  const dirty = title !== c.title || tags !== c.tags.join(", ") || priority !== c.priority || req !== c.requirement_ref;
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      onChanged(
        await updateCase(c.id, {
          title: title.trim(),
          tags: tags
            .split(/[,，\s]+/)
            .map((t) => t.trim())
            .filter(Boolean),
          priority,
          requirement_ref: req.trim(),
        }),
      );
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const resolve = async (decision: "accept_actual" | "keep_expectation" | "discard") => {
    setBusy(true);
    setError("");
    try {
      onChanged(await resolveUncertain(c.id, decision));
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      {gen?.category && (
        <div className="space-y-2 rounded-lg border border-border p-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium">{tt("aa.case.verdict", "Generation verdict", "生成验证结论")}</span>
            <CategoryChip category={gen.category} />
            {gen.design_method && <span className="text-xs text-muted-foreground">{designMethodLabel(tt, gen.design_method)}</span>}
            {gen.confidence != null && <span className="text-xs text-muted-foreground">{tt("aa.case.conf", "confidence {{n}}", "置信度 {{n}}", { n: gen.confidence })}</span>}
          </div>
          {gen.reason && <p className="whitespace-pre-wrap text-xs text-muted-foreground">{gen.reason}</p>}
          {gen.expect_basis && (
            <p className="text-xs">
              <span className="text-muted-foreground">{tt("aa.case.basis", "Expectation basis:", "预期依据：")}</span> {gen.expect_basis}
            </p>
          )}
          {gen.resolved_by && <p className="text-xs text-muted-foreground">{tt("aa.case.resolvedBy", "Resolved by {{u}}", "由 {{u}} 确认", { u: gen.resolved_by })}</p>}
          {(gen.category === "uncertain" || gen.category === "defect") && !gen.resolved_by && c.status !== "archived" && (
            <div className="space-y-1.5">
              <p className="text-xs text-muted-foreground">
                {tt(
                  "aa.case.resolveHint",
                  "The service did not behave as the case expects. Decide which side is right:",
                  "被测服务的实际表现与用例预期不一致，请判断哪一方是对的：",
                )}
              </p>
              <div className="flex flex-wrap gap-1.5">
                <Button size="sm" variant="secondary" onClick={() => resolve("keep_expectation")} disabled={busy}>
                  {tt("aa.case.keep", "Expectation is right (defect)", "预期正确（是缺陷）")}
                </Button>
                <Button size="sm" variant="secondary" onClick={() => resolve("accept_actual")} disabled={busy}>
                  {tt("aa.case.accept", "Actual behaviour is right", "实际表现正确")}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => resolve("discard")} disabled={busy}>
                  {tt("aa.case.discard", "Discard case", "丢弃用例")}
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
      <Field label={tt("aa.case.titleLabel", "Title", "标题")}>
        <input className={FORM_INPUT_CLASS} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <div className="grid grid-cols-2 gap-2">
        <Field label={tt("aa.case.priority", "Priority", "优先级")}>
          <Select value={priority} onChange={setPriority} aria-label={tt("aa.case.priority", "Priority", "优先级")} options={["P0", "P1", "P2", "P3"].map((p) => ({ value: p, label: p }))} />
        </Field>
        <Field label={tt("aa.case.req", "Requirement", "需求编号")}>
          <input className={FORM_INPUT_CLASS} value={req} onChange={(e) => setReq(e.target.value)} placeholder={tt("aa.case.reqPh", "REQ-001", "REQ-001")} />
        </Field>
      </div>
      <Field label={tt("aa.case.tags", "Tags", "标签")} hint={tt("aa.case.tagsHint", "Comma separated — suites can select cases by tag", "逗号分隔，测试套件可按标签选取用例")}>
        <input className={FORM_INPUT_CLASS} value={tags} onChange={(e) => setTags(e.target.value)} />
      </Field>
      {dirty && (
        <Button size="sm" onClick={save} disabled={busy}>
          {tt("aa.save", "Save", "保存")}
        </Button>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      <div className="space-y-1 border-t border-border pt-3 text-xs">
        <div className="text-muted-foreground">{tt("aa.case.defs", "Interfaces covered", "覆盖的接口")}</div>
        {c.defs.length === 0 ? (
          <div className="text-muted-foreground">{tt("aa.case.noDefs", "None bound — add api: METHOD /path to steps", "未绑定 —— 在步骤中写 api: METHOD /path")}</div>
        ) : (
          c.defs.map((d) => <ApiPath key={d.id} method={d.method} path={d.path} className="w-full" />)
        )}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-t border-border pt-3 text-xs">
        <dt className="text-muted-foreground">{tt("aa.case.source", "Source", "来源")}</dt>
        <dd>
          {sourceLabel(tt, c.source)}
          {c.gen_job_id && (
            <Link href={`/api-automation/generate?job=${c.gen_job_id}`} className="ml-1 text-primary hover:underline">
              {c.gen_job_id}
            </Link>
          )}
        </dd>
        <dt className="text-muted-foreground">{tt("aa.case.owner", "Owner", "负责人")}</dt>
        <dd>{c.owner || "—"}</dd>
        <dt className="text-muted-foreground">{tt("aa.case.version", "Version", "版本")}</dt>
        <dd>v{c.version}</dd>
        {c.test_point_ids.length > 0 && (
          <>
            <dt className="text-muted-foreground">{tt("aa.case.points", "Test points", "测试点")}</dt>
            <dd>{c.test_point_ids.map((i) => `#${i}`).join(", ")}</dd>
          </>
        )}
        <dt className="text-muted-foreground">{tt("aa.case.updated", "Updated", "更新")}</dt>
        <dd>{fmtTime(c.updated_at, lang)}</dd>
      </dl>
    </div>
  );
}

function VersionsPanel({ c, current, onRolledBack }: { c: ApiCaseDetail; current: string; onRolledBack: (c: ApiCaseDetail) => void }) {
  const { tt, lang } = useWaT();
  const [versions, setVersions] = useState<CaseVersion[] | null>(null);
  const [view, setView] = useState<CaseVersion | null>(null);
  const [confirm, setConfirm] = useState<CaseVersion | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    listCaseVersions(c.id)
      .then(setVersions)
      .catch((err) => setError(errMsg(err)));
  }, [c.id, c.version]);

  const rollback = async () => {
    if (!confirm) return;
    try {
      onRolledBack(await rollbackCase(c.id, confirm.version));
      setConfirm(null);
      setView(null);
    } catch (err) {
      setError(errMsg(err));
    }
  };

  if (error) return <InlineAlert tone="danger">{error}</InlineAlert>;
  if (!versions) return <Skeleton className="h-32" />;
  return (
    <div className="space-y-1">
      {versions.map((v) => (
        <div key={v.version} className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-muted/50">
          <span className="w-8 font-medium">v{v.version}</span>
          <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" title={v.change_note}>
            {v.change_note || "—"}
            {v.approved_by && <CheckCircle2 className="ml-1 inline h-3 w-3 text-emerald-600" />}
          </span>
          <span className="text-xs text-muted-foreground">{v.author}</span>
          <span className="text-xs text-muted-foreground">{fmtTime(v.created_at, lang)}</span>
          {v.version !== c.version && (
            <button type="button" onClick={() => setView(v)} className="text-xs text-primary hover:underline">
              {tt("aa.ver.diff", "Diff", "对比")}
            </button>
          )}
        </div>
      ))}
      <Dialog
        open={!!view}
        onClose={() => setView(null)}
        size="xl"
        title={tt("aa.ver.diffTitle", "v{{a}} → current", "v{{a}} → 当前", { a: view?.version ?? "" })}
        footer={
          <>
            <Button variant="secondary" onClick={() => setView(null)}>
              {tt("aa.close", "Close", "关闭")}
            </Button>
            <Button onClick={() => setConfirm(view)}>
              <History className="mr-1.5 h-4 w-4" />
              {tt("aa.ver.rollback", "Roll back to v{{n}}", "回滚到 v{{n}}", { n: view?.version ?? "" })}
            </Button>
          </>
        }
      >
        {view && <MonacoDiffViewer original={view.content} modified={current} language={c.kind === "python" ? "python" : "yaml"} height={460} />}
      </Dialog>
      <ConfirmDialog
        open={!!confirm}
        title={tt("aa.ver.rollbackTitle", "Roll back to v{{n}}?", "回滚到 v{{n}}？", { n: confirm?.version ?? "" })}
        confirmLabel={tt("aa.ver.rollbackOk", "Roll back", "回滚")}
        onConfirm={rollback}
        onCancel={() => setConfirm(null)}
      >
        {tt("aa.ver.rollbackDesc", "A new version is created with that content; history is kept.", "将以该版本内容创建一个新版本，历史保留。")}
      </ConfirmDialog>
    </div>
  );
}

function DatasetsPanel({ c, onChanged }: { c: ApiCaseDetail; onChanged: () => void }) {
  const { tt } = useWaT();
  const [edit, setEdit] = useState<Dataset | null | undefined>(undefined);
  const [name, setName] = useState("");
  const [rows, setRows] = useState("[]");
  const [error, setError] = useState("");
  const [del, setDel] = useState<Dataset | null>(null);

  useEffect(() => {
    if (edit === undefined) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset the form when the dialog opens
    setName(edit?.name ?? "default");
    setRows(pretty(edit?.rows ?? [{ qty: 1, expect_code: 0 }]) || "[]");
    setError("");
  }, [edit]);

  const save = async () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(rows);
    } catch {
      setError(tt("aa.ds.badJson", "Rows must be a JSON array of objects", "数据行必须是 JSON 对象数组"));
      return;
    }
    if (!Array.isArray(parsed) || parsed.some((r) => typeof r !== "object" || r === null || Array.isArray(r))) {
      setError(tt("aa.ds.badJson", "Rows must be a JSON array of objects", "数据行必须是 JSON 对象数组"));
      return;
    }
    try {
      const body = { name: name.trim() || "default", rows: parsed as Record<string, unknown>[] };
      if (edit) await updateDataset(edit.id, body);
      else await createDataset(c.id, body);
      setEdit(undefined);
      onChanged();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const remove = async () => {
    if (!del) return;
    try {
      await deleteDataset(del.id);
      setDel(null);
      onChanged();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {tt(
          "aa.ds.desc",
          "Each row is one iteration; row fields become variables. Overrides the case's inline data: block when chosen for a run.",
          "每行执行一次迭代，字段即变量。调试或执行时选中后会替代用例内联的 data: 数据。",
        )}
      </p>
      {c.datasets.length === 0 && <div className="text-sm text-muted-foreground">{tt("aa.ds.empty", "No datasets", "暂无数据集")}</div>}
      {c.datasets.map((d) => (
        <div key={d.id} className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm">
          <span className="font-medium">{d.name}</span>
          <span className="text-xs text-muted-foreground">{tt("aa.ds.rows", "{{n}} rows", "{{n}} 行", { n: d.rows.length })}</span>
          <span className="ml-auto flex gap-2 text-xs">
            <button type="button" className="text-primary hover:underline" onClick={() => setEdit(d)}>
              {tt("aa.edit", "Edit", "编辑")}
            </button>
            <button type="button" className="text-destructive hover:underline" onClick={() => setDel(d)}>
              {tt("aa.delete", "Delete", "删除")}
            </button>
          </span>
        </div>
      ))}
      <Button size="sm" variant="secondary" onClick={() => setEdit(null)}>
        {tt("aa.ds.add", "Add dataset", "新建数据集")}
      </Button>
      <Dialog
        open={edit !== undefined}
        onClose={() => setEdit(undefined)}
        size="lg"
        title={edit ? tt("aa.ds.edit", "Edit dataset", "编辑数据集") : tt("aa.ds.add", "Add dataset", "新建数据集")}
        footer={
          <>
            <Button variant="secondary" onClick={() => setEdit(undefined)}>
              {tt("aa.cancel", "Cancel", "取消")}
            </Button>
            <Button onClick={save}>{tt("aa.save", "Save", "保存")}</Button>
          </>
        }
      >
        <div className="space-y-3">
          <Field label={tt("aa.ds.name", "Name", "名称")}>
            <input className={FORM_INPUT_CLASS} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={tt("aa.ds.rowsLabel", "Rows (JSON array)", "数据行（JSON 数组）")}>
            <MonacoCodeEditor value={rows} onChange={setRows} language="json" height={280} />
          </Field>
          {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        </div>
      </Dialog>
      <ConfirmDialog
        open={!!del}
        tone="danger"
        title={tt("aa.ds.deleteTitle", "Delete dataset “{{name}}”?", "删除数据集「{{name}}」？", { name: del?.name ?? "" })}
        confirmLabel={tt("aa.delete", "Delete", "删除")}
        onConfirm={remove}
        onCancel={() => setDel(null)}
      />
    </div>
  );
}

function HistoryPanel({ c }: { c: ApiCaseDetail }) {
  const { tt, lang } = useWaT();
  if (!c.history.length) return <div className="text-sm text-muted-foreground">{tt("aa.hist.empty", "Not executed yet", "尚未执行")}</div>;
  return (
    <ul className="divide-y divide-border">
      {c.history.map((h) => (
        <li key={h.id} className="flex items-center gap-2 py-1.5 text-sm">
          <ExecStatusChip status={h.flaky ? "flaky" : h.status} />
          <Link href={`/api-automation/runs/${encodeURIComponent(h.run_id)}?item=${h.id}`} className="min-w-0 flex-1 truncate font-mono text-xs hover:underline">
            {h.run_id}
          </Link>
          <span className="text-xs text-muted-foreground">v{h.version}</span>
          <span className="text-xs text-muted-foreground">{fmtDuration(h.duration_s)}</span>
          <span className="text-xs text-muted-foreground">{fmtTime(h.started_at, lang)}</span>
        </li>
      ))}
    </ul>
  );
}

function AiEditPanel({ c, onApply }: { c: ApiCaseDetail; onApply: (p: AiEditProposal) => void }) {
  const { tt } = useWaT();
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [proposal, setProposal] = useState<AiEditProposal | null>(null);
  const [error, setError] = useState("");

  if (c.kind !== "dsl") return <div className="text-sm text-muted-foreground">{tt("aa.ai.dslOnly", "AI editing supports YAML cases only.", "AI 修改仅支持 YAML 用例。")}</div>;

  const ask = async () => {
    setBusy(true);
    setError("");
    setProposal(null);
    try {
      setProposal(await aiEditCase(c.id, instruction.trim()));
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <textarea
        className={cn(FORM_INPUT_CLASS, "h-24")}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        placeholder={tt("aa.ai.placeholder", "e.g. add a step that deletes the created pet and asserts 404 afterwards", "例如：增加一步删除新建的宠物，并断言之后查询返回 404")}
      />
      <Button size="sm" onClick={ask} disabled={busy || instruction.trim().length < 2}>
        <Sparkles className="mr-1.5 h-4 w-4" />
        {busy ? tt("aa.ai.thinking", "Thinking…", "生成中…") : tt("aa.ai.ask", "Propose change", "生成修改建议")}
      </Button>
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {proposal && (
        <div className="space-y-2">
          {proposal.note && <p className="text-sm">{proposal.note}</p>}
          {proposal.expectations_changed && (
            <InlineAlert tone="warning">
              {tt("aa.ai.expChanged", "This proposal changes business expectations (status codes / asserted values). Review carefully.", "该建议修改了业务预期（状态码 / 断言值），请仔细确认。")}
            </InlineAlert>
          )}
          {proposal.warnings.length > 0 && <div className="text-xs text-amber-600">{proposal.warnings.join("；")}</div>}
          <MonacoDiffViewer original={c.content} modified={proposal.content} language="yaml" height={320} />
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={() => onApply(proposal)}>
              {tt("aa.ai.apply", "Apply to editor", "应用到编辑器")}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setProposal(null)}>
              {tt("aa.ai.dismiss", "Dismiss", "放弃")}
            </Button>
            <span className="ml-auto text-xs text-muted-foreground">{tt("aa.gen.tokens", "{{n}} tokens", "{{n}} token", { n: proposal.tokens })}</span>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

type SideTab = "info" | "basis" | "versions" | "datasets" | "history" | "ai";

export default function CaseDetailPage({ caseId, defId }: { caseId: number | null; defId?: number | null }) {
  const { tt } = useWaT();
  const router = useRouter();
  const isNew = caseId == null;
  const [c, setC] = useState<ApiCaseDetail | null>(null);
  const [weak, setWeak] = useState<WeakPublishDetail | null>(null);
  const [kind, setKind] = useState<"dsl" | "python">("dsl");
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [side, setSide] = useState<SideTab>("info");
  const [envId, setEnvId] = useState<number | null>(null);
  const [datasetId, setDatasetId] = useState("");
  const [result, setResult] = useState<CaseRunResult | null>(null);
  const [debugging, setDebugging] = useState(false);
  const [saving, setSaving] = useState(false);
  const [issues, setIssues] = useState<{ ok: boolean; issues: string[]; warnings: string[] } | null>(null);
  const [error, setError] = useState("");
  const [expConfirm, setExpConfirm] = useState<{ before: unknown; after: unknown } | null>(null);
  const [runOpen, setRunOpen] = useState(false);
  const [strengthenOpen, setStrengthenOpen] = useState(false);

  const load = useCallback(async () => {
    if (caseId == null) return;
    try {
      const data = await getCase(caseId);
      setC(data);
      setDraft(data.content);
      setKind(data.kind === "python" ? "python" : "dsl");
      setEnvId((prev) => prev ?? (data.meta?.gen?.validated_env as number | null | undefined) ?? null);
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [caseId]);

  useEffect(() => {
    if (!isNew) {
      load();
      return;
    }
    if (defId) {
      getDef(defId)
        .then((d) => setDraft(templateForDef(d)))
        .catch(() => setDraft(DSL_TEMPLATE));
    } else setDraft(DSL_TEMPLATE);
  }, [isNew, load, defId]);

  const dirty = isNew ? true : !!c && (draft !== c.content || kind !== (c.kind === "python" ? "python" : "dsl"));

  useEffect(() => {
    if (!dirty || isNew) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty, isNew]);

  const validate = async () => {
    if (kind !== "dsl") return;
    try {
      const r = await validateDsl(draft);
      setIssues({ ok: r.ok, issues: r.issues, warnings: r.warnings ?? [] });
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const save = async (confirm = false) => {
    setSaving(true);
    setError("");
    try {
      if (isNew) {
        const created = await createCase({ content: draft, kind });
        router.replace(`/api-automation/cases/${created.id}`);
        return;
      }
      if (!c) return;
      const updated = await updateCase(c.id, { content: draft, kind, change_note: note.trim() || undefined, confirm_expectation_change: confirm || undefined });
      setC(updated);
      setDraft(updated.content);
      setNote("");
      setExpConfirm(null);
      setIssues(null);
    } catch (err) {
      if (err instanceof ApiAutoError && err.status === 409 && (err.detail as { code?: string })?.code === "expectation_change") {
        const d = err.detail as { before: unknown; after: unknown };
        setExpConfirm({ before: d.before, after: d.after });
      } else if (err instanceof ApiAutoError && err.status === 422 && Array.isArray((err.detail as { issues?: string[] })?.issues)) {
        setIssues({ ok: false, issues: (err.detail as { issues: string[] }).issues, warnings: [] });
      } else setError(errMsg(err));
    } finally {
      setSaving(false);
    }
  };

  const debug = async () => {
    setDebugging(true);
    setResult(null);
    setError("");
    try {
      const r = isNew
        ? await debugAdhoc({ content: draft, env_id: envId })
        : await debugCase(c!.id, { env_id: envId, content: dirty ? draft : undefined, dataset_id: datasetId ? Number(datasetId) : null });
      setResult(r);
    } catch (err) {
      if (err instanceof ApiAutoError && Array.isArray((err.detail as { issues?: string[] })?.issues)) {
        setIssues({ ok: false, issues: (err.detail as { issues: string[] }).issues, warnings: [] });
      } else setError(errMsg(err));
    } finally {
      setDebugging(false);
    }
  };

  const setStatus = async (status: string, force = false) => {
    if (!c) return;
    try {
      const updated = await updateCase(c.id, { status, force_publish: force || undefined });
      setC(updated);
      setWeak(null);
    } catch (err) {
      const w = weakPublishDetail(err);
      if (w) setWeak(w);
      else setError(errMsg(err));
    }
  };

  const datasetOptions = useMemo(
    () => [{ value: "", label: tt("aa.case.inlineData", "Inline data", "用例内联数据") }, ...(c?.datasets ?? []).map((d) => ({ value: String(d.id), label: d.name }))],
    [c?.datasets, tt],
  );

  if (!isNew && !c) {
    return (
      <ApiShell title={tt("aa.case.loading", "Case", "用例")} breadcrumb={<Crumb href="/api-automation/cases">{tt("aa.nav.cases", "Cases", "用例库")}</Crumb>}>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : <Skeleton className="h-96" />}
      </ApiShell>
    );
  }

  return (
    <ApiShell
      title={isNew ? tt("aa.cases.new", "New case", "新建用例") : c!.title}
      breadcrumb={
        <>
          <Crumb href="/api-automation/cases">{tt("aa.nav.cases", "Cases", "用例库")}</Crumb>
          <Crumb>{isNew ? tt("aa.case.newCrumb", "New", "新建") : `#${c!.id}`}</Crumb>
        </>
      }
      subtitle={
        !isNew && c ? (
          <span className="flex flex-wrap items-center gap-2">
            <CaseStatusChip status={c.status} />
            {c.status === "draft" && <CategoryChip category={c.meta?.gen?.category} />}
            {c.last_status && <ExecStatusChip status={c.last_status} />}
            {c.strength && <StrengthChip s={c.strength} />}
            <span>v{c.version}</span>
          </span>
        ) : undefined
      }
      actions={
        !isNew && c ? (
          <>
            {c.status !== "published" && (
              <Button size="sm" variant="secondary" onClick={() => setStatus("published")} disabled={dirty}>
                {tt("aa.cases.publish", "Publish", "发布")}
              </Button>
            )}
            {c.status === "published" && (
              <Button size="sm" variant="ghost" onClick={() => setStatus("quarantined")}>
                {tt("aa.cases.quarantine", "Quarantine", "隔离")}
              </Button>
            )}
            {(c.status === "quarantined" || c.status === "archived") && (
              <Button size="sm" variant="ghost" onClick={() => setStatus("draft")}>
                {tt("aa.cases.toDraft", "Back to draft", "退回草稿")}
              </Button>
            )}
            {c.kind === "dsl" && (
              <Button size="sm" variant="ghost" onClick={() => setStrengthenOpen(true)} disabled={dirty}>
                <ShieldPlus className="mr-1.5 h-4 w-4" />
                {tt("aa.sx.btn", "AI strengthen assertions", "AI 增强断言")}
              </Button>
            )}
            <Button size="sm" variant="secondary" onClick={() => setRunOpen(true)} disabled={dirty}>
              <Play className="mr-1.5 h-4 w-4" />
              {tt("aa.cases.run", "Run", "执行")}
            </Button>
          </>
        ) : undefined
      }
      fullHeight
    >
      <div className="grid min-h-0 flex-1 gap-4 overflow-hidden lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto pr-1">
          {error && <InlineAlert tone="danger">{error}</InlineAlert>}
          <Card className="space-y-2 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <Select
                value={kind}
                onChange={(v) => {
                  const k = v as "dsl" | "python";
                  setKind(k);
                  if (isNew) setDraft(k === "python" ? PY_TEMPLATE : DSL_TEMPLATE);
                }}
                aria-label={tt("aa.case.kind", "Case type", "用例类型")}
                options={[
                  { value: "dsl", label: tt("aa.case.dsl", "YAML (declarative)", "YAML（声明式）") },
                  { value: "python", label: tt("aa.case.python", "Python (sandboxed)", "Python（沙箱）") },
                ]}
              />
              {kind === "dsl" && (
                <Button size="sm" variant="ghost" onClick={validate}>
                  <Wand2 className="mr-1.5 h-4 w-4" />
                  {tt("aa.case.validate", "Validate", "校验")}
                </Button>
              )}
              <div className="ml-auto flex items-center gap-2">
                {!isNew && dirty && (
                  <input
                    className={cn(FORM_INPUT_CLASS, "w-48 py-1.5 text-xs")}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder={tt("aa.case.note", "Change note (optional)", "修改说明（可选）")}
                  />
                )}
                <Button size="sm" onClick={() => save(false)} disabled={saving || !dirty || !draft.trim()}>
                  <Save className="mr-1.5 h-4 w-4" />
                  {saving ? tt("aa.saving", "Saving…", "保存中…") : isNew ? tt("aa.case.create", "Create", "创建") : tt("aa.save", "Save", "保存")}
                </Button>
              </div>
            </div>
            <MonacoCodeEditor value={draft} onChange={setDraft} language={kind === "python" ? "python" : "yaml"} height={420} />
            {issues && (
              <InlineAlert tone={issues.ok ? (issues.warnings.length ? "warning" : "success") : "danger"} title={issues.ok ? tt("aa.case.valid", "Case is valid", "用例校验通过") : tt("aa.case.invalid", "Case has problems", "用例存在问题")}>
                {[...issues.issues, ...issues.warnings].length > 0 && (
                  <ul className="list-disc space-y-0.5 pl-5 text-xs">
                    {[...issues.issues, ...issues.warnings].map((m, i) => (
                      <li key={i}>{m}</li>
                    ))}
                  </ul>
                )}
              </InlineAlert>
            )}
          </Card>

          <Card className="space-y-3 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <Bug className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold">{tt("aa.case.debug", "Debug run", "调试运行")}</span>
              <span className="text-xs text-muted-foreground">
                {tt("aa.case.debugHint", "Runs the editor content (saved or not) once; not recorded as an execution.", "直接运行编辑器中的内容（无需保存），不计入执行记录。")}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <EnvSelect value={envId} onChange={setEnvId} className="min-w-[220px]" />
              {!isNew && (c?.datasets.length ?? 0) > 0 && (
                <Select value={datasetId} onChange={setDatasetId} aria-label={tt("aa.case.dataset", "Dataset", "数据集")} options={datasetOptions} />
              )}
              <Button size="sm" onClick={debug} disabled={debugging || !draft.trim()}>
                <Play className="mr-1.5 h-4 w-4" />
                {debugging ? tt("aa.case.running", "Running…", "运行中…") : tt("aa.case.debugBtn", "Run now", "立即运行")}
              </Button>
            </div>
            {result && (
              <div className="space-y-2">
                <RunResultSummary result={result} />
                {result.error && !result.steps.length && <InlineAlert tone="danger">{result.error}</InlineAlert>}
                {result.issues && result.issues.length > 0 && (
                  <ul className="list-disc pl-5 text-xs text-destructive">
                    {result.issues.map((m, i) => (
                      <li key={i}>{m}</li>
                    ))}
                  </ul>
                )}
                <StepList steps={result.steps} />
              </div>
            )}
          </Card>
        </div>

        {!isNew && c && (
          <Card className="flex min-h-0 flex-col gap-3 overflow-hidden p-3">
            <Tabs
              value={side}
              onChange={setSide}
              tabs={[
                { key: "info", label: tt("aa.case.tabInfo", "Info", "信息") },
                { key: "basis", label: tt("aa.case.tabBasis", "Assertions", "断言依据"), count: c.strength?.pending || undefined },
                { key: "versions", label: tt("aa.def.versions", "Versions", "版本") },
                { key: "datasets", label: tt("aa.case.tabData", "Data", "数据"), count: c.datasets.length || undefined },
                { key: "history", label: tt("aa.case.tabHistory", "Runs", "执行") },
                { key: "ai", label: "AI" },
              ]}
            />
            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
              {side === "info" && <InfoPanel c={c} onChanged={setC} />}
              {side === "basis" && (
                <ExpectationsPanel
                  c={c}
                  onChanged={(n) => {
                    setC(n);
                    setDraft(n.content);
                  }}
                  onStrengthen={() => setStrengthenOpen(true)}
                />
              )}
              {side === "versions" && (
                <VersionsPanel
                  c={c}
                  current={draft}
                  onRolledBack={(n) => {
                    setC(n);
                    setDraft(n.content);
                  }}
                />
              )}
              {side === "datasets" && <DatasetsPanel c={c} onChanged={load} />}
              {side === "history" && <HistoryPanel c={c} />}
              {side === "ai" && (
                <AiEditPanel
                  c={c}
                  onApply={(p) => {
                    setDraft(p.content);
                    setNote(tt("aa.ai.note", "AI edit: {{note}}", "AI 修改：{{note}}", { note: p.note.slice(0, 80) }));
                  }}
                />
              )}
            </div>
          </Card>
        )}
        {isNew && (
          <Card className="h-fit space-y-2 p-3 text-sm">
            <h3 className="font-semibold">{tt("aa.case.cheat", "DSL quick reference", "DSL 速查")}</h3>
            <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              <li>{tt("aa.case.cheat1", "steps[].request: method / url / headers / params / json / form", "steps[].request：method / url / headers / params / json / form")}</li>
              <li>{tt("aa.case.cheat2", "extract: name: \"$.json.path\" — later steps use the value", "extract：变量名: \"$.jsonpath\" —— 供后续步骤引用")}</li>
              <li>{tt("aa.case.cheat3", "assert: status / header / jsonpath / schema / latency_ms / expr", "assert：status / header / jsonpath / schema / latency_ms / expr")}</li>
              <li>{tt("aa.case.cheat4", "setup / teardown blocks, data: rows for data-driven runs", "setup / teardown 前置与清理，data: 数据驱动")}</li>
              <li>{tt("aa.case.cheat5", "api: METHOD /path binds a step to an interface for coverage and contract checks", "api: METHOD /path 绑定接口，用于覆盖率与契约校验")}</li>
            </ul>
            <p className="text-xs text-muted-foreground">{tt("aa.case.cheat6", "Use Debug run to try it before creating.", "可先调试运行，确认无误再创建。")}</p>
          </Card>
        )}
      </div>

      <ConfirmDialog
        open={!!expConfirm}
        title={tt("aa.case.expTitle", "Change business expectations?", "确认修改业务预期？")}
        confirmLabel={tt("aa.case.expOk", "Confirm & save", "确认并保存")}
        onConfirm={() => save(true)}
        onCancel={() => setExpConfirm(null)}
        busy={saving}
      >
        <div className="space-y-2 text-sm">
          <p>
            {tt(
              "aa.case.expDesc",
              "This validated case asserts different status codes / values now. Changing expectations hides real defects if done casually — the change is recorded in the audit log with your name.",
              "这条已验证用例的状态码 / 断言值发生了变化。随意修改预期可能掩盖真实缺陷 —— 此操作会以你的名义记入审计日志。",
            )}
          </p>
          {expConfirm && (
            <div className="grid gap-2 md:grid-cols-2">
              <pre className="max-h-40 overflow-auto rounded bg-muted p-2 text-[11px]">{pretty(expConfirm.before)}</pre>
              <pre className="max-h-40 overflow-auto rounded bg-muted p-2 text-[11px]">{pretty(expConfirm.after)}</pre>
            </div>
          )}
        </div>
      </ConfirmDialog>
      {!isNew && c && strengthenOpen && (
        <StrengthenLauncher
          caseIds={[c.id]}
          defaultEnvId={envId}
          onClose={() => setStrengthenOpen(false)}
          onSaved={() => {
            setStrengthenOpen(false);
            setSide("basis");
            load();
          }}
        />
      )}
      {!isNew && c && <ApiRunDialog open={runOpen} caseIds={[c.id]} defaultEnvId={envId} title={c.title} onClose={() => setRunOpen(false)} />}
      <ConfirmDialog
        open={!!weak}
        tone="danger"
        title={tt("aa.st.gateTitle", "Weak assertions on core cases", "核心用例断言强度不足")}
        confirmLabel={tt("aa.st.force", "Publish anyway", "仍然发布")}
        onConfirm={() => setStatus("published", true)}
        onCancel={() => setWeak(null)}
      >
        {weak && <WeakPublishList detail={weak} />}
      </ConfirmDialog>
    </ApiShell>
  );
}
