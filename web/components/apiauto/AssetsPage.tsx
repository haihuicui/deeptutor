"use client";

/**
 * `/api-automation/assets` — interface assets (接口资产):
 *   - 接口列表: services sidebar + searchable interface table + detail dialog
 *   - 变更记录: import jobs with added / changed / removed and impact analysis
 *   - 依赖关系: producer → consumer edges inferred from schemas
 * plus the import dialog (OpenAPI / Swagger / Postman / Apifox / YApi / HAR / cURL).
 */
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, BookOpenCheck, FileUp, Play, Search, ShieldCheck, Sparkles, Trash2, Upload } from "lucide-react";

import {
  Button,
  ConfirmDialog,
  Dialog,
  EmptyState,
  Field,
  InlineAlert,
  Select,
  Skeleton,
  StatusChip,
  FILTER_INPUT_CLASS,
  FORM_INPUT_CLASS,
  cn,
} from "@/shared/ui";
import {
  changeImpact,
  deleteDef,
  deleteService,
  detectEnvelope,
  getDef,
  getGraph,
  importDoc,
  listChanges,
  listDefVersions,
  listDefs,
  listServices,
  updateServiceEnvelope,
  updateServiceRules,
  type AffectedCase,
  type ApiDef,
  type ApiDefDetail,
  type ApiService,
  type ChangeEntry,
  type DefVersion,
  type DepGraph,
  type Envelope,
  type ImportJob,
  type ImportResult,
} from "@/lib/apiauto-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { useApps } from "@/components/webauto/ops/shared";
import {
  ApiPath,
  ApiRunDialog,
  ApiShell,
  Card,
  CaseStatusChip,
  CodeBlock,
  EnvSelect,
  MethodBadge,
  Tabs,
  errMsg,
  fmtTime,
  pretty,
  useQueryParam,
} from "./shared";

type TabKey = "defs" | "changes" | "graph";

const KIND_OPTIONS = ["auto", "openapi3", "swagger2", "postman", "apifox", "yapi", "har", "curl"];

function kindLabel(tt: WaT, kind: string) {
  switch (kind) {
    case "auto":
      return tt("aa.kind.auto", "Auto-detect", "自动识别");
    case "openapi3":
      return "OpenAPI 3";
    case "swagger2":
      return "Swagger 2";
    case "postman":
      return "Postman";
    case "apifox":
      return "Apifox";
    case "yapi":
      return "YApi";
    case "har":
      return "HAR";
    case "curl":
      return "cURL";
    case "recording":
      return tt("aa.kind.recording", "Recording", "录制");
    default:
      return kind;
  }
}

// ---------------------------------------------------------------------------
// Import
// ---------------------------------------------------------------------------

function ImportSummary({ result, onClose }: { result: ImportResult; onClose: () => void }) {
  const { tt } = useWaT();
  const s = result.stats;
  const affected = result.changes.affected_cases ?? [];
  return (
    <div className="space-y-3">
      <InlineAlert tone="success" title={tt("aa.imp.done", "Import finished", "导入完成")}>
        {tt("aa.imp.doneDesc", "{{kind}} · service “{{svc}}” · {{n}} interfaces parsed", "{{kind}} · 服务「{{svc}}」· 解析 {{n}} 个接口", {
          kind: kindLabel(tt, result.kind),
          svc: result.service.name,
          n: s.total ?? 0,
        })}
      </InlineAlert>
      <div className="grid grid-cols-3 gap-2 text-center sm:grid-cols-6">
        {(
          [
            ["added", tt("aa.imp.added", "Added", "新增")],
            ["changed", tt("aa.imp.changed", "Changed", "变更")],
            ["removed", tt("aa.imp.removed", "Removed", "下线")],
            ["restored", tt("aa.imp.restored", "Restored", "恢复")],
            ["unchanged", tt("aa.imp.unchanged", "Unchanged", "未变")],
            ["cases_created", tt("aa.imp.cases", "Cases", "用例")],
          ] as const
        ).map(([k, label]) => (
          <div key={k} className="rounded-lg border border-border py-2">
            <div className="text-lg font-semibold tabular-nums">{(s as Record<string, number | undefined>)[k] ?? 0}</div>
            <div className="text-xs text-muted-foreground">{label}</div>
          </div>
        ))}
      </div>
      {(result.changes.breaking ?? 0) > 0 && (
        <InlineAlert tone="warning" title={tt("aa.imp.breaking", "{{n}} breaking changes", "{{n}} 处破坏性变更", { n: result.changes.breaking ?? 0 })}>
          {affected.length
            ? tt("aa.imp.affected", "{{n}} existing cases may be affected:", "{{n}} 条已有用例可能受影响：", { n: affected.length })
            : tt("aa.imp.noAffected", "No existing case references them.", "暂无用例引用这些接口。")}
          {affected.length > 0 && <AffectedList cases={affected} />}
        </InlineAlert>
      )}
      {result.suggested_url && (
        <div className="text-xs text-muted-foreground">
          {tt(
            "aa.imp.suggested",
            "The document declares server {{url}} — set it as the service URL in Environments & auth.",
            "文档声明的服务地址为 {{url}} —— 请在「环境与鉴权」中配置为该服务的地址。",
            { url: result.suggested_url },
          )}
        </div>
      )}
      {result.warnings.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground">
            {tt("aa.imp.warnings", "{{n}} warnings", "{{n}} 条解析提示", { n: result.warnings.length })}
          </summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {result.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="flex justify-end gap-2">
        {result.case_ids.length > 0 && (
          <Link href={`/api-automation/cases?service=${result.service.id}`}>
            <Button variant="secondary">{tt("aa.imp.viewCases", "View imported cases", "查看导入的用例")}</Button>
          </Link>
        )}
        <Link href={`/api-automation/generate?service=${result.service.id}`}>
          <Button variant="secondary">
            <Sparkles className="mr-1.5 h-4 w-4" />
            {tt("aa.imp.generate", "Generate cases", "生成用例")}
          </Button>
        </Link>
        <Button onClick={onClose}>{tt("aa.done", "Done", "完成")}</Button>
      </div>
    </div>
  );
}

function AffectedList({ cases }: { cases: AffectedCase[] }) {
  return (
    <ul className="mt-1 space-y-0.5">
      {cases.slice(0, 20).map((c) => (
        <li key={c.id} className="flex items-center gap-2 text-xs">
          <Link href={`/api-automation/cases/${c.id}`} className="truncate hover:underline">
            #{c.id} {c.title}
          </Link>
          <CaseStatusChip status={c.status} />
        </li>
      ))}
      {cases.length > 20 && <li className="text-xs">… +{cases.length - 20}</li>}
    </ul>
  );
}

function ImportDialog({
  open,
  onClose,
  services,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  services: ApiService[];
  onImported: () => void;
}) {
  const { tt } = useWaT();
  const { apps } = useApps();
  const [mode, setMode] = useState<"url" | "paste" | "file">("url");
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [filename, setFilename] = useState("");
  const [kind, setKind] = useState("auto");
  const [appId, setAppId] = useState("");
  const [serviceId, setServiceId] = useState("");
  const [serviceName, setServiceName] = useState("");
  const [createCases, setCreateCases] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ImportResult | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setResult(null);
      setError("");
    }
  }, [open]);

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > 20 * 1024 * 1024) {
      setError(tt("aa.imp.tooLarge", "File is larger than 20 MB", "文件超过 20 MB"));
      return;
    }
    setText(await f.text());
    setFilename(f.name);
  };

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await importDoc({
        url: mode === "url" ? url.trim() : undefined,
        text: mode === "url" ? undefined : text,
        filename: mode === "file" ? filename : undefined,
        kind,
        app_id: appId ? Number(appId) : null,
        service_id: serviceId ? Number(serviceId) : null,
        service_name: serviceId ? undefined : serviceName.trim() || undefined,
        create_cases: createCases,
      });
      setResult(res);
      onImported();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const ready = mode === "url" ? /^https?:\/\//.test(url.trim()) : text.trim().length > 0;
  const svcOptions = [
    { value: "", label: tt("aa.imp.newService", "New / match by name", "新建或按名称匹配") },
    ...services.map((s) => ({ value: String(s.id), label: s.name })),
  ];

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="lg"
      busy={busy}
      title={tt("aa.imp.title", "Import API document", "导入接口文档")}
      description={tt(
        "aa.imp.desc",
        "Supports OpenAPI 3 / Swagger 2 (JSON or YAML), Postman v2.1, Apifox, YApi, HAR and cURL. Re-importing the same service detects changes.",
        "支持 OpenAPI 3 / Swagger 2（JSON 或 YAML）、Postman v2.1、Apifox、YApi、HAR 与 cURL。同一服务重复导入会自动识别变更。",
      )}
      footer={
        result ? undefined : (
          <>
            <Button variant="secondary" onClick={onClose} disabled={busy}>
              {tt("aa.cancel", "Cancel", "取消")}
            </Button>
            <Button onClick={submit} disabled={!ready || busy}>
              <Upload className="mr-1.5 h-4 w-4" />
              {busy ? tt("aa.imp.importing", "Importing…", "导入中…") : tt("aa.imp.submit", "Import", "导入")}
            </Button>
          </>
        )
      }
    >
      {result ? (
        <ImportSummary result={result} onClose={onClose} />
      ) : (
        <div className="space-y-3">
          <Tabs
            value={mode}
            onChange={setMode}
            tabs={[
              { key: "url", label: tt("aa.imp.fromUrl", "From URL", "URL 拉取") },
              { key: "file", label: tt("aa.imp.fromFile", "Upload file", "上传文件") },
              { key: "paste", label: tt("aa.imp.fromPaste", "Paste", "粘贴内容") },
            ]}
          />
          {mode === "url" && (
            <Field label={tt("aa.imp.url", "Document URL", "文档地址")} hint={tt("aa.imp.urlHint", "e.g. https://petstore3.swagger.io/api/v3/openapi.json", "例如 https://petstore3.swagger.io/api/v3/openapi.json")}>
              <input className={FORM_INPUT_CLASS} value={url} onChange={(e) => setUrl(e.target.value)} placeholder={tt("aa.imp.urlPh", "https://…/openapi.json", "https://…/openapi.json")} />
            </Field>
          )}
          {mode === "file" && (
            <div
              className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed border-border px-4 py-6 text-sm text-muted-foreground hover:border-primary/50"
              onClick={() => fileRef.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                void onFile(e.dataTransfer.files?.[0]);
              }}
            >
              <FileUp className="h-6 w-6" />
              {filename ? (
                <span className="text-foreground">
                  {filename} · {tt("aa.unit.kb", "{{n}} KB", "{{n}} KB", { n: Math.round(text.length / 1024) })}
                </span>
              ) : (
                tt("aa.imp.drop", "Click or drop a .json / .yaml / .har / .txt file", "点击或拖入 .json / .yaml / .har / .txt 文件")
              )}
              <input
                ref={fileRef}
                type="file"
                className="hidden"
                accept=".json,.yaml,.yml,.har,.txt,.sh"
                onChange={(e) => void onFile(e.target.files?.[0])}
              />
            </div>
          )}
          {mode === "paste" && (
            <textarea
              className={cn(FORM_INPUT_CLASS, "h-48 font-mono text-xs")}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={tt("aa.imp.pasteHint", "Paste the JSON / YAML document or one or more curl commands", "粘贴 JSON / YAML 文档，或一条或多条 curl 命令")}
            />
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={tt("aa.imp.kind", "Format", "格式")}>
              <Select value={kind} onChange={setKind} aria-label={tt("aa.imp.kind", "Format", "格式")} options={KIND_OPTIONS.map((k) => ({ value: k, label: kindLabel(tt, k) }))} />
            </Field>
            <Field label={tt("aa.imp.app", "Application", "所属应用")}>
              <Select
                value={appId}
                onChange={setAppId}
                aria-label={tt("aa.imp.app", "Application", "所属应用")}
                options={[{ value: "", label: tt("aa.imp.noApp", "Not linked", "不关联") }, ...apps.map((a) => ({ value: String(a.id), label: a.name }))]}
              />
            </Field>
            <Field label={tt("aa.imp.service", "Target service", "目标服务")}>
              <Select value={serviceId} onChange={setServiceId} aria-label={tt("aa.imp.service", "Target service", "目标服务")} options={svcOptions} />
            </Field>
            {!serviceId && (
              <Field label={tt("aa.imp.serviceName", "Service name", "服务名称")} hint={tt("aa.imp.serviceNameHint", "Defaults to the document title", "默认使用文档标题")}>
                <input className={FORM_INPUT_CLASS} value={serviceName} onChange={(e) => setServiceName(e.target.value)} />
              </Field>
            )}
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={createCases} onChange={(e) => setCreateCases(e.target.checked)} />
            {tt(
              "aa.imp.createCases",
              "Also create draft cases from requests / tests in the document (Postman, HAR, cURL)",
              "同时把文档中的请求 / 测试脚本转成草稿用例（Postman、HAR、cURL）",
            )}
          </label>
          {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        </div>
      )}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Interface detail
// ---------------------------------------------------------------------------

function levelChip(tt: WaT, level?: string) {
  if (level === "breaking") return <StatusChip tone="danger">{tt("aa.lvl.breaking", "Breaking", "破坏性")}</StatusChip>;
  if (level === "non_breaking" || level === "compatible") return <StatusChip tone="info">{tt("aa.lvl.compatible", "Compatible", "兼容")}</StatusChip>;
  return <StatusChip tone="neutral">{tt("aa.lvl.none", "Cosmetic", "无影响")}</StatusChip>;
}

function DefDialog({
  defId,
  onClose,
  onDeleted,
  onRun,
}: {
  defId: number | null;
  onClose: () => void;
  onDeleted: () => void;
  /** run the interface's cases (the run dialog is rendered by the page, not nested in this dialog) */
  onRun: (def: ApiDefDetail) => void;
}) {
  const { tt, lang } = useWaT();
  const [def, setDef] = useState<ApiDefDetail | null>(null);
  const [versions, setVersions] = useState<DefVersion[]>([]);
  const [tab, setTab] = useState<"spec" | "cases" | "versions">("spec");
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);

  useEffect(() => {
    if (defId == null) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset when another interface opens
    setDef(null);
    setTab("spec");
    setError("");
    Promise.all([getDef(defId), listDefVersions(defId)])
      .then(([d, v]) => {
        setDef(d);
        setVersions(v);
      })
      .catch((err) => setError(errMsg(err)));
  }, [defId]);

  const remove = async () => {
    if (!def) return;
    try {
      await deleteDef(def.id);
      setConfirm(false);
      onDeleted();
      onClose();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <Dialog
      open={defId != null}
      onClose={onClose}
      size="xl"
      title={def ? `${def.method} ${def.path}` : tt("aa.def.loading", "Interface", "接口详情")}
      description={def ? def.summary || def.operation_id : undefined}
      footer={
        def ? (
          <>
            <Button variant="ghost" onClick={() => setConfirm(true)}>
              <Trash2 className="mr-1.5 h-4 w-4" />
              {tt("aa.delete", "Delete", "删除")}
            </Button>
            <Link href={`/api-automation/cases/new?def=${def.id}`}>
              <Button variant="secondary">{tt("aa.def.newCase", "New case", "新建用例")}</Button>
            </Link>
            <Link href={`/api-automation/generate?defs=${def.id}`}>
              <Button>
                <Sparkles className="mr-1.5 h-4 w-4" />
                {tt("aa.def.generate", "Generate cases", "生成用例")}
              </Button>
            </Link>
          </>
        ) : undefined
      }
    >
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!def ? (
        !error && <Skeleton className="h-48" />
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span>{def.service?.name}</span>
            <span>·</span>
            <span>v{def.version}</span>
            <span>·</span>
            <span>{kindLabel(tt, def.source)}</span>
            {def.status !== "active" && <StatusChip tone={def.status === "removed" ? "danger" : "warning"}>{def.status}</StatusChip>}
            {def.security.length > 0 && <StatusChip tone="info">{tt("aa.def.auth", "Auth: {{s}}", "鉴权：{{s}}", { s: def.security.join(", ") })}</StatusChip>}
            {def.tags.map((t) => (
              <span key={t} className="rounded bg-muted px-1.5 py-0.5">
                {t}
              </span>
            ))}
          </div>
          <Tabs
            value={tab}
            onChange={setTab}
            tabs={[
              { key: "spec", label: tt("aa.def.spec", "Definition", "接口定义") },
              { key: "cases", label: tt("aa.def.cases", "Cases", "关联用例"), count: def.cases.length },
              { key: "versions", label: tt("aa.def.versions", "Versions", "版本"), count: versions.length },
            ]}
          />
          {tab === "spec" && (
            <div className="space-y-3">
              {def.description && <p className="whitespace-pre-wrap text-sm text-muted-foreground">{def.description}</p>}
              <div>
                <h3 className="mb-1 text-sm font-medium">{tt("aa.def.params", "Parameters", "参数")}</h3>
                {def.params.length === 0 ? (
                  <div className="text-xs text-muted-foreground">—</div>
                ) : (
                  <table className="w-full text-xs">
                    <thead className="text-left text-muted-foreground">
                      <tr>
                        <th className="py-1 font-normal">{tt("aa.def.pName", "Name", "名称")}</th>
                        <th className="py-1 font-normal">{tt("aa.def.pIn", "In", "位置")}</th>
                        <th className="py-1 font-normal">{tt("aa.def.pType", "Type", "类型")}</th>
                        <th className="py-1 font-normal">{tt("aa.def.pDesc", "Description", "说明")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {def.params.map((p) => (
                        <tr key={`${p.in}-${p.name}`} className="border-t border-border">
                          <td className="py-1 font-mono">
                            {p.name}
                            {p.required && <span className="text-destructive">*</span>}
                          </td>
                          <td className="py-1">{p.in}</td>
                          <td className="py-1 font-mono">{String((p.schema as { type?: string } | undefined)?.type ?? "")}</td>
                          <td className="py-1 text-muted-foreground">{p.description}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
              {def.body?.schema && (
                <div>
                  <h3 className="mb-1 text-sm font-medium">
                    {tt("aa.def.body", "Request body", "请求体")} <span className="font-normal text-muted-foreground">{def.body.content_type}</span>
                  </h3>
                  <CodeBlock value={pretty(def.body.schema)} maxHeight={240} />
                </div>
              )}
              <div>
                <h3 className="mb-1 text-sm font-medium">{tt("aa.def.responses", "Responses", "响应")}</h3>
                <div className="space-y-1">
                  {Object.entries(def.responses).map(([code, r]) => (
                    <details key={code} className="rounded-lg border border-border px-2 py-1 text-xs">
                      <summary className="cursor-pointer">
                        <span className={cn("font-mono font-semibold", code.startsWith("2") ? "text-emerald-600" : "text-amber-600")}>{code}</span>{" "}
                        <span className="text-muted-foreground">{r.description}</span>
                      </summary>
                      {r.schema && <CodeBlock value={pretty(r.schema)} maxHeight={220} className="mt-1" />}
                    </details>
                  ))}
                </div>
              </div>
            </div>
          )}
          {tab === "cases" && def.cases.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => onRun(def)}>
                <Play className="mr-1 h-3.5 w-3.5" />
                {tt("aa.def.runAll", "Run all cases", "全部执行")}
              </Button>
              <span className="text-xs text-muted-foreground">
                {tt("aa.def.runAllHint", "Includes multi-step cases that call this interface", "包括调用了此接口的多步骤链路用例")}
              </span>
              <Link href={`/api-automation/cases?def=${def.id}`} className="ml-auto inline-flex items-center gap-1 text-xs text-primary hover:underline">
                {tt("aa.def.openInLibrary", "Open in case library", "在用例库中查看")}
                <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          )}
          {tab === "cases" &&
            (def.cases.length === 0 ? (
              <EmptyState compact title={tt("aa.def.noCases", "No case covers this interface yet", "还没有用例覆盖此接口")} />
            ) : (
              <ul className="divide-y divide-border">
                {def.cases.map((c) => (
                  <li key={c.id} className="flex items-center gap-2 py-1.5 text-sm">
                    <Link href={`/api-automation/cases/${c.id}`} className="min-w-0 flex-1 truncate hover:underline">
                      #{c.id} {c.title}
                    </Link>
                    <CaseStatusChip status={c.status} />
                    <span className="w-16 text-right text-xs text-muted-foreground">{c.last_status || "—"}</span>
                  </li>
                ))}
              </ul>
            ))}
          {tab === "versions" && (
            <ul className="space-y-2">
              {versions.map((v) => (
                <li key={v.id} className="rounded-lg border border-border px-3 py-2 text-sm">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">v{v.version}</span>
                    {v.version > 1 && levelChip(tt, v.change_level)}
                    <span className="ml-auto text-xs text-muted-foreground">{fmtTime(v.created_at, lang)}</span>
                  </div>
                  {v.diff.length > 0 && (
                    <ul className="mt-1 space-y-0.5 text-xs">
                      {v.diff.map((d, i) => (
                        <li key={i} className={cn(d.level === "breaking" && "text-destructive")}>
                          {d.kind} · <span className="font-mono">{d.where}</span> {d.detail}
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <ConfirmDialog
        open={confirm}
        tone="danger"
        title={tt("aa.def.deleteTitle", "Delete this interface?", "删除该接口？")}
        confirmLabel={tt("aa.delete", "Delete", "删除")}
        onConfirm={remove}
        onCancel={() => setConfirm(false)}
      >
        {tt("aa.def.deleteDesc", "Cases stay, but lose the link to this interface.", "用例会保留，但不再关联此接口。")}
      </ConfirmDialog>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Interfaces tab
// ---------------------------------------------------------------------------

function DefsTab({
  services,
  serviceId,
  setServiceId,
  reloadKey,
  onChanged,
}: {
  services: ApiService[];
  serviceId: string;
  setServiceId: (v: string) => void;
  reloadKey: number;
  onChanged: () => void;
}) {
  const { tt } = useWaT();
  const [defs, setDefs] = useState<ApiDef[] | null>(null);
  const [q, setQ] = useState("");
  const [showRemoved, setShowRemoved] = useState(false);
  const [openDef, setOpenDef] = useState<number | null>(null);
  const [runDef, setRunDef] = useState<ApiDefDetail | null>(null);
  const [error, setError] = useState("");
  const [delSvc, setDelSvc] = useState<ApiService | null>(null);
  const selected = services.find((s) => String(s.id) === serviceId) ?? null;

  const load = useCallback(async () => {
    try {
      setDefs(await listDefs({ service_id: serviceId ? Number(serviceId) : null, include_removed: showRemoved }));
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [serviceId, showRemoved]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    load();
  }, [load, reloadKey]);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!defs) return [];
    if (!needle) return defs;
    return defs.filter((d) =>
      [d.method, d.path, d.summary, d.operation_id, ...d.tags].some((s) => (s || "").toLowerCase().includes(needle)),
    );
  }, [defs, q]);

  const removeService = async () => {
    if (!delSvc) return;
    try {
      await deleteService(delSvc.id);
      setDelSvc(null);
      if (serviceId === String(delSvc.id)) setServiceId("");
      onChanged();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
      <Card className="h-fit p-2">
        <div className="px-2 py-1 text-xs font-medium text-muted-foreground">{tt("aa.assets.services", "Services", "服务")}</div>
        <button
          type="button"
          onClick={() => setServiceId("")}
          className={cn("w-full rounded-lg px-2 py-1.5 text-left text-sm", !serviceId ? "bg-muted font-medium" : "hover:bg-muted/60")}
        >
          {tt("aa.assets.allServices", "All services", "全部服务")}
        </button>
        {services.map((s) => (
          <div key={s.id} className={cn("group flex items-center rounded-lg", serviceId === String(s.id) ? "bg-muted" : "hover:bg-muted/60")}>
            <button type="button" onClick={() => setServiceId(String(s.id))} className="min-w-0 flex-1 truncate px-2 py-1.5 text-left text-sm">
              {s.name}
              {s.meta?.source_kind && <span className="ml-1 text-[10px] text-muted-foreground">{kindLabel(tt, s.meta.source_kind)}</span>}
            </button>
            <button
              type="button"
              aria-label={tt("aa.assets.deleteService", "Delete service", "删除服务")}
              onClick={() => setDelSvc(s)}
              className="mr-1 hidden rounded p-1 text-muted-foreground hover:text-destructive group-hover:block"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </Card>
      <div className="min-w-0 space-y-3">
        {selected && <EnvelopeBar service={selected} onChanged={onChanged} />}
        {selected && <RulesBar service={selected} onChanged={onChanged} />}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <input
              className={cn(FILTER_INPUT_CLASS, "w-full pl-9")}
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={tt("aa.assets.search", "Search path, summary, tag…", "搜索路径、名称、标签…")}
            />
          </div>
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground">
            <input type="checkbox" checked={showRemoved} onChange={(e) => setShowRemoved(e.target.checked)} />
            {tt("aa.assets.showRemoved", "Show removed", "显示已下线")}
          </label>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {!defs ? (
          <Skeleton className="h-64" />
        ) : shown.length === 0 ? (
          <EmptyState compact title={tt("aa.assets.noDefs", "No interfaces match", "没有匹配的接口")} />
        ) : (
          <div className="overflow-hidden rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-normal">{tt("aa.assets.colApi", "Interface", "接口")}</th>
                  <th className="hidden px-3 py-2 font-normal md:table-cell">{tt("aa.assets.colSummary", "Summary", "名称")}</th>
                  <th className="hidden px-3 py-2 font-normal lg:table-cell">{tt("aa.assets.colService", "Service", "服务")}</th>
                  <th className="px-3 py-2 text-right font-normal">{tt("aa.assets.colCases", "Cases", "用例")}</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((d) => (
                  <tr
                    key={d.id}
                    onClick={() => setOpenDef(d.id)}
                    className={cn("cursor-pointer border-t border-border hover:bg-muted/40", d.status === "removed" && "opacity-50")}
                  >
                    <td className="max-w-[360px] px-3 py-2">
                      <span className="flex items-center gap-2">
                        <MethodBadge method={d.method} />
                        <span className={cn("truncate font-mono text-[13px]", d.status === "removed" && "line-through")}>{d.path}</span>
                        {d.status === "deprecated" && <StatusChip tone="warning">{tt("aa.assets.deprecated", "Deprecated", "已废弃")}</StatusChip>}
                      </span>
                    </td>
                    <td className="hidden max-w-[280px] truncate px-3 py-2 text-muted-foreground md:table-cell">{d.summary || d.operation_id}</td>
                    <td className="hidden px-3 py-2 text-xs text-muted-foreground lg:table-cell">{d.service_name}</td>
                    <td className={cn("px-3 py-2 text-right tabular-nums", !d.case_count && "text-amber-600")}>
                      {d.case_count ? (
                        <Link
                          href={`/api-automation/cases?def=${d.id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="hover:underline"
                          title={tt("aa.assets.casesOfDef", "Show the cases of this interface", "查看此接口的用例")}
                        >
                          {d.case_count}
                        </Link>
                      ) : (
                        0
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="text-xs text-muted-foreground">
          {tt("aa.assets.count", "{{n}} interfaces", "共 {{n}} 个接口", { n: shown.length })}
        </div>
      </div>
      <DefDialog
        defId={openDef}
        onClose={() => setOpenDef(null)}
        onDeleted={onChanged}
        onRun={(d) => {
          setOpenDef(null);
          setRunDef(d);
        }}
      />
      <ApiRunDialog
        open={!!runDef}
        cases={runDef?.cases ?? null}
        title={runDef ? `${runDef.method} ${runDef.path}` : ""}
        onClose={() => setRunDef(null)}
      />
      <ConfirmDialog
        open={!!delSvc}
        tone="danger"
        title={tt("aa.assets.deleteServiceTitle", "Delete service “{{name}}”?", "删除服务「{{name}}」？", { name: delSvc?.name ?? "" })}
        confirmLabel={tt("aa.delete", "Delete", "删除")}
        onConfirm={removeService}
        onCancel={() => setDelSvc(null)}
      >
        {tt("aa.assets.deleteServiceDesc", "All of its interfaces and version history are deleted. Cases are kept.", "该服务下的接口与版本历史将被删除，用例会保留。")}
      </ConfirmDialog>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Business success envelope (per service)
// ---------------------------------------------------------------------------

function envelopeOf(svc: ApiService): Envelope | null {
  const e = svc.meta?.envelope;
  return e && e.enabled && "code_path" in e ? e : null;
}

function envelopeSummary(tt: WaT, e: Envelope) {
  const ok = e.success.map((v) => JSON.stringify(v)).join(" / ");
  return tt("aa.env2.summary", "Success when {{path}} ∈ {{ok}}", "{{path}} 为 {{ok}} 时业务成功", { path: e.code_path, ok });
}

function EnvelopeBar({ service, onChanged }: { service: ApiService; onChanged: () => void }) {
  const { tt } = useWaT();
  const [open, setOpen] = useState(false);
  const env = envelopeOf(service);
  const disabled = service.meta?.envelope && !service.meta.envelope.enabled;
  return (
    <Card className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
      <ShieldCheck className={cn("h-4 w-4 shrink-0", env ? "text-emerald-600" : "text-muted-foreground")} />
      <span className="font-medium">{tt("aa.env2.title", "Business success rule", "业务成功约定")}</span>
      <span className="min-w-0 flex-1 truncate text-muted-foreground">
        {env ? (
          <>
            <span className="font-mono text-[12px]">{envelopeSummary(tt, env)}</span>
            {env.errors_http_200 && <span className="ml-2">· {tt("aa.env2.http200Short", "errors return HTTP 200", "错误也返回 HTTP 200")}</span>}
            {env.source === "auto" && (
              <StatusChip tone="warning" className="ml-2">
                {tt("aa.env2.auto", "Auto-detected", "自动识别")}
              </StatusChip>
            )}
          </>
        ) : disabled ? (
          tt("aa.env2.off", "Off — cases are judged by HTTP status and their own assertions only", "已关闭 —— 仅按 HTTP 状态码与用例自身断言判定")
        ) : (
          tt("aa.env2.none", "Not set — detected automatically at the next generation if responses look like {code, message, data}", "未设置 —— 下次生成用例时若响应形如 {code, message, data} 将自动识别")
        )}
      </span>
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        {tt("aa.edit", "Edit", "编辑")}
      </Button>
      {open && <EnvelopeDialog service={service} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); onChanged(); }} />}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Business-rule knowledge base (per service, P2-C)
// ---------------------------------------------------------------------------

const RULES_PLACEHOLDER = `# 一行一条，可写编号（R1: …），未写编号的自动编号
R1: 加购成功后购物车商品总数增加相应数量
R2: 库存不足时加购失败，返回业务码 1400005
R3: 下单成功后订单状态为 pending，金额 = 商品单价 × 数量 + 运费`;

function rulesCount(text: string) {
  return text.split(/\r?\n/).filter((l) => l.trim() && !l.trim().startsWith("#")).length;
}

function RulesBar({ service, onChanged }: { service: ApiService; onChanged: () => void }) {
  const { tt } = useWaT();
  const [open, setOpen] = useState(false);
  const n = rulesCount(service.meta?.business_rules ?? "");
  return (
    <Card className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
      <BookOpenCheck className={cn("h-4 w-4 shrink-0", n ? "text-emerald-600" : "text-muted-foreground")} />
      <span className="font-medium">{tt("aa.rules.title", "Business rules", "业务规则知识库")}</span>
      <span className="min-w-0 flex-1 truncate text-muted-foreground">
        {n
          ? tt("aa.rules.count", "{{n}} rules — AI cites them as the basis of expected values", "{{n}} 条规则 —— AI 以此作为期望值依据并标注引用", { n })
          : tt("aa.rules.none", "None — expected business values without a document basis are marked pending review", "未填写 —— 没有文档依据的业务期望值会被标记为待确认")}
      </span>
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        {tt("aa.edit", "Edit", "编辑")}
      </Button>
      {open && (
        <RulesDialog
          service={service}
          onClose={() => setOpen(false)}
          onSaved={() => {
            setOpen(false);
            onChanged();
          }}
        />
      )}
    </Card>
  );
}

function RulesDialog({ service, onClose, onSaved }: { service: ApiService; onClose: () => void; onSaved: () => void }) {
  const { tt } = useWaT();
  const [text, setText] = useState(service.meta?.business_rules ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await updateServiceRules(service.id, text);
      onSaved();
    } catch (err) {
      setError(errMsg(err));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onClose={onClose}
      busy={busy}
      size="lg"
      title={tt("aa.rules.dlgTitle", "Business rules · {{name}}", "业务规则知识库 · {{name}}", { name: service.name })}
      description={tt(
        "aa.rules.dlgDesc",
        "Requirements the API must satisfy, one per line. Generation and AI strengthening use them as the basis of expected values (source: business rule + id); a cited value must appear in the rule, otherwise it is marked pending review.",
        "接口必须满足的业务要求，一行一条。智能生成与 AI 增强断言会据此给出期望值（来源：业务规则 + 编号）；引用的值必须出现在规则原文中，否则标记为待确认。",
      )}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {tt("aa.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={save} disabled={busy}>
            {busy ? tt("aa.saving", "Saving…", "保存中…") : tt("aa.save", "Save", "保存")}
          </Button>
        </>
      }
    >
      <div className="space-y-2">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        <textarea
          className={cn(FORM_INPUT_CLASS, "h-64 w-full font-mono text-xs")}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={RULES_PLACEHOLDER}
          aria-label={tt("aa.rules.title", "Business rules", "业务规则知识库")}
          maxLength={20000}
        />
        <div className="text-xs text-muted-foreground">{tt("aa.rules.n", "{{n}} rules", "{{n}} 条规则", { n: rulesCount(text) })}</div>
      </div>
    </Dialog>
  );
}

function EnvelopeDialog({ service, onClose, onSaved }: { service: ApiService; onClose: () => void; onSaved: () => void }) {
  const { tt } = useWaT();
  const init = envelopeOf(service);
  const [enabled, setEnabled] = useState(!!init || !service.meta?.envelope);
  const [codePath, setCodePath] = useState(init?.code_path ?? "$.code");
  const [success, setSuccess] = useState((init?.success ?? [200]).map(String).join(", "));
  const [messagePath, setMessagePath] = useState(init?.message_path ?? "$.message");
  const [dataPath, setDataPath] = useState(init?.data_path ?? "$.data");
  const [http200, setHttp200] = useState(init?.errors_http_200 ?? true);
  const [enforce, setEnforce] = useState(init?.enforce ?? true);
  const [envId, setEnvId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const detect = async () => {
    setBusy(true);
    setError("");
    setNote("");
    try {
      const r = await detectEnvelope(service.id, { env_id: envId });
      if (!r.envelope) {
        setNote(tt("aa.env2.notFound", "No common {code, message, data} envelope found in {{n}} responses.", "在 {{n}} 个响应中未发现统一的 {code, message, data} 结构。", { n: r.samples }));
      } else {
        const e = r.envelope;
        setEnabled(true);
        setCodePath(e.code_path);
        setSuccess(e.success.map(String).join(", "));
        setMessagePath(e.message_path);
        setDataPath(e.data_path);
        setHttp200(e.errors_http_200);
        setNote(tt("aa.env2.found", "Detected from {{n}} responses: {{d}}", "根据 {{n}} 个响应识别：{{d}}", { n: r.samples, d: r.description }));
      }
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      if (!enabled) await updateServiceEnvelope(service.id, null);
      else
        await updateServiceEnvelope(service.id, {
          enabled: true,
          code_path: codePath.trim(),
          success: success.split(/[,，]/).map((v) => v.trim()).filter(Boolean),
          message_path: messagePath.trim(),
          data_path: dataPath.trim(),
          errors_http_200: http200,
          enforce,
        });
      onSaved();
    } catch (err) {
      setError(errMsg(err));
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      onClose={onClose}
      busy={busy}
      size="lg"
      title={tt("aa.env2.dlgTitle", "Business success rule · {{name}}", "业务成功约定 · {{name}}", { name: service.name })}
      description={tt(
        "aa.env2.dlgDesc",
        "Many APIs answer HTTP 200 even on failure and put the verdict in the body (e.g. code = 200). With this rule, positive cases also check the business code and negative cases expect it to fail.",
        "很多接口失败时也返回 HTTP 200，真正的结果在响应体里（如 code = 200）。设置后，正向用例会同时校验业务码，反向用例期望业务失败。",
      )}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {tt("aa.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={save} disabled={busy}>
            {tt("aa.save", "Save", "保存")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {note && <InlineAlert tone="info">{note}</InlineAlert>}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          {tt("aa.env2.enabled", "Judge business success by the response body", "按响应体判定业务成功")}
        </label>
        {enabled && (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={tt("aa.env2.codePath", "Code field (JSONPath)", "业务码字段（JSONPath）")}>
                <input className={cn(FORM_INPUT_CLASS, "font-mono")} value={codePath} onChange={(e) => setCodePath(e.target.value)} />
              </Field>
              <Field label={tt("aa.env2.success", "Success values (comma separated)", "成功值（逗号分隔）")}>
                <input className={cn(FORM_INPUT_CLASS, "font-mono")} value={success} onChange={(e) => setSuccess(e.target.value)} />
              </Field>
              <Field label={tt("aa.env2.messagePath", "Message field", "消息字段")} hint={tt("aa.optional", "Optional", "可选")}>
                <input className={cn(FORM_INPUT_CLASS, "font-mono")} value={messagePath} onChange={(e) => setMessagePath(e.target.value)} />
              </Field>
              <Field label={tt("aa.env2.dataPath", "Data field", "数据字段")} hint={tt("aa.optional", "Optional", "可选")}>
                <input className={cn(FORM_INPUT_CLASS, "font-mono")} value={dataPath} onChange={(e) => setDataPath(e.target.value)} />
              </Field>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={http200} onChange={(e) => setHttp200(e.target.checked)} />
              {tt("aa.env2.http200", "Errors are also returned with HTTP 200 (negative cases judge by the business code)", "错误也以 HTTP 200 返回（反向用例按业务码判定）")}
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={enforce} onChange={(e) => setEnforce(e.target.checked)} />
              {tt("aa.env2.enforce", "Also check existing positive cases that have no business-code assertion", "对没有业务码断言的已有正向用例也进行校验")}
            </label>
          </>
        )}
        <div className="flex flex-wrap items-end gap-2 border-t border-border pt-3">
          <Field
            label={tt("aa.env2.detectEnv", "Probe environment", "探测环境")}
            hint={tt("aa.env2.detectHint", "Recent run results are used first; safe GET requests are sent only when there are too few.", "优先使用最近的执行结果；样本不足时才发送安全的 GET 请求。")}
          >
            <EnvSelect value={envId} onChange={setEnvId} className="min-w-[220px]" />
          </Field>
          <Button variant="secondary" onClick={detect} disabled={busy}>
            <Sparkles className="mr-1.5 h-4 w-4" />
            {tt("aa.env2.detect", "Detect", "自动识别")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Changes tab
// ---------------------------------------------------------------------------

function ChangeList({ title, entries, tone }: { title: string; entries?: ChangeEntry[]; tone: string }) {
  const { tt } = useWaT();
  if (!entries?.length) return null;
  return (
    <div>
      <div className={cn("mb-1 text-xs font-medium", tone)}>
        {title} ({entries.length})
      </div>
      <ul className="space-y-1">
        {entries.map((e) => (
          <li key={e.id} className="text-xs">
            <span className="flex items-center gap-2">
              <ApiPath method={e.method} path={e.path} />
              {e.level && levelChip(tt, e.level)}
            </span>
            {e.changes && e.changes.length > 0 && (
              <ul className="ml-[60px] mt-0.5 space-y-0.5 text-muted-foreground">
                {e.changes.map((c, i) => (
                  <li key={i} className={cn(c.level === "breaking" && "text-destructive")}>
                    {c.kind} · <span className="font-mono">{c.where}</span> {c.detail}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ChangesTab({ serviceId, reloadKey }: { serviceId: string; reloadKey: number }) {
  const { tt, lang } = useWaT();
  const [jobs, setJobs] = useState<ImportJob[] | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [impact, setImpact] = useState<Record<number, { affected: AffectedCase[]; touched: AffectedCase[] }>>({});
  const [error, setError] = useState("");

  useEffect(() => {
    listChanges({ service_id: serviceId ? Number(serviceId) : null, limit: 50 })
      .then((j) => {
        setJobs(j);
        setError("");
      })
      .catch((err) => setError(errMsg(err)));
  }, [serviceId, reloadKey]);

  const analyse = async (id: number) => {
    try {
      const res = await changeImpact(id);
      setImpact((m) => ({ ...m, [id]: { affected: res.affected_cases, touched: res.touched_cases } }));
    } catch (err) {
      setError(errMsg(err));
    }
  };

  if (error) return <InlineAlert tone="danger">{error}</InlineAlert>;
  if (!jobs) return <Skeleton className="h-48" />;
  if (!jobs.length) return <EmptyState compact title={tt("aa.chg.empty", "No imports yet", "还没有导入记录")} />;
  return (
    <div className="space-y-2">
      {jobs.map((j) => {
        const s = j.stats;
        const breaking = j.changes?.breaking ?? 0;
        const isOpen = open === j.id;
        return (
          <Card key={j.id} className="p-3">
            <button type="button" className="flex w-full flex-wrap items-center gap-2 text-left" onClick={() => setOpen(isOpen ? null : j.id)}>
              <span className="font-medium">#{j.id}</span>
              <StatusChip tone="neutral">{kindLabel(tt, j.kind)}</StatusChip>
              <span className="max-w-[280px] truncate text-sm text-muted-foreground">{j.filename}</span>
              <span className="text-xs text-muted-foreground">
                +{s.added ?? 0} · ~{s.changed ?? 0} · −{s.removed ?? 0}
              </span>
              {breaking > 0 && (
                <StatusChip tone="danger" icon={<AlertTriangle className="h-3 w-3" />}>
                  {tt("aa.chg.breaking", "{{n}} breaking", "{{n}} 处破坏性", { n: breaking })}
                </StatusChip>
              )}
              <span className="ml-auto text-xs text-muted-foreground">
                {j.created_by} · {fmtTime(j.created_at, lang)}
              </span>
            </button>
            {isOpen && (
              <div className="mt-3 space-y-3 border-t border-border pt-3">
                <ChangeList title={tt("aa.imp.changed", "Changed", "变更")} entries={j.changes?.changed} tone="text-amber-600" />
                <ChangeList title={tt("aa.imp.removed", "Removed", "下线")} entries={j.changes?.removed} tone="text-destructive" />
                <ChangeList title={tt("aa.imp.added", "Added", "新增")} entries={j.changes?.added} tone="text-emerald-600" />
                <ChangeList title={tt("aa.imp.restored", "Restored", "恢复")} entries={j.changes?.restored} tone="text-sky-600" />
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="secondary" onClick={() => analyse(j.id)}>
                    {tt("aa.chg.impact", "Analyse impact on cases", "分析对用例的影响")}
                  </Button>
                  {(s.added ?? 0) > 0 && (
                    <Link href={`/api-automation/generate?defs=${(j.changes?.added ?? []).map((a) => a.id).join(",")}`}>
                      <Button size="sm" variant="ghost">
                        <Sparkles className="mr-1.5 h-4 w-4" />
                        {tt("aa.chg.genAdded", "Generate cases for new interfaces", "为新增接口生成用例")}
                      </Button>
                    </Link>
                  )}
                </div>
                {impact[j.id] && (
                  <div className="grid gap-3 md:grid-cols-2">
                    <div>
                      <div className="text-xs font-medium text-destructive">
                        {tt("aa.chg.affected", "Likely broken ({{n}})", "可能失效（{{n}}）", { n: impact[j.id].affected.length })}
                      </div>
                      <AffectedList cases={impact[j.id].affected} />
                    </div>
                    <div>
                      <div className="text-xs font-medium text-muted-foreground">
                        {tt("aa.chg.touched", "Worth re-running ({{n}})", "建议回归（{{n}}）", { n: impact[j.id].touched.length })}
                      </div>
                      <AffectedList cases={impact[j.id].touched} />
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Dependency graph tab (edge list — readable for dozens of interfaces)
// ---------------------------------------------------------------------------

function GraphTab({ serviceId }: { serviceId: string }) {
  const { tt } = useWaT();
  const [g, setG] = useState<DepGraph | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getGraph({ service_id: serviceId ? Number(serviceId) : null })
      .then(setG)
      .catch((err) => setError(errMsg(err)));
  }, [serviceId]);
  if (error) return <InlineAlert tone="danger">{error}</InlineAlert>;
  if (!g) return <Skeleton className="h-48" />;
  const byId = new Map(g.nodes.map((n) => [n.id, n]));
  const byResource = new Map<string, number>();
  g.nodes.forEach((n) => byResource.set(n.resource, (byResource.get(n.resource) ?? 0) + 1));
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {tt(
          "aa.graph.desc",
          "Producer → consumer relations inferred from response fields and path / body parameters. Generation uses them to build CRUD chains and setup steps.",
          "根据响应字段与路径 / 请求参数推断的「生产者 → 消费者」关系，智能生成据此编排 CRUD 链路与前置步骤。",
        )}
      </p>
      <div className="flex flex-wrap gap-1.5">
        {Array.from(byResource.entries()).map(([r, n]) => (
          <span key={r} className="rounded-full bg-muted px-2 py-0.5 text-xs">
            {r || "—"} · {n}
          </span>
        ))}
      </div>
      {g.edges.length === 0 ? (
        <EmptyState compact title={tt("aa.graph.empty", "No dependencies detected", "未识别到依赖关系")} />
      ) : (
        <div className="overflow-hidden rounded-xl border border-border">
          <table className="w-full text-xs">
            <thead className="bg-muted/50 text-left text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-normal">{tt("aa.graph.producer", "Producer", "生产者")}</th>
                <th className="px-3 py-2 font-normal" />
                <th className="px-3 py-2 font-normal">{tt("aa.graph.consumer", "Consumer", "消费者")}</th>
                <th className="px-3 py-2 font-normal">{tt("aa.graph.via", "Field → param", "字段 → 参数")}</th>
              </tr>
            </thead>
            <tbody>
              {g.edges.map((e, i) => (
                <tr key={i} className="border-t border-border">
                  <td className="px-3 py-1.5 font-mono">{byId.get(e.from)?.key}</td>
                  <td>
                    <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" />
                  </td>
                  <td className="px-3 py-1.5 font-mono">{byId.get(e.to)?.key}</td>
                  <td className="px-3 py-1.5 font-mono text-muted-foreground">
                    {e.field} → {e.param}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function AssetsPage() {
  const { tt } = useWaT();
  const [tab, setTab] = useQueryParam("tab", "defs");
  const [serviceId, setServiceId] = useQueryParam("service", "");
  const [importFlag, setImportFlag] = useQueryParam("import", "");
  const [services, setServices] = useState<ApiService[] | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState("");

  const loadServices = useCallback(async () => {
    try {
      setServices(await listServices());
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    loadServices();
  }, [loadServices, reloadKey]);

  const changed = () => setReloadKey((k) => k + 1);

  return (
    <ApiShell
      title={tt("aa.assets.title", "Interface assets", "接口资产")}
      subtitle={tt(
        "aa.assets.subtitle",
        "One normalised catalogue for every imported document — versions, change detection and dependencies.",
        "所有导入文档统一归一化管理 —— 版本、变更识别与依赖关系。",
      )}
      actions={
        <Button size="sm" onClick={() => setImportFlag("1")}>
          <Upload className="mr-1.5 h-4 w-4" />
          {tt("aa.ov.import", "Import API doc", "导入接口文档")}
        </Button>
      }
    >
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {services && services.length === 0 ? (
        <EmptyState
          icon={<Upload className="h-8 w-8" />}
          title={tt("aa.ov.emptyTitle", "No interface assets yet", "还没有接口资产")}
          description={tt(
            "aa.ov.emptyDesc",
            "Start by importing an OpenAPI / Swagger, Postman, Apifox or YApi document, a HAR file or cURL commands.",
            "先导入 OpenAPI / Swagger、Postman、Apifox、YApi 文档，或 HAR 抓包、cURL 命令。",
          )}
          action={<Button onClick={() => setImportFlag("1")}>{tt("aa.ov.import", "Import API doc", "导入接口文档")}</Button>}
        />
      ) : (
        <div className="space-y-4">
          <Tabs
            value={(["defs", "changes", "graph"].includes(tab) ? tab : "defs") as TabKey}
            onChange={setTab}
            tabs={[
              { key: "defs", label: tt("aa.assets.tabDefs", "Interfaces", "接口列表") },
              { key: "changes", label: tt("aa.assets.tabChanges", "Change history", "变更记录") },
              { key: "graph", label: tt("aa.assets.tabGraph", "Dependencies", "依赖关系") },
            ]}
          />
          {tab === "changes" ? (
            <ChangesTab serviceId={serviceId} reloadKey={reloadKey} />
          ) : tab === "graph" ? (
            <GraphTab serviceId={serviceId} />
          ) : (
            <DefsTab services={services ?? []} serviceId={serviceId} setServiceId={setServiceId} reloadKey={reloadKey} onChanged={changed} />
          )}
        </div>
      )}
      <ImportDialog open={importFlag === "1"} onClose={() => setImportFlag("")} services={services ?? []} onImported={changed} />
    </ApiShell>
  );
}

