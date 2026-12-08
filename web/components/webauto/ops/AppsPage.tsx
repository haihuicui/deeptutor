"use client";

/**
 * `/automation/apps` — 应用与环境 (E1–E4).
 *
 * The system under test as first-class assets: an app owns environments
 * (base URL + variables + login method), and each environment owns test
 * accounts whose secrets live in the encrypted vault. Scripts reference
 * ``BASE_URL`` / ``E2E_*`` variables, so one script runs on every environment.
 * "Check login" logs in now inside the sandbox and shows the landing page —
 * the fastest way to prove a login config before exploring.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import {
  AppWindow,
  KeyRound,
  LogIn,
  Pencil,
  Plus,
  ShieldCheck,
  Star,
  Trash2,
  Upload,
  UserRound,
  X,
} from "lucide-react";

import { Button, ConfirmDialog, Dialog, EmptyState, IconButton, InlineAlert, Select, Skeleton, StatusChip, cn, FORM_INPUT_CLASS } from "@/shared/ui";
import {
  clearStorageState,
  createApp,
  createCredential,
  createEnv,
  deleteApp,
  deleteCredential,
  deleteEnv,
  loginCheck,
  putStorageState,
  updateApp,
  updateCredential,
  updateEnv,
  type LoginCheckResult,
  type LoginConfig,
  type WaApp,
  type WaCredential,
  type WaEnv,
} from "@/lib/webauto-ops-api";
import { useWaT, type WaT } from "./i18n";
import { AutomationShell, Card, fmtTime, useApps } from "./shared";

function loginModeLabel(tt: WaT, mode: string) {
  switch (mode) {
    case "form":
      return tt("wa.login.form", "Form login", "表单登录");
    case "storage_state":
      return tt("wa.login.state", "Uploaded login state", "上传登录态");
    default:
      return tt("wa.login.none", "No login", "无需登录");
  }
}

function errText(err: unknown) {
  return err instanceof Error ? err.message : String(err);
}

// ---------------------------------------------------------------------------
// App dialog
// ---------------------------------------------------------------------------

function AppDialog({ app, open, onClose, onSaved }: { app: WaApp | null; open: boolean; onClose: () => void; onSaved: (app: WaApp) => void }) {
  const { tt } = useWaT();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (open) {
      setName(app?.name ?? "");
      setDescription(app?.description ?? "");
      setError("");
    }
  }, [open, app]);
  const save = async () => {
    setBusy(true);
    try {
      const saved = app ? await updateApp(app.id, { name, description }) : await createApp({ name, description });
      onSaved(saved);
      onClose();
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={app ? tt("wa.app.edit", "Edit app", "编辑应用") : tt("wa.app.new", "New app", "新建应用")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button onClick={save} loading={busy} disabled={!name.trim()}>{tt("wa.common.save", "Save", "保存")}</Button>
        </div>
      }
    >
      <div className="space-y-3">
        <label className="block text-sm font-medium">
          {tt("wa.app.name", "Name", "名称")}
          <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={name} onChange={(e) => setName(e.target.value)} placeholder={tt("wa.app.namePh", "e.g. Mall back-office", "例如：商城后台")} autoFocus />
        </label>
        <label className="block text-sm font-medium">
          {tt("wa.app.desc", "Description", "描述")}
          <textarea className={cn(FORM_INPUT_CLASS, "mt-1 min-h-16")} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Environment dialog
// ---------------------------------------------------------------------------

const EMPTY_LOGIN: LoginConfig = { mode: "none" };

function EnvDialog({
  appId,
  env,
  open,
  onClose,
  onSaved,
}: {
  appId: number;
  env: WaEnv | null;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { tt } = useWaT();
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [vars, setVars] = useState<Array<[string, string]>>([]);
  const [login, setLogin] = useState<LoginConfig>(EMPTY_LOGIN);
  const [advanced, setAdvanced] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setName(env?.name ?? "");
    setBaseUrl(env?.base_url ?? "");
    setIsDefault(env?.is_default ?? false);
    setVars(Object.entries(env?.variables ?? {}));
    setLogin(env?.login ?? EMPTY_LOGIN);
    setAdvanced(Boolean(env?.login?.username_selector || env?.login?.success_selector));
    setError("");
  }, [open, env]);

  const urlOk = /^https?:\/\/.+/i.test(baseUrl.trim());
  const patchLogin = (patch: Partial<LoginConfig>) => setLogin((prev) => ({ ...prev, ...patch }));

  const save = async () => {
    setBusy(true);
    setError("");
    const variables = Object.fromEntries(vars.filter(([k]) => k.trim()).map(([k, v]) => [k.trim(), v]));
    const body = { name: name.trim(), base_url: baseUrl.trim(), variables, login, is_default: isDefault };
    try {
      if (env) await updateEnv(env.id, body);
      else await createEnv(appId, body);
      onSaved();
      onClose();
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  };

  const field = (key: keyof LoginConfig, label: string, placeholder: string) => (
    <label className="block text-xs font-medium text-muted-foreground">
      {label}
      <input
        className={cn(FORM_INPUT_CLASS, "mt-1 font-mono text-xs")}
        value={(login[key] as string) ?? ""}
        placeholder={placeholder}
        onChange={(e) => patchLogin({ [key]: e.target.value })}
      />
    </label>
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      size="lg"
      title={env ? tt("wa.env.edit", "Edit environment", "编辑环境") : tt("wa.env.new", "New environment", "新建环境")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button onClick={save} loading={busy} disabled={!name.trim() || !urlOk}>{tt("wa.common.save", "Save", "保存")}</Button>
        </div>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-[1fr_2fr]">
          <label className="block text-sm font-medium">
            {tt("wa.env.name", "Name", "名称")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={name} onChange={(e) => setName(e.target.value)} placeholder={tt("wa.env.namePh", "test / staging / prod", "测试 / 预发 / 生产")} />
          </label>
          <label className="block text-sm font-medium">
            {tt("wa.env.baseUrl", "Base URL", "基础地址")}
            <input className={cn(FORM_INPUT_CLASS, "mt-1 font-mono text-xs")} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://staging.example.com" />
            {baseUrl.trim() && !urlOk && <span className="mt-1 block text-xs text-destructive">{tt("webauto.targetUrlInvalid", "Must start with http:// or https://", "必须以 http:// 或 https:// 开头")}</span>}
          </label>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
          {tt("wa.env.isDefault", "Default environment of this app", "设为该应用的默认环境")}
        </label>

        <section>
          <div className="mb-1 flex items-center justify-between">
            <p className="text-sm font-medium">{tt("wa.env.vars", "Variables", "环境变量")}</p>
            <Button size="sm" variant="ghost" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setVars((v) => [...v, ["", ""]])}>
              {tt("wa.common.add", "Add", "添加")}
            </Button>
          </div>
          <p className="mb-2 text-xs text-muted-foreground">
            {tt("wa.env.varsHint", "Exposed to scripts as environment variables (process.env.NAME / os.environ). BASE_URL is always set.", "以环境变量形式注入脚本（process.env.NAME / os.environ）；BASE_URL 始终会注入。")}
          </p>
          <div className="space-y-1.5">
            {vars.map(([k, v], i) => (
              <div key={i} className="flex gap-2">
                <input className={cn(FORM_INPUT_CLASS, "w-2/5 font-mono text-xs")} value={k} placeholder="NAME" onChange={(e) => setVars((all) => all.map((row, j) => (j === i ? [e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"), row[1]] : row)))} />
                <input className={cn(FORM_INPUT_CLASS, "flex-1 font-mono text-xs")} value={v} placeholder="value" onChange={(e) => setVars((all) => all.map((row, j) => (j === i ? [row[0], e.target.value] : row)))} />
                <IconButton size="sm" label={tt("wa.common.remove", "Remove", "移除")} icon={<X className="h-3.5 w-3.5" />} onClick={() => setVars((all) => all.filter((_, j) => j !== i))} />
              </div>
            ))}
          </div>
        </section>

        <section className="space-y-3 rounded-lg border border-border p-3">
          <div className="flex items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-sm font-medium">
              <LogIn className="h-4 w-4" />
              {tt("wa.env.login", "Login method", "登录方式")}
            </p>
            <Select
              aria-label={tt("wa.env.login", "Login method", "登录方式")}
              className="w-48"
              value={login.mode}
              onChange={(mode) => patchLogin({ mode: mode as LoginConfig["mode"] })}
              options={[
                { value: "none", label: loginModeLabel(tt, "none") },
                { value: "form", label: loginModeLabel(tt, "form") },
                { value: "storage_state", label: loginModeLabel(tt, "storage_state") },
              ]}
            />
          </div>
          {login.mode === "form" && (
            <>
              <p className="text-xs text-muted-foreground">
                {tt("wa.env.formHint", "The platform logs in once with the account, caches the session (storageState) and reuses it for exploration and every script run.", "平台会用测试账号登录一次并缓存会话（storageState），探索和每次执行脚本都会复用。")}
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                {field("path", tt("wa.env.loginPath", "Login page path", "登录页路径"), "/login")}
                {field("success_url_contains", tt("wa.env.successUrl", "Success: URL contains", "成功判定：URL 包含"), "/dashboard")}
              </div>
              <button type="button" className="text-xs text-primary hover:underline" onClick={() => setAdvanced((v) => !v)}>
                {advanced ? tt("wa.env.hideAdvanced", "Hide selectors", "收起选择器") : tt("wa.env.showAdvanced", "Custom selectors (optional)", "自定义选择器（可选）")}
              </button>
              {advanced && (
                <div className="grid gap-3 sm:grid-cols-2">
                  {field("username_selector", tt("wa.env.userSel", "Username field", "用户名输入框"), "input[name=username]")}
                  {field("password_selector", tt("wa.env.passSel", "Password field", "密码输入框"), "input[type=password]")}
                  {field("submit_selector", tt("wa.env.submitSel", "Submit button", "提交按钮"), "button[type=submit]")}
                  {field("success_selector", tt("wa.env.successSel", "Success: element visible", "成功判定：元素可见"), "nav .avatar")}
                </div>
              )}
            </>
          )}
          {login.mode === "storage_state" && (
            <p className="text-xs text-muted-foreground">
              {tt("wa.env.stateHint", "Upload a Playwright storageState JSON on each test account (e.g. for SSO / captcha logins that cannot be automated).", "在测试账号上传 Playwright storageState JSON（适用于无法自动化的单点登录 / 验证码登录）。")}
            </p>
          )}
        </section>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Credential dialog
// ---------------------------------------------------------------------------

function CredentialDialog({
  env,
  cred,
  open,
  onClose,
  onSaved,
}: {
  env: WaEnv;
  cred: WaCredential | null;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { tt } = useWaT();
  const [label, setLabel] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    setLabel(cred?.label ?? "");
    setUsername(cred?.username ?? "");
    setPassword("");
    setState("");
    setIsDefault(cred?.is_default ?? env.credentials.length === 0);
    setError("");
  }, [open, cred, env]);

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      if (state.trim()) JSON.parse(state);
      if (cred) {
        await updateCredential(cred.id, { label, username, is_default: isDefault, ...(password ? { password } : {}) });
        if (state.trim()) await putStorageState(cred.id, state.trim());
      } else {
        await createCredential(env.id, { label, username, password, is_default: isDefault, storage_state: state.trim() });
      }
      onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof SyntaxError ? tt("wa.cred.badJson", "Login state must be valid JSON.", "登录态必须是合法的 JSON。") : errText(err));
    } finally {
      setBusy(false);
    }
  };

  const readFile = (file: File | undefined) => {
    if (!file) return;
    file.text().then(setState).catch(() => undefined);
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={cred ? tt("wa.cred.edit", "Edit test account", "编辑测试账号") : tt("wa.cred.new", "New test account", "新建测试账号")}
      description={tt("wa.cred.secure", "Passwords and login states are encrypted at rest and never shown again or sent to the model.", "密码与登录态加密存储，保存后不再显示，也不会发送给大模型。")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{tt("wa.common.cancel", "Cancel", "取消")}</Button>
          <Button onClick={save} loading={busy} disabled={!label.trim()}>{tt("wa.common.save", "Save", "保存")}</Button>
        </div>
      }
    >
      <div className="space-y-3">
        <label className="block text-sm font-medium">
          {tt("wa.cred.label", "Label", "账号名称")}
          <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={label} onChange={(e) => setLabel(e.target.value)} placeholder={tt("wa.cred.labelPh", "e.g. Admin / Regular buyer", "例如：管理员 / 普通买家")} />
        </label>
        {env.login.mode !== "storage_state" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm font-medium">
              {tt("wa.cred.username", "Username", "用户名")}
              <input className={cn(FORM_INPUT_CLASS, "mt-1")} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
            </label>
            <label className="block text-sm font-medium">
              {tt("wa.cred.password", "Password", "密码")}
              <input
                type="password"
                className={cn(FORM_INPUT_CLASS, "mt-1")}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
                placeholder={cred?.has_secret ? tt("wa.cred.unchanged", "•••••• (unchanged)", "••••••（不修改）") : ""}
              />
            </label>
          </div>
        )}
        {env.login.mode === "storage_state" && (
          <div>
            <div className="mb-1 flex items-center justify-between">
              <span className="text-sm font-medium">{tt("wa.cred.state", "Login state (storageState JSON)", "登录态（storageState JSON）")}</span>
              <label className="flex cursor-pointer items-center gap-1 text-xs text-primary hover:underline">
                <Upload className="h-3.5 w-3.5" />
                {tt("wa.cred.uploadFile", "Upload file", "上传文件")}
                <input type="file" accept="application/json,.json" className="hidden" onChange={(e) => readFile(e.target.files?.[0])} />
              </label>
            </div>
            <textarea
              className={cn(FORM_INPUT_CLASS, "min-h-28 font-mono text-xs")}
              value={state}
              onChange={(e) => setState(e.target.value)}
              placeholder={cred?.has_state ? tt("wa.cred.stateKept", "A login state is stored — paste a new one to replace it.", "已保存登录态；粘贴新的内容即可替换。") : '{"cookies": [...], "origins": [...]}'}
            />
            <p className="mt-1 text-xs text-muted-foreground">
              {tt("wa.cred.stateHow", "Export with: npx playwright codegen --save-storage=state.json <url>", "导出方式：npx playwright codegen --save-storage=state.json <地址>")}
            </p>
          </div>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
          {tt("wa.cred.isDefault", "Default account of this environment", "设为该环境的默认账号")}
        </label>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Environment card
// ---------------------------------------------------------------------------

function EnvCard({ env, onEdit, onChanged }: { env: WaEnv; onEdit: () => void; onChanged: () => void }) {
  const { tt, lang } = useWaT();
  const [credDialog, setCredDialog] = useState<{ open: boolean; cred: WaCredential | null }>({ open: false, cred: null });
  const [confirm, setConfirm] = useState<null | { kind: "env" } | { kind: "cred"; cred: WaCredential }>(null);
  const [checking, setChecking] = useState<number | null>(null);
  const [check, setCheck] = useState<(LoginCheckResult & { label: string }) | null>(null);
  const [error, setError] = useState("");

  const runCheck = async (cred: WaCredential) => {
    setChecking(cred.id);
    setError("");
    try {
      const result = await loginCheck(cred.id);
      setCheck({ ...result, label: cred.label });
      onChanged();
    } catch (err) {
      setError(errText(err));
    } finally {
      setChecking(null);
    }
  };

  const doDelete = async () => {
    if (!confirm) return;
    try {
      if (confirm.kind === "env") await deleteEnv(env.id);
      else await deleteCredential(confirm.cred.id);
      onChanged();
    } catch (err) {
      setError(errText(err));
    } finally {
      setConfirm(null);
    }
  };

  const varCount = Object.keys(env.variables).length;

  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="flex items-center gap-2 font-medium">
            {env.name}
            {env.is_default && (
              <StatusChip tone="info" icon={<Star className="h-3 w-3" />}>
                {tt("wa.common.default", "Default", "默认")}
              </StatusChip>
            )}
          </p>
          <a href={env.base_url} target="_blank" rel="noreferrer" className="block truncate font-mono text-xs text-muted-foreground hover:text-primary">
            {env.base_url}
          </a>
        </div>
        <div className="flex items-center gap-1">
          <Link href={`/automation/explore?env=${env.id}`}>
            <Button size="sm" variant="secondary">{tt("wa.env.explore", "Explore", "探索")}</Button>
          </Link>
          <IconButton size="sm" label={tt("wa.common.edit", "Edit", "编辑")} icon={<Pencil className="h-3.5 w-3.5" />} onClick={onEdit} />
          <IconButton size="sm" label={tt("wa.common.delete", "Delete", "删除")} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm({ kind: "env" })} />
        </div>
      </div>
      <div className="flex flex-wrap gap-2 text-xs">
        <StatusChip tone={env.login.mode === "none" ? "neutral" : "info"} icon={<LogIn className="h-3 w-3" />}>
          {loginModeLabel(tt, env.login.mode)}
          {env.login.mode === "form" && env.login.path ? ` · ${env.login.path}` : ""}
        </StatusChip>
        {varCount > 0 && (
          <StatusChip tone="neutral" title={Object.keys(env.variables).join(", ")}>
            {tt("wa.env.varCount", "{{n}} variables", "{{n}} 个变量", { n: varCount })}
          </StatusChip>
        )}
      </div>

      {env.login.mode !== "none" && (
        <div className="rounded-lg bg-muted/40 p-2">
          <div className="mb-1 flex items-center justify-between px-1">
            <p className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
              <KeyRound className="h-3.5 w-3.5" />
              {tt("wa.cred.title", "Test accounts", "测试账号")}
            </p>
            <Button size="sm" variant="ghost" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCredDialog({ open: true, cred: null })}>
              {tt("wa.common.add", "Add", "添加")}
            </Button>
          </div>
          {env.credentials.length === 0 ? (
            <p className="px-1 pb-1 text-xs text-muted-foreground">{tt("wa.cred.empty", "No account yet — exploration and runs will be anonymous.", "尚无账号——探索与执行将以未登录状态进行。")}</p>
          ) : (
            <ul className="divide-y divide-border">
              {env.credentials.map((cred) => (
                <li key={cred.id} className="flex flex-wrap items-center justify-between gap-2 px-1 py-1.5">
                  <div className="flex min-w-0 items-center gap-2 text-sm">
                    <UserRound className="h-4 w-4 shrink-0 text-muted-foreground" />
                    <span className="font-medium">{cred.label}</span>
                    {cred.username && <span className="truncate text-xs text-muted-foreground">{cred.username}</span>}
                    {cred.is_default && <Star className="h-3 w-3 text-amber-500" />}
                    {cred.has_state && (
                      <span className="flex items-center gap-0.5 text-[11px] text-emerald-600 dark:text-emerald-400" title={tt("wa.cred.cached", "Cached login state", "已缓存登录态")}>
                        <ShieldCheck className="h-3 w-3" />
                        {fmtTime(cred.state_at, lang)}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1">
                    {env.login.mode === "form" && (
                      <Button size="sm" variant="ghost" loading={checking === cred.id} onClick={() => runCheck(cred)}>
                        {tt("wa.cred.check", "Check login", "验证登录")}
                      </Button>
                    )}
                    {cred.has_state && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={async () => {
                          await clearStorageState(cred.id).catch(() => undefined);
                          onChanged();
                        }}
                      >
                        {tt("wa.cred.clearState", "Clear session", "清除会话")}
                      </Button>
                    )}
                    <IconButton size="sm" label={tt("wa.common.edit", "Edit", "编辑")} icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setCredDialog({ open: true, cred })} />
                    <IconButton size="sm" label={tt("wa.common.delete", "Delete", "删除")} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm({ kind: "cred", cred })} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}

      <CredentialDialog env={env} cred={credDialog.cred} open={credDialog.open} onClose={() => setCredDialog({ open: false, cred: null })} onSaved={onChanged} />
      <ConfirmDialog
        open={confirm !== null}
        tone="danger"
        title={confirm?.kind === "env" ? tt("wa.env.deleteQ", "Delete environment \"{{name}}\"?", "删除环境“{{name}}”？", { name: env.name }) : tt("wa.cred.deleteQ", "Delete this test account?", "删除该测试账号？")}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={doDelete}
        onCancel={() => setConfirm(null)}
      >
        {confirm?.kind === "env" && tt("wa.env.deleteNote", "Its test accounts are deleted too. Scripts keep their content but lose the environment link.", "其下的测试账号会一并删除；脚本内容保留，但不再关联该环境。")}
      </ConfirmDialog>
      <Dialog
        open={check !== null}
        onClose={() => setCheck(null)}
        size="lg"
        title={check?.ok ? tt("wa.cred.checkOk", "Login succeeded — {{label}}", "登录成功 — {{label}}", { label: check?.label ?? "" }) : tt("wa.cred.checkFail", "Login failed — {{label}}", "登录失败 — {{label}}", { label: check?.label ?? "" })}
      >
        {check && (
          <div className="space-y-3">
            <InlineAlert tone={check.ok ? "success" : "danger"}>
              {check.ok
                ? tt("wa.cred.checkOkDesc", "{{n}} cookies captured in {{s}}s. The session is cached and reused by exploration and runs.", "用时 {{s}} 秒，获取 {{n}} 个 Cookie；会话已缓存，供探索与执行复用。", { n: check.cookies ?? 0, s: check.duration_s })
                : check.error}
            </InlineAlert>
            {check.screenshot && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={`data:image/png;base64,${check.screenshot}`} alt={tt("wa.cred.checkShot", "Page after login", "登录后的页面")} className="w-full rounded-lg border border-border" />
            )}
          </div>
        )}
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function AppsPage() {
  const { tt } = useWaT();
  const router = useRouter();
  const params = useSearchParams();
  const { apps, loading, error, refresh } = useApps();
  const selectedId = Number(params.get("app") || 0) || apps[0]?.id || 0;
  const app = apps.find((a) => a.id === selectedId) ?? null;
  const [appDialog, setAppDialog] = useState<{ open: boolean; app: WaApp | null }>({ open: false, app: null });
  const [envDialog, setEnvDialog] = useState<{ open: boolean; env: WaEnv | null }>({ open: false, env: null });
  const [confirmApp, setConfirmApp] = useState(false);

  const select = (id: number) => router.replace(`/automation/apps?app=${id}`, { scroll: false });

  return (
    <AutomationShell
      title={tt("wa.apps.title", "Apps & environments", "应用与环境")}
      subtitle={tt("wa.apps.subtitle", "The systems under test: environments, variables, login method and test accounts.", "被测系统：环境地址、变量、登录方式与测试账号。")}
      actions={
        <Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setAppDialog({ open: true, app: null })}>
          {tt("wa.app.new", "New app", "新建应用")}
        </Button>
      }
    >
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {loading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : apps.length === 0 ? (
        <EmptyState
          icon={<AppWindow className="h-8 w-8" />}
          title={tt("wa.apps.empty", "No apps yet", "还没有应用")}
          description={tt("wa.apps.emptyDesc", "Register the web app you test, then add its environments (test / staging / prod).", "登记要测试的 Web 应用，然后为它添加环境（测试 / 预发 / 生产）。")}
          action={
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => setAppDialog({ open: true, app: null })}>
              {tt("wa.app.new", "New app", "新建应用")}
            </Button>
          }
        />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
          <ul className="space-y-1">
            {apps.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => select(item.id)}
                  className={cn(
                    "w-full rounded-lg px-3 py-2 text-left transition-colors",
                    item.id === selectedId ? "bg-primary/10 text-foreground" : "hover:bg-muted",
                  )}
                >
                  <p className="truncate text-sm font-medium">{item.name}</p>
                  <p className="text-xs text-muted-foreground">
                    {tt("wa.apps.counts", "{{e}} env · {{s}} scripts", "{{e}} 个环境 · {{s}} 个脚本", { e: item.envs.length, s: item.script_count ?? 0 })}
                  </p>
                </button>
              </li>
            ))}
          </ul>
          {app && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-lg font-semibold">{app.name}</h2>
                  {app.description && <p className="text-sm text-muted-foreground">{app.description}</p>}
                  <Link href={`/automation/scripts?app=${app.id}`} className="text-xs text-primary hover:underline">
                    {tt("wa.apps.viewScripts", "View its {{n}} scripts →", "查看其 {{n}} 个脚本 →", { n: app.script_count ?? 0 })}
                  </Link>
                </div>
                <div className="flex gap-1">
                  <Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setEnvDialog({ open: true, env: null })}>
                    {tt("wa.env.new", "New environment", "新建环境")}
                  </Button>
                  <IconButton size="sm" label={tt("wa.common.edit", "Edit", "编辑")} icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setAppDialog({ open: true, app })} />
                  <IconButton size="sm" label={tt("wa.common.delete", "Delete", "删除")} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirmApp(true)} />
                </div>
              </div>
              {app.envs.length === 0 ? (
                <EmptyState
                  compact
                  title={tt("wa.env.empty", "No environments", "还没有环境")}
                  description={tt("wa.env.emptyDesc", "Add at least one environment with its base URL.", "至少添加一个环境并填写基础地址。")}
                />
              ) : (
                <div className="grid gap-3 xl:grid-cols-2">
                  {app.envs.map((env) => (
                    <EnvCard key={env.id} env={env} onEdit={() => setEnvDialog({ open: true, env })} onChanged={refresh} />
                  ))}
                </div>
              )}
              <EnvDialog appId={app.id} env={envDialog.env} open={envDialog.open} onClose={() => setEnvDialog({ open: false, env: null })} onSaved={refresh} />
            </div>
          )}
        </div>
      )}
      <AppDialog
        app={appDialog.app}
        open={appDialog.open}
        onClose={() => setAppDialog({ open: false, app: null })}
        onSaved={(saved) => {
          refresh();
          select(saved.id);
        }}
      />
      <ConfirmDialog
        open={confirmApp}
        tone="danger"
        title={tt("wa.app.deleteQ", "Delete app \"{{name}}\"?", "删除应用“{{name}}”？", { name: app?.name ?? "" })}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          if (app) await deleteApp(app.id).catch(() => undefined);
          setConfirmApp(false);
          router.replace("/automation/apps");
          refresh();
        }}
        onCancel={() => setConfirmApp(false)}
      >
        {tt("wa.app.deleteNote", "Its environments and accounts are deleted. Scripts are kept and become unassigned.", "其下环境与账号会被删除；脚本保留并变为“未归属”。")}
      </ConfirmDialog>
    </AutomationShell>
  );
}
