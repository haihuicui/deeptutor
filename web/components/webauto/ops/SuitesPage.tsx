"use client";

/**
 * `/automation/suites` — test suites (S1–S5).
 *
 * A suite = a script selection (explicit scripts and/or a tag filter, resolved
 * at run time so new #smoke scripts join automatically) + environment/account
 * + retries + schedule (cron) + notification rule. It can be run now, on its
 * schedule, or from CI with a token (`POST /api/webauto-ci/suites/{id}/run`).
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BellRing, CalendarClock, Copy, Layers, Pencil, Play, Plus, Search, Terminal, Trash2 } from "lucide-react";

import { Button, ConfirmDialog, Dialog, EmptyState, IconButton, InlineAlert, Select, Skeleton, StatusChip, cn, FORM_INPUT_CLASS } from "@/shared/ui";
import {
  createSuite,
  deleteSuite,
  getWaSettings,
  listSuites,
  listTags,
  queryScripts,
  runSuite,
  updateSuite,
  type NotifyChannel,
  type SuiteInput,
  type WaSuite,
} from "@/lib/webauto-ops-api";
import type { WebScript } from "@/lib/webauto-types";
import { useWaT, type WaT } from "./i18n";
import { AutomationShell, Card, ExecStatusChip, credentialOptions, envOptions, fmtTime, useApps } from "./shared";

const CRON_PRESETS = [
  { cron: "0 2 * * *", en: "Every day 02:00", zh: "每天 02:00" },
  { cron: "0 9 * * 1-5", en: "Weekdays 09:00", zh: "工作日 09:00" },
  { cron: "0 * * * *", en: "Every hour", zh: "每小时" },
  { cron: "*/30 * * * *", en: "Every 30 min", zh: "每 30 分钟" },
];

function notifyWhenLabel(tt: WaT, when: string) {
  switch (when) {
    case "always":
      return tt("wa.notify.always", "Always", "每次都通知");
    case "change":
      return tt("wa.notify.change", "When the result changes", "结果变化时");
    default:
      return tt("wa.notify.failure", "On failure", "失败时");
  }
}

function SuiteEditor({
  suite,
  open,
  onClose,
  onSaved,
  channels,
}: {
  suite: WaSuite | null;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
  channels: NotifyChannel[];
}) {
  const { tt, lang } = useWaT();
  const { apps, envs } = useApps();
  const [form, setForm] = useState<SuiteInput>({ name: "" });
  const [scripts, setScripts] = useState<WebScript[]>([]);
  const [allTags, setAllTags] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setForm(
      suite
        ? {
            name: suite.name,
            description: suite.description,
            app_id: suite.app_id,
            env_id: suite.env_id,
            credential_id: suite.credential_id,
            script_ids: suite.script_ids,
            tag_filter: suite.tag_filter,
            retries: suite.retries,
            schedule_cron: suite.schedule_cron,
            schedule_enabled: suite.schedule_enabled,
            notify: { when: suite.notify.when ?? "failure", channel_ids: suite.notify.channel_ids ?? [] },
          }
        : { name: "", description: "", script_ids: [], tag_filter: [], retries: 1, schedule_cron: "", schedule_enabled: false, notify: { when: "failure", channel_ids: [] } },
    );
    setError("");
    setFilter("");
    listTags().then(setAllTags).catch(() => undefined);
  }, [open, suite]);

  useEffect(() => {
    if (!open) return;
    queryScripts({ app_id: form.app_id ?? undefined, include_archived: false, limit: 500 })
      .then((d) => setScripts(d.scripts))
      .catch(() => undefined);
  }, [open, form.app_id]);

  const patch = (p: Partial<SuiteInput>) => setForm((prev) => ({ ...prev, ...p }));
  const selectedIds = new Set(form.script_ids ?? []);
  const tagSet = new Set(form.tag_filter ?? []);
  const tagMatches = scripts.filter((s) => s.tags.some((t) => tagSet.has(t)));
  const resolved = new Set([...selectedIds, ...tagMatches.map((s) => s.id)]);
  const env = envs.find((e) => e.id === form.env_id);
  const visible = scripts.filter((s) => !filter || s.title.toLowerCase().includes(filter.toLowerCase()) || s.module.toLowerCase().includes(filter.toLowerCase()));

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      if (suite) await updateSuite(suite.id, form);
      else await createSuite(form);
      onSaved();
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
      title={suite ? tt("wa.suite.edit", "Edit suite", "编辑套件") : tt("wa.suite.new", "New suite", "新建套件")}
      footer={
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-muted-foreground">{tt("wa.suite.resolved", "{{n}} scripts will run", "将执行 {{n}} 个脚本", { n: resolved.size })}</span>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
            <Button onClick={save} loading={busy} disabled={!form.name.trim() || resolved.size === 0}>{tt("wa.common.save", "Save", "保存")}</Button>
          </div>
        </div>
      }
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          <label className="block text-sm font-medium">
            {tt("wa.suite.name", "Name", "名称")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={form.name} onChange={(e) => patch({ name: e.target.value })} placeholder={tt("wa.suite.namePh", "e.g. Nightly smoke", "例如：每日冒烟")} />
          </label>
          <label className="block text-sm font-medium">
            {tt("wa.app.desc", "Description", "描述")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={form.description ?? ""} onChange={(e) => patch({ description: e.target.value })} />
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="text-sm font-medium">
              {tt("wa.run.env", "Environment", "执行环境")}
              <Select
                aria-label={tt("wa.run.env", "Environment", "执行环境")}
                className="mt-1 w-full"
                value={form.env_id ? String(form.env_id) : ""}
                onChange={(v) => {
                  const e = envs.find((x) => String(x.id) === v);
                  patch({ env_id: e?.id ?? null, app_id: e?.app_id ?? form.app_id ?? null, credential_id: null });
                }}
                options={envOptions(tt, envs)}
              />
            </div>
            {env && env.login.mode !== "none" ? (
              <div className="text-sm font-medium">
                {tt("wa.run.account", "Test account", "测试账号")}
                <Select aria-label={tt("wa.run.account", "Test account", "测试账号")} className="mt-1 w-full" value={form.credential_id ? String(form.credential_id) : ""} onChange={(v) => patch({ credential_id: v ? Number(v) : null })} options={credentialOptions(tt, env)} />
              </div>
            ) : (
              <div className="text-sm font-medium">
                {tt("wa.run.retries", "Retries on failure", "失败重试次数")}
                <Select aria-label={tt("wa.run.retries", "Retries on failure", "失败重试次数")} className="mt-1 w-full" value={String(form.retries ?? 0)} onChange={(v) => patch({ retries: Number(v) })} options={["0", "1", "2", "3"].map((n) => ({ value: n, label: n }))} />
              </div>
            )}
          </div>
          {env && env.login.mode !== "none" && (
            <div className="text-sm font-medium">
              {tt("wa.run.retries", "Retries on failure", "失败重试次数")}
              <Select aria-label={tt("wa.run.retries", "Retries on failure", "失败重试次数")} className="mt-1 w-full" value={String(form.retries ?? 0)} onChange={(v) => patch({ retries: Number(v) })} options={["0", "1", "2", "3"].map((n) => ({ value: n, label: n }))} />
            </div>
          )}

          <section className="space-y-2 rounded-lg border border-border p-3">
            <label className="flex items-center justify-between text-sm font-medium">
              <span className="flex items-center gap-1.5"><CalendarClock className="h-4 w-4" />{tt("wa.suite.schedule", "Schedule", "定时执行")}</span>
              <input type="checkbox" checked={Boolean(form.schedule_enabled)} onChange={(e) => patch({ schedule_enabled: e.target.checked, schedule_cron: form.schedule_cron || (e.target.checked ? "0 2 * * *" : "") })} />
            </label>
            {form.schedule_enabled && (
              <>
                <input className={cn(FORM_INPUT_CLASS, "font-mono text-xs")} value={form.schedule_cron ?? ""} onChange={(e) => patch({ schedule_cron: e.target.value })} placeholder="0 2 * * *" />
                <div className="flex flex-wrap gap-1">
                  {CRON_PRESETS.map((p) => (
                    <button key={p.cron} type="button" onClick={() => patch({ schedule_cron: p.cron })} className={cn("rounded-md border px-2 py-0.5 text-xs", form.schedule_cron === p.cron ? "border-primary bg-primary/5" : "border-border text-muted-foreground hover:text-foreground")}>
                      {lang.startsWith("zh") ? p.zh : p.en}
                    </button>
                  ))}
                </div>
                <p className="text-xs text-muted-foreground">{tt("wa.suite.cronHint", "Standard 5-field cron (minute hour day month weekday), server time.", "标准 5 段 cron（分 时 日 月 周），按服务器时间。")}</p>
              </>
            )}
          </section>

          <section className="space-y-2 rounded-lg border border-border p-3">
            <p className="flex items-center gap-1.5 text-sm font-medium"><BellRing className="h-4 w-4" />{tt("wa.suite.notify", "Notifications", "结果通知")}</p>
            {channels.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {tt("wa.suite.noChannels", "No channels configured yet.", "尚未配置通知通道。")}{" "}
                <Link href="/settings/automation" className="text-primary hover:underline">{tt("wa.suite.addChannel", "Add WeCom / DingTalk / Feishu webhook", "添加企业微信 / 钉钉 / 飞书机器人")}</Link>
              </p>
            ) : (
              <>
                <Select
                  aria-label={tt("wa.suite.notify", "Notifications", "结果通知")}
                  className="w-full"
                  value={form.notify?.when ?? "failure"}
                  onChange={(v) => patch({ notify: { ...form.notify, when: v as "always" | "failure" | "change" } })}
                  options={["failure", "change", "always"].map((w) => ({ value: w, label: notifyWhenLabel(tt, w) }))}
                />
                <div className="flex flex-wrap gap-3">
                  {channels.map((ch) => (
                    <label key={ch.id} className="flex items-center gap-1.5 text-sm">
                      <input
                        type="checkbox"
                        checked={(form.notify?.channel_ids ?? []).includes(ch.id)}
                        onChange={(e) => {
                          const ids = new Set(form.notify?.channel_ids ?? []);
                          if (e.target.checked) ids.add(ch.id);
                          else ids.delete(ch.id);
                          patch({ notify: { ...form.notify, channel_ids: [...ids] } });
                        }}
                      />
                      {ch.name}
                    </label>
                  ))}
                </div>
              </>
            )}
          </section>
        </div>

        <div className="space-y-3">
          <div>
            <p className="mb-1 text-sm font-medium">{tt("wa.suite.byTag", "Include by tag", "按标签纳入")}</p>
            <p className="mb-1.5 text-xs text-muted-foreground">{tt("wa.suite.byTagHint", "Resolved at run time — new scripts with these tags join automatically.", "执行时动态解析——之后新增的同标签脚本会自动纳入。")}</p>
            <div className="flex flex-wrap gap-1">
              {allTags.length === 0 && <span className="text-xs text-muted-foreground">{tt("wa.suite.noTags", "No tags yet", "暂无标签")}</span>}
              {allTags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  onClick={() => {
                    const next = new Set(tagSet);
                    if (next.has(tag)) next.delete(tag);
                    else next.add(tag);
                    patch({ tag_filter: [...next] });
                  }}
                  className={cn("rounded-md border px-2 py-0.5 text-xs", tagSet.has(tag) ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:text-foreground")}
                >
                  #{tag}
                </button>
              ))}
            </div>
          </div>
          <div>
            <div className="mb-1 flex items-center justify-between">
              <p className="text-sm font-medium">{tt("wa.suite.pick", "Pick scripts", "选择脚本")}</p>
              <Select
                aria-label={tt("wa.scripts.app", "App", "应用")}
                className="w-40"
                value={form.app_id ? String(form.app_id) : ""}
                onChange={(v) => patch({ app_id: v ? Number(v) : null })}
                options={[{ value: "", label: tt("wa.scripts.allApps", "All apps", "全部应用") }, ...apps.map((a) => ({ value: String(a.id), label: a.name }))]}
              />
            </div>
            <div className="relative mb-1.5">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input className={cn(FORM_INPUT_CLASS, "py-1.5 pl-8 text-xs")} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={tt("wa.scripts.search", "Search title, module, notes…", "搜索标题、模块、备注…")} />
            </div>
            <ul className="max-h-80 divide-y divide-border overflow-y-auto rounded-lg border border-border">
              {visible.length === 0 && <li className="p-3 text-xs text-muted-foreground">{tt("wa.scripts.empty", "No scripts yet", "还没有脚本")}</li>}
              {visible.map((s) => {
                const viaTag = !selectedIds.has(s.id) && s.tags.some((t) => tagSet.has(t));
                return (
                  <li key={s.id}>
                    <label className="flex cursor-pointer items-center gap-2 px-2.5 py-1.5 text-sm hover:bg-muted/40">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(s.id) || viaTag}
                        disabled={viaTag}
                        onChange={(e) => {
                          const next = new Set(selectedIds);
                          if (e.target.checked) next.add(s.id);
                          else next.delete(s.id);
                          patch({ script_ids: [...next] });
                        }}
                      />
                      <span className="min-w-0 flex-1 truncate">{s.title}</span>
                      {viaTag && <span className="text-[11px] text-primary">{tt("wa.suite.viaTag", "via tag", "标签纳入")}</span>}
                      <span className="text-[11px] text-muted-foreground">{s.status === "validated" ? "✓" : s.status === "failed" ? "✗" : ""}</span>
                    </label>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
      </div>
      {error && <InlineAlert tone="danger" className="mt-3">{error}</InlineAlert>}
    </Dialog>
  );
}

function CiDialog({ suite, open, onClose }: { suite: WaSuite | null; open: boolean; onClose: () => void }) {
  const { tt } = useWaT();
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const snippet = suite
    ? `# 1) trigger\nRUN=$(curl -s -X POST "${origin}/api/webauto-ci/suites/${suite.id}/run" \\\n  -H "Authorization: Bearer $DT_WEBAUTO_TOKEN" | jq -r .run_id)\n\n# 2) wait for the verdict (exit 1 on failure)\nwhile :; do\n  S=$(curl -s "${origin}/api/webauto-ci/runs/$RUN" -H "Authorization: Bearer $DT_WEBAUTO_TOKEN" | jq -r .status)\n  case $S in queued|running) sleep 10;; passed) exit 0;; *) echo "suite $S"; exit 1;; esac\ndone`
    : "";
  return (
    <Dialog open={open} onClose={onClose} size="lg" title={tt("wa.ci.title", "Trigger from CI", "从 CI 触发")} description={tt("wa.ci.desc", "Create a token in Settings → Web automation, store it as the DT_WEBAUTO_TOKEN secret in your pipeline, then:", "在“设置 → Web 自动化”中创建令牌，存为流水线密钥 DT_WEBAUTO_TOKEN，然后：")}>
      <div className="space-y-2">
        <pre className="overflow-x-auto rounded-lg bg-muted/50 p-3 font-mono text-[11px]">{snippet}</pre>
        <div className="flex justify-between">
          <Link href="/settings/automation" className="text-xs text-primary hover:underline">{tt("wa.ci.manageTokens", "Manage tokens →", "管理令牌 →")}</Link>
          <Button size="sm" variant="secondary" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => navigator.clipboard?.writeText(snippet)}>{tt("wa.common.copy", "Copy", "复制")}</Button>
        </div>
      </div>
    </Dialog>
  );
}

export default function SuitesPage() {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const params = useSearchParams();
  const { envs } = useApps();
  const [suites, setSuites] = useState<WaSuite[]>([]);
  const [channels, setChannels] = useState<NotifyChannel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<{ open: boolean; suite: WaSuite | null }>({ open: false, suite: null });
  const [ci, setCi] = useState<WaSuite | null>(null);
  const [confirm, setConfirm] = useState<WaSuite | null>(null);
  const [running, setRunning] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      setSuites(await listSuites());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
    getWaSettings().then((d) => setChannels(d.settings.notify_channels)).catch(() => undefined);
  }, [load]);

  const openId = Number(params.get("open") || 0);
  useEffect(() => {
    if (!openId || !suites.length) return;
    const target = suites.find((s) => s.id === openId);
    if (target) setEditor({ open: true, suite: target });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openId, suites.length]);

  const envName = useMemo(() => new Map(envs.map((e) => [e.id, `${e.appName} · ${e.name}`])), [envs]);

  const run = async (suite: WaSuite) => {
    setRunning(suite.id);
    try {
      const { run_id } = await runSuite(suite.id);
      router.push(`/automation/runs/${run_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setRunning(null);
    }
  };

  return (
    <AutomationShell
      title={tt("wa.suites.title", "Test suites", "测试套件")}
      subtitle={tt("wa.suites.subtitle", "Group scripts, run them on a schedule or from CI, and get notified.", "组合脚本，定时或由 CI 触发执行，并推送结果通知。")}
      actions={<Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setEditor({ open: true, suite: null })}>{tt("wa.suite.new", "New suite", "新建套件")}</Button>}
    >
      {error && <InlineAlert tone="danger" className="mb-3">{error}</InlineAlert>}
      {loading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : suites.length === 0 ? (
        <EmptyState
          icon={<Layers className="h-8 w-8" />}
          title={tt("wa.suites.empty", "No suites yet", "还没有测试套件")}
          description={tt("wa.suites.emptyDesc", "A suite bundles scripts (or a tag like #smoke) with an environment, a schedule and notifications.", "套件把脚本（或 #smoke 这样的标签）与环境、定时计划和通知组合在一起。")}
          action={<Button icon={<Plus className="h-4 w-4" />} onClick={() => setEditor({ open: true, suite: null })}>{tt("wa.suite.new", "New suite", "新建套件")}</Button>}
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {suites.map((suite) => (
            <Card key={suite.id} className="flex flex-col gap-3">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate font-semibold">{suite.name}</p>
                  {suite.description && <p className="line-clamp-2 text-xs text-muted-foreground">{suite.description}</p>}
                </div>
                <div className="flex shrink-0">
                  <IconButton size="sm" label={tt("wa.ci.title", "Trigger from CI", "从 CI 触发")} icon={<Terminal className="h-3.5 w-3.5" />} onClick={() => setCi(suite)} />
                  <IconButton size="sm" label={tt("wa.common.edit", "Edit", "编辑")} icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setEditor({ open: true, suite })} />
                  <IconButton size="sm" label={tt("wa.common.delete", "Delete", "删除")} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm(suite)} />
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5 text-xs">
                <StatusChip tone="neutral">{tt("wa.suite.count", "{{n}} scripts", "{{n}} 个脚本", { n: suite.resolved_count })}</StatusChip>
                {suite.tag_filter.map((t) => <StatusChip key={t} tone="info">#{t}</StatusChip>)}
                {suite.schedule_enabled && (
                  <StatusChip tone="info" icon={<CalendarClock className="h-3 w-3" />}>
                    <span className="font-mono">{suite.schedule_cron}</span>
                  </StatusChip>
                )}
                {(suite.notify.channel_ids ?? []).length > 0 && <StatusChip tone="neutral" icon={<BellRing className="h-3 w-3" />}>{notifyWhenLabel(tt, suite.notify.when ?? "failure")}</StatusChip>}
              </div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                <dt className="text-muted-foreground">{tt("wa.run.env", "Environment", "执行环境")}</dt>
                <dd className="truncate">{suite.env_id ? envName.get(suite.env_id) ?? `#${suite.env_id}` : tt("wa.env.scriptDefault", "Script default / none", "脚本默认 / 不指定")}</dd>
                <dt className="text-muted-foreground">{tt("wa.suite.lastRun", "Last run", "最近执行")}</dt>
                <dd>
                  {suite.last_run ? (
                    <Link href={`/automation/runs/${suite.last_run.id}`} className="inline-flex items-center gap-1.5 hover:text-primary">
                      <ExecStatusChip status={suite.last_run.status} />
                      <span className="text-muted-foreground">{fmtTime(suite.last_run.created_at, lang)}</span>
                    </Link>
                  ) : (
                    "—"
                  )}
                </dd>
                {suite.schedule_enabled && (
                  <>
                    <dt className="text-muted-foreground">{tt("wa.suite.nextRun", "Next run", "下次执行")}</dt>
                    <dd>{suite.next_run_at ? new Date(suite.next_run_at * 1000).toLocaleString(lang.startsWith("zh") ? "zh-CN" : "en-US") : "—"}</dd>
                  </>
                )}
              </dl>
              <div className="mt-auto flex items-center justify-between border-t border-border pt-2">
                <Link href={`/automation/runs?suite=${suite.id}`} className="text-xs text-primary hover:underline">{tt("wa.suite.history", "History", "执行历史")}</Link>
                <Button size="sm" icon={<Play className="h-3.5 w-3.5" />} loading={running === suite.id} disabled={suite.resolved_count === 0} onClick={() => run(suite)}>
                  {tt("wa.suite.runNow", "Run now", "立即执行")}
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
      <SuiteEditor
        suite={editor.suite}
        open={editor.open}
        channels={channels}
        onClose={() => {
          setEditor({ open: false, suite: null });
          if (openId) router.replace("/automation/suites");
        }}
        onSaved={load}
      />
      <CiDialog suite={ci} open={ci !== null} onClose={() => setCi(null)} />
      <ConfirmDialog
        open={confirm !== null}
        tone="danger"
        title={tt("wa.suite.deleteQ", "Delete suite \"{{name}}\"?", "删除套件“{{name}}”？", { name: confirm?.name ?? "" })}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          if (confirm) await deleteSuite(confirm.id).catch(() => undefined);
          setConfirm(null);
          load();
        }}
        onCancel={() => setConfirm(null)}
      >
        {tt("wa.suite.deleteNote", "Scripts and past execution reports are kept.", "脚本与历史执行报告会保留。")}
      </ConfirmDialog>
    </AutomationShell>
  );
}
