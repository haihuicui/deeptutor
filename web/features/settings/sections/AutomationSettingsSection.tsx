"use client";

/**
 * Settings → Web automation (`/settings/automation`).
 *
 * Everything an operator configures once: the isolated execution sandbox
 * (status, one-click toolchain install, resource limits), concurrency and
 * retention, notification webhooks (WeCom / DingTalk / Feishu / generic), CI
 * tokens, and the local-browser (BrowserSkill) connection used for exploring
 * with a real logged-in browser. Writes are admin-only on the server; members
 * see the values read-only.
 */
import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Copy, KeyRound, Loader2, Plus, RefreshCw, Send, ShieldCheck, Trash2, Wrench, XCircle } from "lucide-react";

import { Button, ConfirmDialog, InlineAlert, Select, cn, FORM_INPUT_CLASS } from "@/shared/ui";
import { listWebautoTasks, setupWebautoEnvironment } from "@/lib/webauto-api";
import {
  createCiToken,
  deleteCiToken,
  getWaSettings,
  listCiTokens,
  putWaSettings,
  testNotify,
  type CiToken,
  type NotifyChannel,
  type WaSettings,
  type WaSettingsResponse,
} from "@/lib/webauto-ops-api";
import { useWaT } from "@/components/webauto/ops/i18n";
import { BrowserConnectionPanel } from "@/components/webauto/BrowserConnectionPanel";

function Section({ title, description, children, action }: { title: string; description?: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="space-y-3 border-b border-[var(--border)]/60 pb-8 last:border-b-0">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">{title}</h2>
          {description && <p className="mt-0.5 text-sm text-[var(--muted-foreground)]">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function Flag({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1 text-sm", ok ? "text-emerald-600 dark:text-emerald-400" : "text-[var(--muted-foreground)]")}>
      {ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
      {label}
    </span>
  );
}

function NumberField({ label, value, onChange, min, max, suffix, disabled }: { label: string; value: number; onChange: (v: number) => void; min: number; max: number; suffix?: string; disabled?: boolean }) {
  return (
    <label className="block text-sm">
      <span className="font-medium">{label}</span>
      <span className="mt-1 flex items-center gap-2">
        <input type="number" className={cn(FORM_INPUT_CLASS, "w-28")} value={value} min={min} max={max} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))} />
        {suffix && <span className="text-xs text-[var(--muted-foreground)]">{suffix}</span>}
      </span>
    </label>
  );
}

const CHANNEL_TYPES: Array<{ value: NotifyChannel["type"]; en: string; zh: string }> = [
  { value: "wecom", en: "WeCom bot", zh: "企业微信机器人" },
  { value: "dingtalk", en: "DingTalk bot", zh: "钉钉机器人" },
  { value: "feishu", en: "Feishu bot", zh: "飞书机器人" },
  { value: "generic", en: "Generic webhook (JSON)", zh: "通用 Webhook（JSON）" },
];

export default function AutomationSettingsSection() {
  const { tt, lang } = useWaT();
  const zh = lang.startsWith("zh");
  const [data, setData] = useState<WaSettingsResponse | null>(null);
  const [draft, setDraft] = useState<WaSettings | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [setupTask, setSetupTask] = useState<{ id: string; status: string; error?: string } | null>(null);
  const [tokens, setTokens] = useState<CiToken[]>([]);
  const [tokenName, setTokenName] = useState("");
  const [newToken, setNewToken] = useState("");
  const [revoke, setRevoke] = useState<CiToken | null>(null);
  const [testing, setTesting] = useState<string>("");
  const [testResult, setTestResult] = useState<{ id: string; ok: boolean; detail: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await getWaSettings();
      setData(res);
      setDraft(res.settings);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
    listCiTokens().then(setTokens).catch(() => undefined);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  // Poll the toolchain install task until it finishes.
  useEffect(() => {
    if (!setupTask || (setupTask.status !== "running" && setupTask.status !== "queued")) return;
    const timer = setInterval(async () => {
      try {
        const { tasks } = await listWebautoTasks(10);
        const task = tasks.find((t) => t.id === setupTask.id);
        if (task && task.status !== setupTask.status) {
          setSetupTask({ id: task.id, status: task.status, error: task.error });
          if (task.status !== "running" && task.status !== "queued") load();
        }
      } catch {
        /* keep polling */
      }
    }, 4000);
    return () => clearInterval(timer);
  }, [setupTask, load]);

  if (!data || !draft) {
    return error ? <InlineAlert tone="danger">{error}</InlineAlert> : <div className="min-h-48 animate-pulse rounded-xl bg-[var(--muted)]/30" />;
  }

  const admin = data.is_admin;
  const sb = data.sandbox;
  const ready = sb.typescript_ready || sb.python_ready;
  const patch = (p: Partial<WaSettings>) => {
    setDraft({ ...draft, ...p });
    setSaved(false);
  };
  const patchSandbox = (p: Partial<WaSettings["sandbox"]>) => patch({ sandbox: { ...draft.sandbox, ...p } });
  const dirty = JSON.stringify(draft) !== JSON.stringify(data.settings);

  const save = async () => {
    setSaving(true);
    try {
      const next = await putWaSettings(draft);
      setData({ ...data, settings: next });
      setDraft(next);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const startSetup = async () => {
    try {
      const res = await setupWebautoEnvironment();
      setSetupTask({ id: res.task_id, status: res.status || "running" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const setupRunning = setupTask?.status === "running" || setupTask?.status === "queued";

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-xl font-semibold">{tt("wa.settings.title", "Web automation", "Web 自动化")}</h1>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          {tt("wa.settings.subtitle", "Execution sandbox, concurrency, notifications and CI access for automated web tests.", "Web 自动化测试的执行沙箱、并发、通知与 CI 接入。")}
        </p>
      </header>
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!admin && <InlineAlert tone="info">{tt("wa.settings.readOnly", "Only administrators can change these settings.", "仅管理员可以修改这些设置。")}</InlineAlert>}

      <Section
        title={tt("wa.settings.sandbox", "Execution sandbox", "执行沙箱")}
        description={tt("wa.settings.sandboxDesc", "Scripts run as a dedicated low-privilege system user with memory / CPU / process limits, never as the server account.", "脚本以专用的低权限系统用户运行，并受内存 / CPU / 进程数限制，绝不使用服务进程账号。")}
        action={
          admin && (
            <Button size="sm" variant={ready ? "secondary" : "primary"} icon={setupRunning ? <Loader2 className="h-4 w-4 animate-spin" /> : <Wrench className="h-4 w-4" />} disabled={setupRunning} onClick={startSetup}>
              {ready ? tt("wa.settings.reinstall", "Reinstall toolchain", "重新安装工具链") : tt("wa.settings.install", "Initialise", "初始化执行环境")}
            </Button>
          )
        }
      >
        <div className="rounded-xl border border-[var(--border)] p-4">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <span className={cn("inline-flex items-center gap-1.5 text-sm font-medium", sb.isolated ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600")}>
              <ShieldCheck className="h-4 w-4" />
              {sb.isolated
                ? tt("wa.settings.isolated", "Isolated as user {{u}}", "已隔离：以用户 {{u}} 运行", { u: sb.user })
                : tt("wa.settings.notIsolated", "Not isolated (runs in-process)", "未隔离（在服务进程内运行）")}
            </span>
            <Flag ok={sb.node} label="Node.js" />
            <Flag ok={sb.chromium_installed} label="Chromium" />
            <Flag ok={sb.typescript_ready} label={tt("wa.settings.tsReady", "TypeScript runner", "TypeScript 执行器")} />
            <Flag ok={sb.python_ready} label={tt("wa.settings.pyReady", "Python runner", "Python 执行器")} />
          </div>
          {sb.reason && <p className="mt-2 text-xs text-amber-600">{sb.reason}</p>}
          <p className="mt-2 font-mono text-xs text-[var(--muted-foreground)]">{sb.root}</p>
          {setupTask && (
            <p className={cn("mt-2 text-sm", setupTask.status === "failed" ? "text-red-600" : "text-[var(--muted-foreground)]")}>
              {setupRunning
                ? tt("wa.settings.installing", "Installing @playwright/test, Chromium and the Python runner… this takes a few minutes.", "正在安装 @playwright/test、Chromium 与 Python 执行器……需要几分钟。")
                : setupTask.status === "completed"
                  ? tt("wa.settings.installed", "Toolchain installed.", "工具链安装完成。")
                  : `${tt("wa.settings.installFailed", "Install failed", "安装失败")}: ${setupTask.error ?? ""}`}
            </p>
          )}
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <NumberField label={tt("wa.settings.mem", "Memory limit", "内存上限")} value={draft.sandbox.memory_mb} min={256} max={16384} suffix="MB" disabled={!admin} onChange={(v) => patchSandbox({ memory_mb: v })} />
          <NumberField label={tt("wa.settings.cpu", "CPU quota", "CPU 配额")} value={draft.sandbox.cpu_percent} min={10} max={800} suffix={tt("wa.settings.cpuSuffix", "% (100 = one core)", "%（100 = 一个核）")} disabled={!admin} onChange={(v) => patchSandbox({ cpu_percent: v })} />
          <NumberField label={tt("wa.settings.tasks", "Max processes", "进程数上限")} value={draft.sandbox.tasks_max} min={64} max={4096} disabled={!admin} onChange={(v) => patchSandbox({ tasks_max: v })} />
        </div>
        <div className="max-w-xs text-sm">
          <span className="font-medium">{tt("wa.settings.mode", "Isolation mode", "隔离模式")}</span>
          <Select
            aria-label={tt("wa.settings.mode", "Isolation mode", "隔离模式")}
            className="mt-1 w-full"
            value={draft.sandbox.mode}
            disabled={!admin}
            onChange={(v) => patchSandbox({ mode: v as WaSettings["sandbox"]["mode"] })}
            options={[
              { value: "auto", label: tt("wa.settings.modeAuto", "Auto (isolate when possible)", "自动（具备条件时隔离）") },
              { value: "on", label: tt("wa.settings.modeOn", "Required (fail if unavailable)", "强制（不可用则拒绝执行）") },
              { value: "off", label: tt("wa.settings.modeOff", "Off (development only)", "关闭（仅限开发环境）") },
            ]}
          />
        </div>
      </Section>

      <Section title={tt("wa.settings.exec", "Execution", "执行")} description={tt("wa.settings.execDesc", "Applies to manual runs, scheduled suites and CI triggers.", "适用于手动执行、定时套件和 CI 触发。")}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <NumberField label={tt("wa.settings.parallel", "Parallel scripts", "并发脚本数")} value={draft.max_parallel} min={1} max={8} disabled={!admin} onChange={(v) => patch({ max_parallel: v })} />
          <NumberField label={tt("wa.settings.timeout", "Timeout per attempt", "单次尝试超时")} value={draft.timeout_s} min={30} max={1800} suffix={tt("wa.settings.sec", "s", "秒")} disabled={!admin} onChange={(v) => patch({ timeout_s: v })} />
          <NumberField label={tt("wa.settings.ttl", "Login session cache", "登录会话缓存")} value={draft.login_state_ttl_h} min={1} max={168} suffix={tt("wa.settings.hours", "h", "小时")} disabled={!admin} onChange={(v) => patch({ login_state_ttl_h: v })} />
          <NumberField label={tt("wa.settings.keep", "Keep artefacts", "产物保留")} value={draft.artifacts_keep_days} min={1} max={365} suffix={tt("wa.settings.days", "days", "天")} disabled={!admin} onChange={(v) => patch({ artifacts_keep_days: v })} />
        </div>
        <label className="block max-w-xl text-sm">
          <span className="font-medium">{tt("wa.settings.publicUrl", "Public URL of this platform", "平台访问地址")}</span>
          <input className={cn(FORM_INPUT_CLASS, "mt-1 font-mono text-xs")} value={draft.public_base_url} disabled={!admin} placeholder="https://qa.example.com" onChange={(e) => patch({ public_base_url: e.target.value })} />
          <span className="mt-1 block text-xs text-[var(--muted-foreground)]">{tt("wa.settings.publicUrlHint", "Used for report links in notifications.", "用于通知消息中的报告链接。")}</span>
        </label>
      </Section>

      <Section
        title={tt("wa.settings.notify", "Notification channels", "通知通道")}
        description={tt("wa.settings.notifyDesc", "Suites post their results to these group bots. Webhook URLs contain secrets — only admins see them in full.", "套件执行结果会推送到这些群机器人。Webhook 地址包含密钥，仅管理员可见完整内容。")}
        action={
          admin && (
            <Button size="sm" variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={() => patch({ notify_channels: [...draft.notify_channels, { id: `ch${Date.now().toString(36)}`, name: "", type: "wecom", url: "" }] })}>
              {tt("wa.settings.addChannel", "Add channel", "添加通道")}
            </Button>
          )
        }
      >
        {draft.notify_channels.length === 0 ? (
          <p className="text-sm text-[var(--muted-foreground)]">{tt("wa.settings.noChannels", "No channels.", "暂无通道。")}</p>
        ) : (
          <ul className="space-y-2">
            {draft.notify_channels.map((ch, i) => {
              const set = (p: Partial<NotifyChannel>) => patch({ notify_channels: draft.notify_channels.map((c, j) => (j === i ? { ...c, ...p } : c)) });
              const persisted = data.settings.notify_channels.some((c) => c.id === ch.id);
              return (
                <li key={ch.id} className="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border)] p-2">
                  <input className={cn(FORM_INPUT_CLASS, "w-36")} value={ch.name} disabled={!admin} placeholder={tt("wa.settings.channelName", "Name", "名称")} onChange={(e) => set({ name: e.target.value })} />
                  <Select aria-label={tt("wa.settings.channelType", "Type", "类型")} className="w-44" value={ch.type} disabled={!admin} onChange={(v) => set({ type: v as NotifyChannel["type"] })} options={CHANNEL_TYPES.map((c) => ({ value: c.value, label: zh ? c.zh : c.en }))} />
                  <input className={cn(FORM_INPUT_CLASS, "min-w-60 flex-1 font-mono text-xs")} value={ch.url} disabled={!admin} placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…" onChange={(e) => set({ url: e.target.value })} />
                  <Button size="sm" variant="ghost" icon={<Send className="h-3.5 w-3.5" />} loading={testing === ch.id} disabled={!persisted || dirty} title={!persisted || dirty ? tt("wa.settings.saveFirst", "Save first", "请先保存") : undefined} onClick={async () => {
                    setTesting(ch.id);
                    try {
                      const r = await testNotify(ch.id);
                      setTestResult({ id: ch.id, ...r });
                    } catch (err) {
                      setTestResult({ id: ch.id, ok: false, detail: err instanceof Error ? err.message : String(err) });
                    } finally {
                      setTesting("");
                    }
                  }}>
                    {tt("wa.settings.test", "Test", "测试")}
                  </Button>
                  {admin && <Button size="sm" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => patch({ notify_channels: draft.notify_channels.filter((_, j) => j !== i) })}>{tt("wa.common.remove", "Remove", "移除")}</Button>}
                  {testResult?.id === ch.id && <p className={cn("w-full px-1 text-xs", testResult.ok ? "text-emerald-600" : "text-red-600")}>{testResult.ok ? tt("wa.settings.testOk", "Delivered.", "发送成功。") : testResult.detail}</p>}
                </li>
              );
            })}
          </ul>
        )}
      </Section>

      {admin && (
        <div className="sticky bottom-0 z-10 flex items-center justify-end gap-3 border-t border-[var(--border)] bg-[var(--background)] py-3">
          {saved && !dirty && <span className="text-sm text-emerald-600">{tt("wa.settings.saved", "Saved", "已保存")}</span>}
          <Button variant="ghost" icon={<RefreshCw className="h-4 w-4" />} onClick={load}>{tt("wa.common.refresh", "Refresh", "刷新")}</Button>
          <Button onClick={save} loading={saving} disabled={!dirty}>{tt("wa.common.save", "Save", "保存")}</Button>
        </div>
      )}

      <Section title={tt("wa.settings.ci", "CI access tokens", "CI 访问令牌")} description={tt("wa.settings.ciDesc", "Let pipelines (GitLab CI, Jenkins, GitHub Actions) trigger suites: POST /api/webauto-ci/suites/{id}/run with Authorization: Bearer <token>.", "供流水线（GitLab CI、Jenkins、GitHub Actions）触发套件：POST /api/webauto-ci/suites/{id}/run，并携带 Authorization: Bearer <令牌>。")}>
        <form
          className="flex max-w-lg gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!tokenName.trim()) return;
            try {
              const res = await createCiToken(tokenName.trim());
              setNewToken(res.token);
              setTokenName("");
              setTokens(await listCiTokens());
            } catch (err) {
              setError(err instanceof Error ? err.message : String(err));
            }
          }}
        >
          <input className={FORM_INPUT_CLASS} value={tokenName} onChange={(e) => setTokenName(e.target.value)} placeholder={tt("wa.settings.tokenName", "Token name, e.g. gitlab-main", "令牌名称，例如 gitlab-main")} />
          <Button type="submit" variant="secondary" icon={<KeyRound className="h-4 w-4" />} disabled={!tokenName.trim()}>{tt("wa.settings.createToken", "Create", "创建")}</Button>
        </form>
        {newToken && (
          <InlineAlert tone="success" title={tt("wa.settings.tokenOnce", "Copy it now — it will not be shown again.", "请立即复制——令牌只显示这一次。")}>
            <div className="mt-1 flex items-center gap-2">
              <code className="break-all font-mono text-xs">{newToken}</code>
              <Button size="sm" variant="ghost" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => navigator.clipboard?.writeText(newToken)}>{tt("wa.common.copy", "Copy", "复制")}</Button>
            </div>
          </InlineAlert>
        )}
        {tokens.length > 0 && (
          <table className="w-full max-w-2xl text-sm">
            <tbody className="divide-y divide-[var(--border)]">
              {tokens.map((tok) => (
                <tr key={tok.id}>
                  <td className="py-1.5 pr-3 font-medium">{tok.name}</td>
                  <td className="py-1.5 pr-3 font-mono text-xs text-[var(--muted-foreground)]">{tok.prefix}…</td>
                  <td className="py-1.5 pr-3 text-xs text-[var(--muted-foreground)]">{tok.username}</td>
                  <td className="py-1.5 pr-3 text-xs text-[var(--muted-foreground)]">
                    {tok.last_used_at ? tt("wa.settings.lastUsed", "used {{t}}", "最近使用 {{t}}", { t: new Date(tok.last_used_at * 1000).toLocaleString(zh ? "zh-CN" : "en-US") }) : tt("wa.settings.neverUsed", "never used", "从未使用")}
                  </td>
                  <td className="py-1.5 text-right">
                    <Button size="sm" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setRevoke(tok)}>{tt("wa.settings.revoke", "Revoke", "吊销")}</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>

      <Section title={tt("webauto.tab.browser", "Browser Connection", "浏览器连接")} description={tt("wa.settings.browserDesc", "Pair your own browser (BrowserSkill extension) to explore with a real, logged-in session.", "配对你自己的浏览器（BrowserSkill 扩展），即可用真实的已登录会话进行探索。")}>
        <BrowserConnectionPanel />
      </Section>

      <ConfirmDialog
        open={revoke !== null}
        tone="danger"
        title={tt("wa.settings.revokeQ", "Revoke token \"{{name}}\"?", "吊销令牌“{{name}}”？", { name: revoke?.name ?? "" })}
        confirmLabel={tt("wa.settings.revoke", "Revoke", "吊销")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          if (revoke) await deleteCiToken(revoke.id).catch(() => undefined);
          setRevoke(null);
          setTokens(await listCiTokens().catch(() => []));
        }}
        onCancel={() => setRevoke(null)}
      >
        {tt("wa.settings.revokeNote", "Pipelines using it will get 401 immediately.", "使用该令牌的流水线将立即收到 401。")}
      </ConfirmDialog>
    </div>
  );
}
