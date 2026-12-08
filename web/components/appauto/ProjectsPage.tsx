"use client";

/**
 * Mobile test projects (测试项目): Maestro flow projects with versions, environments &
 * secrets, plans (schedules) and on-demand runs on a chosen device.
 *
 *   /app-automation/projects             list (+ ``?upload=1`` opens the upload dialog)
 *   /app-automation/projects?id=<pid>    one project
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Archive, FileCode2, FolderUp, KeyRound, Loader2, Play, Plus, RotateCcw, Trash2, Upload } from "lucide-react";

import { Button, Dialog, InlineAlert, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AppShell, Card, Crumb, Empty, RunStatusChip, Totals, fmtAt, fmtSize, useLoad, useToast, useWaT, Pick } from "./shared";

type Json = api.Json;

export default function ProjectsPage() {
  const sp = useSearchParams();
  const id = sp.get("id");
  return id ? <ProjectDetail pid={id} /> : <ProjectList />;
}

// ---------------------------------------------------------------------------
// List
// ---------------------------------------------------------------------------

function ProjectList() {
  const { tt, lang } = useWaT();
  const sp = useSearchParams();
  const router = useRouter();
  const [status, setStatus] = useState("active");
  const [q, setQ] = useState("");
  const list = useLoad(() => api.listProjects({ status, bin: status === "bin" ? 1 : undefined, q }), [status, q]);
  const [upload, setUpload] = useState(false);
  const [toast, show] = useToast();
  const counts = list.data?.counts || {};
  const items: Json[] = list.data?.items || [];

  return (
    <AppShell
      title={tt("ap.projects.title", "Test projects", "测试项目")}
      subtitle={tt("ap.projects.subtitle", "Each project is a set of Maestro flows (YAML). Every upload is a new version; runs always record which version they used.", "每个项目是一组 Maestro 流程（YAML）。每次上传是一个新版本，执行时记下用的是哪一版。")}
      actions={
        <Button onClick={() => setUpload(true)} data-testid="mobile-upload">
          <Upload className="h-4 w-4" />
          {tt("ap.projects.upload", "Upload flows", "上传流程")}
        </Button>
      }
    >
      {toast}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {(["active", "archived", "bin"] as const).map((k) => (
            <button key={k} type="button" onClick={() => setStatus(k)} className={cn("rounded-full border px-3 py-1 text-xs", status === k ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground")}>
              {k === "active" ? tt("ap.projects.active", "Active", "进行中") : k === "archived" ? tt("ap.projects.archived", "Archived", "已归档") : tt("ap.projects.bin", "Recycle bin", "回收站")}
              {counts[k] != null ? ` ${counts[k]}` : ""}
            </button>
          ))}
          <input className={cn(FORM_INPUT_CLASS, "ml-auto max-w-xs")} placeholder={tt("ap.projects.search", "Search", "搜索")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {list.error && <InlineAlert tone="danger">{list.error}</InlineAlert>}
        {items.length === 0 && !list.loading ? (
          <Empty>
            {tt("ap.projects.empty", "No projects. Upload a folder of Maestro flows, run the sample from “Computers & devices”, or ask the chat expert to write flows.", "还没有项目。上传一个 Maestro 流程文件夹，或者在「电脑与设备」里跑一次示例，或者让对话里的专家帮你写。")}
          </Empty>
        ) : (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {items.map((p) => (
              <Card key={p.id} className="space-y-2">
                <div className="flex items-start gap-2">
                  <Link href={`/app-automation/projects?id=${p.id}`} className="min-w-0 flex-1 truncate font-medium hover:text-primary">
                    {p.name}
                  </Link>
                  {p.last_run && <RunStatusChip status={p.last_run.status} />}
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span>v{p.latest_seq}</span>
                  <span>{tt("ap.projects.cases", "{{n}} flows", "{{n}} 条流程", { n: p.case_count })}</span>
                  <span>{tt("ap.projects.runs", "{{n}} runs", "{{n}} 次执行", { n: p.run_count })}</span>
                  {p.pass_rate != null && <span>{tt("ap.projects.passRate", "pass {{n}}%", "通过率 {{n}}%", { n: p.pass_rate })}</span>}
                  {p.open_findings > 0 && <span className="text-red-600 dark:text-red-400">{tt("ap.projects.findings", "{{n}} open findings", "{{n}} 个未处理问题", { n: p.open_findings })}</span>}
                </div>
                <div className="flex items-end gap-0.5" title={tt("ap.projects.trend", "Recent pass rate", "最近的通过率")}>
                  {(p.trend || []).map((t: Json) => (
                    <span key={t.id} className={cn("w-2 rounded-sm", t.status === "passed" ? "bg-emerald-500" : "bg-red-500")} style={{ height: `${Math.max(4, (t.pass_rate || 0) / 5)}px` }} />
                  ))}
                </div>
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span>{fmtAt(p.activity?.at || p.updated_at, lang)}</span>
                  {status === "bin" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        try {
                          await api.restoreProject(p.id);
                          void list.reload();
                        } catch (e) {
                          show(api.errText(e), "danger");
                        }
                      }}
                    >
                      <RotateCcw className="h-3 w-3" />
                      {tt("ap.projects.restore", "Restore", "恢复")}
                    </Button>
                  )}
                </div>
              </Card>
            ))}
          </div>
        )}
      </div>
      <UploadDialog
        open={upload || sp.get("upload") === "1"}
        onClose={(pid) => {
          setUpload(false);
          if (sp.get("upload")) router.replace("/app-automation/projects");
          if (pid) router.push(`/app-automation/projects?id=${pid}`);
          else void list.reload();
        }}
      />
    </AppShell>
  );
}

// ---------------------------------------------------------------------------
// Upload (new project or new version)
// ---------------------------------------------------------------------------

const TEXT_EXT = /\.(ya?ml|json|js|md|txt|csv|properties)$/i;

export function UploadDialog({ open, onClose, project }: { open: boolean; onClose: (pid?: string) => void; project?: Json }) {
  const { tt } = useWaT();
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const [files, setFiles] = useState<{ path: string; content: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [drop, setDrop] = useState<Json>(null);
  const dirRef = useRef<HTMLInputElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (open) {
      setName(project?.name || "");
      setMessage("");
      setFiles([]);
      setError("");
      setDrop(null);
    }
  }, [open, project]);
  useEffect(() => {
    dirRef.current?.setAttribute("webkitdirectory", "");
  });

  async function pick(list: FileList | null) {
    if (!list) return;
    const out: { path: string; content: string }[] = [];
    for (const f of Array.from(list)) {
      const path = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name;
      if (!TEXT_EXT.test(path) || f.size > 1024 * 1024) continue;
      out.push({ path, content: await f.text() });
    }
    setFiles(out);
    if (!name && out[0]?.path.includes("/")) setName(out[0].path.split("/")[0]);
  }

  async function submit(replace = false) {
    setBusy(true);
    setError("");
    try {
      const r = await api.uploadMobileProject({ name: name.trim(), files, message, ...(project ? { base_version: project.latest_seq } : {}), ...(replace ? { replace: true } : {}) } as Json);
      onClose(r.project.id);
    } catch (e) {
      if (e instanceof api.AppAutoError && e.code === "would_drop") setDrop(e.body);
      else setError(api.errText(e));
    } finally {
      setBusy(false);
    }
  }

  const flows = files.filter((f) => /\.ya?ml$/i.test(f.path));
  return (
    <Dialog
      open={open}
      title={project ? tt("ap.upload.newVersion", "Upload a new version", "上传新版本") : tt("ap.projects.upload", "Upload flows", "上传流程")}
      onClose={() => onClose()}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={() => onClose()}>
            {tt("ap.common.cancel", "Cancel", "取消")}
          </Button>
          <Button disabled={busy || !name.trim() || !flows.length} onClick={() => void submit(false)} data-testid="mu-submit">
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {tt("ap.upload.save", "Save", "保存")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <p className="text-muted-foreground">{tt("ap.upload.hint", "Choose the folder holding your Maestro flows (.yaml). Only text files are uploaded — never the APK. Files under flows/ go into the project’s mobile/ folder.", "选择放 Maestro 流程（.yaml）的文件夹。只上传文本文件，安装包不要传。flows/ 下的文件会放到项目的 mobile/ 目录里。")}</p>
        <div className="space-y-1">
          <label className="text-xs font-medium" htmlFor="mu-name">
            {tt("ap.upload.name", "Project name", "项目名称")}
          </label>
          <input id="mu-name" className={FORM_INPUT_CLASS} maxLength={120} value={name} disabled={!!project} onChange={(e) => setName(e.target.value)} data-testid="mu-name" />
        </div>
        <div className="flex flex-wrap gap-2">
          <input ref={dirRef} type="file" multiple hidden onChange={(e) => void pick(e.target.files)} />
          <input ref={fileRef} type="file" multiple hidden accept=".yaml,.yml,.json,.js,.md" onChange={(e) => void pick(e.target.files)} data-testid="mu-files" />
          <Button variant="secondary" onClick={() => dirRef.current?.click()}>
            <FolderUp className="h-4 w-4" />
            {tt("ap.upload.pickDir", "Choose folder", "选择文件夹")}
          </Button>
          <Button variant="secondary" onClick={() => fileRef.current?.click()}>
            <FileCode2 className="h-4 w-4" />
            {tt("ap.upload.pickFiles", "Choose files", "选择文件")}
          </Button>
        </div>
        {files.length > 0 && (
          <div className="max-h-40 overflow-y-auto rounded-md border border-border p-2 font-mono text-xs">
            <div className="mb-1 font-sans text-muted-foreground">{tt("ap.upload.picked", "{{n}} files, {{f}} flows", "{{n}} 个文件，其中 {{f}} 个流程", { n: files.length, f: flows.length })}</div>
            {files.map((f) => (
              <div key={f.path}>{f.path}</div>
            ))}
          </div>
        )}
        <div className="space-y-1">
          <label className="text-xs font-medium" htmlFor="mu-msg">
            {tt("ap.upload.message", "Note for this version (optional)", "版本说明（可选）")}
          </label>
          <input id="mu-msg" className={FORM_INPUT_CLASS} maxLength={300} value={message} onChange={(e) => setMessage(e.target.value)} />
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {drop && (
          <InlineAlert
            tone="warning"
            action={
              <Button size="sm" variant="danger" onClick={() => void submit(true)}>
                {tt("ap.upload.replace", "Replace anyway", "确认整体替换")}
              </Button>
            }
          >
            {drop.message}
          </InlineAlert>
        )}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Detail
// ---------------------------------------------------------------------------

function ProjectDetail({ pid }: { pid: string }) {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const [toast, show] = useToast();
  const proj = useLoad(() => api.getProject(pid), [pid]);
  const runs = useLoad(() => api.listRuns({ project_id: pid, page_size: 10 }), [pid]);
  const [tab, setTab] = useState<"flows" | "versions" | "envs" | "plans">("flows");
  const [runOpen, setRunOpen] = useState(false);
  const [upload, setUpload] = useState(false);
  const p = proj.data;
  const fail = (e: unknown) => show(api.errText(e), "danger");

  if (!p)
    return (
      <AppShell title="…" breadcrumb={<Crumb href="/app-automation/projects">{tt("ap.nav.projects", "Test projects", "测试项目")}</Crumb>}>
        {proj.error ? <InlineAlert tone="danger">{proj.error}</InlineAlert> : <Loader2 className="h-5 w-5 animate-spin" />}
      </AppShell>
    );

  return (
    <AppShell
      title={p.name}
      subtitle={`v${p.latest_seq} · ${tt("ap.projects.cases", "{{n}} flows", "{{n}} 条流程", { n: p.case_count })} · ${tt("ap.projects.runs", "{{n}} runs", "{{n}} 次执行", { n: p.run_count })}`}
      breadcrumb={
        <>
          <Crumb href="/app-automation/projects">{tt("ap.nav.projects", "Test projects", "测试项目")}</Crumb>
          <Crumb>{p.name}</Crumb>
        </>
      }
      actions={
        <>
          <Button variant="secondary" onClick={() => setUpload(true)} disabled={p.status === "archived"}>
            <Upload className="h-4 w-4" />
            {tt("ap.upload.newVersion", "Upload a new version", "上传新版本")}
          </Button>
          <Button
            variant="ghost"
            onClick={async () => {
              try {
                await api.archiveProject(pid, p.status !== "archived");
                void proj.reload();
              } catch (e) {
                fail(e);
              }
            }}
          >
            <Archive className="h-4 w-4" />
            {p.status === "archived" ? tt("ap.projects.unarchive", "Unarchive", "取消归档") : tt("ap.projects.archive", "Archive", "归档")}
          </Button>
          <Button
            variant="ghost"
            onClick={async () => {
              if (!window.confirm(tt("ap.projects.delConfirm", "Move “{{name}}” to the recycle bin?", "把「{{name}}」移到回收站？", { name: p.name }))) return;
              try {
                await api.deleteProject(pid);
                router.push("/app-automation/projects");
              } catch (e) {
                fail(e);
              }
            }}
          >
            <Trash2 className="h-4 w-4" />
          </Button>
          <Button onClick={() => setRunOpen(true)} disabled={!p.latest_seq} data-testid="run-open">
            <Play className="h-4 w-4" />
            {tt("ap.run.start", "Run", "执行")}
          </Button>
        </>
      }
    >
      {toast}
      <div className="space-y-4">
        {(runs.data?.items || []).length > 0 && (
          <Card className="space-y-2">
            <div className="text-sm font-semibold">{tt("ap.projects.recentRuns", "Recent runs", "最近的执行")}</div>
            {(runs.data?.items || []).map((r: Json) => (
              <Link key={r.id} href={`/app-automation/runs/${r.id}`} className="flex flex-wrap items-center gap-3 rounded-md px-2 py-1 text-sm hover:bg-muted">
                <span className="font-mono text-xs">#{r.seq}</span>
                <RunStatusChip status={r.status} />
                <Totals totals={r.totals} />
                <span className="text-xs text-muted-foreground">{r.device?.label || r.node_name}</span>
                <span className="ml-auto text-xs text-muted-foreground">{fmtAt(r.created_at, lang)}</span>
              </Link>
            ))}
          </Card>
        )}
        <div className="flex gap-1 border-b border-border text-sm">
          {(["flows", "versions", "envs", "plans"] as const).map((k) => (
            <button key={k} type="button" onClick={() => setTab(k)} className={cn("-mb-px border-b-2 px-3 py-1.5", tab === k ? "border-primary font-medium" : "border-transparent text-muted-foreground")}>
              {k === "flows" ? tt("ap.projects.tabFlows", "Flows", "流程") : k === "versions" ? tt("ap.projects.tabVersions", "Versions", "版本") : k === "envs" ? tt("ap.projects.tabEnvs", "Environments & secrets", "环境与密钥") : tt("ap.projects.tabPlans", "Plans", "计划")}
            </button>
          ))}
        </div>
        {tab === "flows" && <FlowsTab pid={pid} seq={p.latest_seq} />}
        {tab === "versions" && <VersionsTab versions={p.versions || []} />}
        {tab === "envs" && <EnvsTab pid={pid} show={show} />}
        {tab === "plans" && <PlansTab pid={pid} show={show} />}
      </div>
      <RunDialog open={runOpen} project={p} onClose={(rid) => { setRunOpen(false); if (rid) router.push(`/app-automation/runs/${rid}`); }} />
      <UploadDialog open={upload} project={p} onClose={(id) => { setUpload(false); if (id) { void proj.reload(); show(tt("ap.common.saved", "Saved", "已保存"), "success"); } }} />
    </AppShell>
  );
}

function FlowsTab({ pid, seq }: { pid: string; seq: number }) {
  const { tt } = useWaT();
  const v = useLoad(() => (seq ? api.getVersion(pid, seq) : Promise.resolve(null)), [pid, seq]);
  const [open, setOpen] = useState("");
  const file = useLoad(() => (open ? api.versionFile(pid, seq, open) : Promise.resolve(null)), [open]);
  const files: Json[] = v.data?.files || [];
  if (!seq) return <Empty>{tt("ap.projects.noVersion", "No version yet", "还没有版本")}</Empty>;
  return (
    <div className="grid gap-3 lg:grid-cols-[320px_1fr]">
      <div className="max-h-[60vh] overflow-y-auto rounded-xl border border-border">
        {files.map((f) => (
          <button key={f.path} type="button" onClick={() => setOpen(f.path)} className={cn("flex w-full items-center justify-between gap-2 border-b border-border px-3 py-1.5 text-left font-mono text-xs last:border-b-0 hover:bg-muted", open === f.path && "bg-primary/10")}>
            <span className="truncate">{f.path}</span>
            <span className="shrink-0 text-muted-foreground">{fmtSize(f.size)}</span>
          </button>
        ))}
      </div>
      <div className="min-w-0">
        {open ? (
          file.data ? (
            <pre className="max-h-[60vh] overflow-auto rounded-xl bg-muted p-3 font-mono text-xs">{file.data.binary ? "(binary)" : file.data.content}</pre>
          ) : (
            <Loader2 className="h-4 w-4 animate-spin" />
          )
        ) : (
          <div className="text-sm text-muted-foreground">{tt("ap.projects.pickFile", "Choose a file to view it.", "选一个文件查看内容。")}</div>
        )}
      </div>
    </div>
  );
}

function VersionsTab({ versions }: { versions: Json[] }) {
  const { tt, lang } = useWaT();
  return (
    <div className="overflow-x-auto rounded-xl border border-border">
      <table className="w-full text-sm">
        <thead className="bg-muted/40 text-xs text-muted-foreground">
          <tr className="text-left">
            <th className="px-3 py-2">{tt("ap.projects.version", "Version", "版本")}</th>
            <th className="px-3 py-2">{tt("ap.projects.message", "Note", "说明")}</th>
            <th className="px-3 py-2">{tt("ap.projects.files", "Files", "文件")}</th>
            <th className="px-3 py-2">{tt("ap.projects.by", "By", "保存人")}</th>
            <th className="px-3 py-2">{tt("ap.projects.at", "When", "时间")}</th>
          </tr>
        </thead>
        <tbody>
          {versions.map((v) => (
            <tr key={v.id} className="border-t border-border">
              <td className="px-3 py-2 font-mono">v{v.seq}</td>
              <td className="px-3 py-2">{v.message}</td>
              <td className="px-3 py-2 text-xs">
                {v.file_count} · {fmtSize(v.size)}
              </td>
              <td className="px-3 py-2 text-xs">{v.agent_name ? `${v.created_by_name} · ${v.agent_name}` : v.created_by_name}</td>
              <td className="px-3 py-2 text-xs text-muted-foreground">{fmtAt(v.created_at, lang)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EnvsTab({ pid, show }: { pid: string; show: (m: string, t?: "info" | "danger" | "success") => void }) {
  const { tt } = useWaT();
  const envs = useLoad(() => api.listEnvironments(pid), [pid]);
  const secrets = useLoad(() => api.listSecrets(pid), [pid]);
  const [envName, setEnvName] = useState("");
  const [sec, setSec] = useState({ env_id: "", name: "", value: "" });
  const fail = (e: unknown) => show(api.errText(e), "danger");
  const envList: Json[] = envs.data || [];
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card className="space-y-3">
        <div className="text-sm font-semibold">{tt("ap.env.title", "Environments", "环境")}</div>
        <p className="text-xs text-muted-foreground">{tt("ap.env.hint", "Variables are passed to Maestro as ${NAME}. Use environments for test vs. staging accounts.", "变量会以 ${NAME} 的形式交给 Maestro。用环境区分测试、预发等不同账号。")}</p>
        {envList.map((e) => (
          <EnvRow key={e.id} env={e} onChanged={() => void envs.reload()} fail={fail} />
        ))}
        <div className="flex gap-2">
          <input className={FORM_INPUT_CLASS} placeholder={tt("ap.env.name", "New environment name", "新环境名称")} value={envName} onChange={(e) => setEnvName(e.target.value)} />
          <Button
            disabled={!envName.trim()}
            onClick={async () => {
              try {
                await api.createEnvironment(pid, { name: envName.trim(), variables: {}, is_default: envList.length === 0 });
                setEnvName("");
                void envs.reload();
              } catch (e) {
                fail(e);
              }
            }}
          >
            <Plus className="h-4 w-4" />
          </Button>
        </div>
      </Card>
      <Card className="space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <KeyRound className="h-4 w-4" />
          {tt("ap.secret.title", "Secrets", "密钥")}
        </div>
        <p className="text-xs text-muted-foreground">{tt("ap.secret.hint", "Encrypted on the server and sent only to the helper running the job. Pages and logs only ever show the name.", "在服务器上加密保存，只发给执行任务的助手。页面和日志里只出现名称。")}</p>
        {(secrets.data || []).map((s: Json) => (
          <div key={s.id} className="flex items-center gap-2 text-sm">
            <span className="font-mono">{s.name}</span>
            <span className="text-xs text-muted-foreground">{s.hint}</span>
            <span className="text-xs text-muted-foreground">{s.env_id ? envList.find((e) => e.id === s.env_id)?.name : tt("ap.secret.allEnvs", "all environments", "所有环境")}</span>
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              onClick={async () => {
                try {
                  await api.deleteSecret(s.id);
                  void secrets.reload();
                } catch (e) {
                  fail(e);
                }
              }}
            >
              <Trash2 className="h-3 w-3" />
            </Button>
          </div>
        ))}
        <div className="grid grid-cols-2 gap-2">
          <input className={FORM_INPUT_CLASS} placeholder="NAME" value={sec.name} onChange={(e) => setSec({ ...sec, name: e.target.value.toUpperCase() })} />
          <input className={FORM_INPUT_CLASS} type="password" placeholder={tt("ap.secret.value", "Value", "值")} value={sec.value} onChange={(e) => setSec({ ...sec, value: e.target.value })} />
          <Pick value={sec.env_id} onChange={(v) => setSec({ ...sec, env_id: v })} options={[{ value: "", label: tt("ap.secret.allEnvs", "all environments", "所有环境") }, ...envList.map((e) => ({ value: e.id, label: e.name }))]} />
          <Button
            disabled={!sec.name || !sec.value}
            onClick={async () => {
              try {
                await api.putSecret({ project_id: pid, ...sec });
                setSec({ env_id: "", name: "", value: "" });
                void secrets.reload();
              } catch (e) {
                fail(e);
              }
            }}
          >
            {tt("ap.common.save", "Save", "保存")}
          </Button>
        </div>
      </Card>
    </div>
  );
}

function EnvRow({ env, onChanged, fail }: { env: Json; onChanged: () => void; fail: (e: unknown) => void }) {
  const { tt } = useWaT();
  const [text, setText] = useState(() => Object.entries(env.variables || {}).map(([k, v]) => `${k}=${v}`).join("\n"));
  return (
    <div className="space-y-1 rounded-md border border-border p-2">
      <div className="flex items-center gap-2 text-sm">
        <b>{env.name}</b>
        {env.is_default ? <span className="rounded bg-muted px-1.5 text-[11px]">{tt("ap.env.default", "default", "默认")}</span> : null}
        <span className="flex-1" />
        <Button
          size="sm"
          variant="ghost"
          onClick={async () => {
            const vars: Record<string, string> = {};
            for (const line of text.split("\n")) {
              const i = line.indexOf("=");
              if (i > 0) vars[line.slice(0, i).trim()] = line.slice(i + 1).trim();
            }
            try {
              await api.updateEnvironment(env.id, { variables: vars });
              onChanged();
            } catch (e) {
              fail(e);
            }
          }}
        >
          {tt("ap.common.save", "Save", "保存")}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={async () => {
            try {
              await api.deleteEnvironment(env.id);
              onChanged();
            } catch (e) {
              fail(e);
            }
          }}
        >
          <Trash2 className="h-3 w-3" />
        </Button>
      </div>
      <textarea className={cn(FORM_INPUT_CLASS, "h-20 font-mono text-xs")} placeholder="USERNAME=demo" value={text} onChange={(e) => setText(e.target.value)} />
    </div>
  );
}

function PlansTab({ pid, show }: { pid: string; show: (m: string, t?: "info" | "danger" | "success") => void }) {
  const { tt, lang } = useWaT();
  const plans = useLoad(() => api.listPlans(pid), [pid]);
  const envs = useLoad(() => api.listEnvironments(pid), [pid]);
  const devices = useLoad(() => api.listDevices(), []);
  const [form, setForm] = useState({ name: "", schedule: "0 9 * * 1-5", env_id: "", device_id: "" });
  const fail = (e: unknown) => show(api.errText(e), "danger");
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs text-muted-foreground">
            <tr className="text-left">
              <th className="px-3 py-2">{tt("ap.plan.name", "Plan", "计划")}</th>
              <th className="px-3 py-2">{tt("ap.plan.schedule", "Schedule (cron)", "定时（cron）")}</th>
              <th className="px-3 py-2">{tt("ap.plan.next", "Next run", "下次执行")}</th>
              <th className="px-3 py-2">{tt("ap.plan.last", "Last run", "上次执行")}</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {(plans.data || []).map((p: Json) => (
              <tr key={p.id} className="border-t border-border">
                <td className="px-3 py-2">{p.name}</td>
                <td className="px-3 py-2 font-mono text-xs">{p.schedule || "—"}</td>
                <td className="px-3 py-2 text-xs">{p.enabled ? fmtAt(p.next_run_at, lang) : tt("ap.plan.paused", "paused", "已暂停")}</td>
                <td className="px-3 py-2">{p.last_run ? <RunStatusChip status={p.last_run.status} /> : "—"}</td>
                <td className="px-3 py-2">
                  <div className="flex justify-end gap-1">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        try {
                          const r = await api.runPlan(p.id);
                          show(tt("ap.plan.started", "Started run #{{n}}", "已开始第 {{n}} 次执行", { n: r.seq }), "success");
                          void plans.reload();
                        } catch (e) {
                          fail(e);
                        }
                      }}
                    >
                      <Play className="h-3 w-3" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        try {
                          await api.updatePlan(p.id, { enabled: !p.enabled });
                          void plans.reload();
                        } catch (e) {
                          fail(e);
                        }
                      }}
                    >
                      {p.enabled ? tt("ap.common.disable", "Disable", "停用") : tt("ap.common.enable", "Enable", "启用")}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        try {
                          await api.deletePlan(p.id);
                          void plans.reload();
                        } catch (e) {
                          fail(e);
                        }
                      }}
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
            {(plans.data || []).length === 0 && (
              <tr>
                <td colSpan={5} className="px-3 py-4 text-center text-xs text-muted-foreground">
                  {tt("ap.plan.empty", "No plans. A plan runs the project on a schedule and keeps a history you can compare.", "还没有计划。计划按定时执行项目，留下可对比的历史。")}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <Card className="grid gap-2 md:grid-cols-5">
        <input className={FORM_INPUT_CLASS} placeholder={tt("ap.plan.name", "Plan", "计划")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input className={cn(FORM_INPUT_CLASS, "font-mono")} placeholder="0 9 * * 1-5" value={form.schedule} onChange={(e) => setForm({ ...form, schedule: e.target.value })} />
        <Pick value={form.env_id} onChange={(v) => setForm({ ...form, env_id: v })} options={[{ value: "", label: tt("ap.run.defaultEnv", "Default environment", "默认环境") }, ...(envs.data || []).map((e: Json) => ({ value: e.id, label: e.name }))]} />
        <Pick value={form.device_id} onChange={(v) => setForm({ ...form, device_id: v })} options={[{ value: "", label: tt("ap.run.anyDevice", "Any idle device", "任意一台空闲设备") }, ...(devices.data || []).map((d: Json) => ({ value: d.id, label: d.label || d.serial }))]} />
        <Button
          disabled={!form.name.trim()}
          onClick={async () => {
            try {
              await api.createPlan(pid, form);
              setForm({ ...form, name: "" });
              void plans.reload();
            } catch (e) {
              fail(e);
            }
          }}
        >
          <Plus className="h-4 w-4" />
          {tt("ap.plan.add", "Add plan", "添加计划")}
        </Button>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Run dialog
// ---------------------------------------------------------------------------

export function RunDialog({ open, project, onClose }: { open: boolean; project: Json; onClose: (runId?: string) => void }) {
  const { tt } = useWaT();
  const [envs, setEnvs] = useState<Json[]>([]);
  const [devices, setDevices] = useState<Json[]>([]);
  const [form, setForm] = useState({ env_id: "", device_id: "", grep: "", version: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pre, setPre] = useState<Json>(null);
  useEffect(() => {
    if (!open || !project) return;
    setError("");
    setPre(null);
    setForm({ env_id: "", device_id: "", grep: "", version: "" });
    void api.listEnvironments(project.id).then(setEnvs).catch(() => setEnvs([]));
    void api.listDevices().then(setDevices).catch(() => setDevices([]));
  }, [open, project]);

  async function go(force = false) {
    setBusy(true);
    setError("");
    try {
      const r = await api.startRun(project.id, { env_id: form.env_id, device_id: form.device_id, grep: form.grep, version: form.version ? Number(form.version) : 0, ...(force ? { force: true } : {}) });
      onClose(r.id);
    } catch (e) {
      if (e instanceof api.AppAutoError && e.code === "missing_vars") setPre(e.body);
      else setError(api.errText(e));
    } finally {
      setBusy(false);
    }
  }
  const usable = devices.filter((d) => d.enabled && d.state !== "offline");
  return (
    <Dialog
      open={open}
      title={tt("ap.run.title", "Run “{{name}}”", "执行「{{name}}」", { name: project?.name || "" })}
      onClose={() => onClose()}
      size="md"
      footer={
        <>
          <Button variant="secondary" onClick={() => onClose()}>
            {tt("ap.common.cancel", "Cancel", "取消")}
          </Button>
          <Button disabled={busy} onClick={() => void go(false)} data-testid="run-submit">
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {tt("ap.run.start", "Run", "执行")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        {usable.length === 0 && (
          <InlineAlert tone="warning">
            {tt("ap.run.noDevice", "No device is online. The run will queue until a helper with a phone picks it up.", "现在没有在线的设备。执行会排队，等有手机的助手来领取。")}{" "}
            <Link href="/app-automation/devices?assist=1" className="underline">
              {tt("ap.assist.title", "Connect my computer", "接入我的电脑")}
            </Link>
          </InlineAlert>
        )}
        <Row label={tt("ap.run.device", "Device", "设备")}>
          <Pick value={form.device_id} onChange={(v) => setForm({ ...form, device_id: v })} options={[{ value: "", label: tt("ap.run.anyDevice", "Any idle device", "任意一台空闲设备") }, ...usable.map((d) => ({ value: d.id, label: `${d.label || d.serial} · ${d.node_name}` }))]} />
        </Row>
        <Row label={tt("ap.run.env", "Environment", "环境")}>
          <Pick value={form.env_id} onChange={(v) => setForm({ ...form, env_id: v })} options={[{ value: "", label: tt("ap.run.defaultEnv", "Default environment", "默认环境") }, ...envs.map((e) => ({ value: e.id, label: e.name }))]} />
        </Row>
        <Row label={tt("ap.run.version", "Version", "版本")}>
          <Pick value={form.version} onChange={(v) => setForm({ ...form, version: v })} options={[{ value: "", label: tt("ap.run.latest", "Latest (v{{n}})", "最新（v{{n}}）", { n: project?.latest_seq }) }, ...((project?.versions || []) as Json[]).map((v) => ({ value: String(v.seq), label: `v${v.seq} ${v.message || ""}` }))]} />
        </Row>
        <Row label={tt("ap.run.grep", "Only flows matching (optional)", "只跑名称包含（可选）")}>
          <input className={FORM_INPUT_CLASS} value={form.grep} onChange={(e) => setForm({ ...form, grep: e.target.value })} placeholder="TC-001" />
        </Row>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {pre && (
          <InlineAlert
            tone="warning"
            action={
              <Button size="sm" variant="secondary" onClick={() => void go(true)}>
                {tt("ap.run.force", "Run anyway", "仍然执行")}
              </Button>
            }
          >
            {pre.message}
          </InlineAlert>
        )}
      </div>
    </Dialog>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <div className="text-xs font-medium">{label}</div>
      {children}
    </div>
  );
}

