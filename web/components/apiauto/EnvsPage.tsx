"use client";

/**
 * `/api-automation/envs` — per-environment API settings (environments
 * themselves are shared with web automation):
 *   - service URLs, variables, common headers
 *   - protection level (normal / sensitive / production), egress allow-list,
 *     QPS / timeout / TLS
 *   - auth profiles (none / basic / bearer / API key / OAuth2 / login flow)
 *     with a "test" button
 *   - write approvals for production environments
 */
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { CheckCircle2, KeyRound, Pencil, Plus, Server, ShieldAlert, Trash2, XCircle } from "lucide-react";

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
  FORM_INPUT_CLASS,
  cn,
} from "@/shared/ui";
import {
  createAuthProfile,
  decideApproval,
  deleteAuthProfile,
  getEnvConfig,
  listApprovals,
  listAuthProfiles,
  listServices,
  putEnvConfig,
  requestApproval,
  testAuthProfile,
  updateAuthProfile,
  type Approval,
  type AuthProfile,
  type AuthProfileInput,
  type EnvConfig,
} from "@/lib/apiauto-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { useApps } from "@/components/webauto/ops/shared";
import { ApiShell, Card, errMsg, fmtTime, pretty, useQueryParam } from "./shared";

// ---------------------------------------------------------------------------
// Small key/value editor
// ---------------------------------------------------------------------------

type Row = { k: string; v: string };

function toRows(obj: Record<string, unknown> | undefined): Row[] {
  return Object.entries(obj ?? {}).map(([k, v]) => ({ k, v: typeof v === "string" ? v : JSON.stringify(v) }));
}

function fromRows(rows: Row[], parseJson = false): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const { k, v } of rows) {
    if (!k.trim()) continue;
    if (parseJson) {
      try {
        out[k.trim()] = /^[[{0-9"tfn-]/.test(v.trim()) ? JSON.parse(v) : v;
      } catch {
        out[k.trim()] = v;
      }
    } else out[k.trim()] = v;
  }
  return out;
}

function KvEditor({
  rows,
  onChange,
  keyPlaceholder,
  valuePlaceholder,
  suggestions,
}: {
  rows: Row[];
  onChange: (rows: Row[]) => void;
  keyPlaceholder: string;
  valuePlaceholder: string;
  suggestions?: { k: string; v: string }[];
}) {
  const { tt } = useWaT();
  const set = (i: number, patch: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const missing = (suggestions ?? []).filter((s) => !rows.some((r) => r.k === s.k));
  return (
    <div className="space-y-1.5">
      {rows.map((r, i) => (
        <div key={i} className="flex gap-2">
          <input className={cn(FORM_INPUT_CLASS, "w-1/3 font-mono text-xs")} value={r.k} placeholder={keyPlaceholder} onChange={(e) => set(i, { k: e.target.value })} />
          <input className={cn(FORM_INPUT_CLASS, "flex-1 font-mono text-xs")} value={r.v} placeholder={valuePlaceholder} onChange={(e) => set(i, { v: e.target.value })} />
          <button
            type="button"
            aria-label={tt("aa.remove", "Remove", "移除")}
            onClick={() => onChange(rows.filter((_, j) => j !== i))}
            className="rounded-lg px-2 text-muted-foreground hover:text-destructive"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => onChange([...rows, { k: "", v: "" }])} className="inline-flex items-center gap-1 text-xs text-primary hover:underline">
          <Plus className="h-3 w-3" />
          {tt("aa.addRow", "Add", "添加")}
        </button>
        {missing.map((s) => (
          <button
            key={s.k}
            type="button"
            onClick={() => onChange([...rows, s])}
            className="rounded-full border border-dashed border-border px-2 py-0.5 text-[11px] text-muted-foreground hover:border-primary hover:text-foreground"
          >
            + {s.k}
          </button>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Env config
// ---------------------------------------------------------------------------

function protectionLabel(tt: WaT, p: string) {
  if (p === "production") return tt("aa.prot.production", "Production (read-only, writes need approval)", "生产（只读，写操作需审批）");
  if (p === "sensitive") return tt("aa.prot.sensitive", "Sensitive (writes need confirmation)", "敏感（写操作需确认）");
  return tt("aa.prot.normal", "Normal (test environment)", "普通（测试环境）");
}

function EnvConfigCard({ envId, onProtection }: { envId: number; onProtection: (p: string) => void }) {
  const { tt } = useWaT();
  const [cfg, setCfg] = useState<EnvConfig | null>(null);
  const [services, setServices] = useState<Row[]>([]);
  const [vars, setVars] = useState<Row[]>([]);
  const [headers, setHeaders] = useState<Row[]>([]);
  const [egress, setEgress] = useState("");
  const [suggest, setSuggest] = useState<{ k: string; v: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "success" | "danger"; text: string } | null>(null);

  const apply = useCallback(
    (c: EnvConfig) => {
      setCfg(c);
      setServices(toRows(c.services));
      setVars(toRows(c.variables));
      setHeaders(toRows(c.headers));
      setEgress((c.egress_allow ?? []).join("\n"));
      onProtection(c.protection);
    },
    [onProtection],
  );

  useEffect(() => {
    setCfg(null);
    setMsg(null);
    getEnvConfig(envId)
      .then(apply)
      .catch((err) => setMsg({ tone: "danger", text: errMsg(err) }));
    listServices()
      .then((svcs) =>
        setSuggest(
          svcs
            .map((s) => ({ k: s.name, v: s.meta?.suggested_url ?? "" }))
            .filter((s) => s.k)
            .slice(0, 12),
        ),
      )
      .catch(() => undefined);
  }, [envId, apply]);

  const save = async () => {
    if (!cfg) return;
    setBusy(true);
    setMsg(null);
    try {
      const next = await putEnvConfig(envId, {
        services: fromRows(services) as Record<string, string>,
        variables: fromRows(vars, true),
        headers: fromRows(headers) as Record<string, string>,
        protection: cfg.protection,
        egress_allow: egress
          .split(/[\n,]/)
          .map((s) => s.trim())
          .filter(Boolean),
        allow_private: cfg.allow_private,
        qps_limit: cfg.qps_limit,
        timeout_s: cfg.timeout_s,
        verify_tls: cfg.verify_tls,
      });
      apply(next);
      setMsg({ tone: "success", text: tt("aa.saved", "Saved", "已保存") });
    } catch (err) {
      setMsg({ tone: "danger", text: errMsg(err) });
    } finally {
      setBusy(false);
    }
  };

  if (!cfg) return msg ? <InlineAlert tone="danger">{msg.text}</InlineAlert> : <Skeleton className="h-80" />;
  return (
    <Card className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">{tt("aa.envcfg.title", "API settings for this environment", "该环境的接口配置")}</h2>
          <p className="text-xs text-muted-foreground">
            {tt("aa.envcfg.base", "Base URL: {{url}} — used for relative URLs and {{ref}}", "基础地址：{{url}} —— 相对路径与 {{ref}} 默认使用它", {
              url: cfg.env?.base_url || "—",
              ref: "{{svc.default}}",
            })}
          </p>
        </div>
        <Button size="sm" onClick={save} disabled={busy}>
          {busy ? tt("aa.saving", "Saving…", "保存中…") : tt("aa.save", "Save", "保存")}
        </Button>
      </div>
      {msg && <InlineAlert tone={msg.tone}>{msg.text}</InlineAlert>}

      <Field
        label={tt("aa.envcfg.services", "Service URLs", "服务地址")}
        hint={tt("aa.envcfg.servicesHint", "Referenced in cases as {{ref}}. Click a suggestion to add an imported service.", "用例中以 {{ref}} 引用。点击建议项可快速添加已导入的服务。", { ref: "{{svc.<name>}}" })}
      >
        <KvEditor rows={services} onChange={setServices} keyPlaceholder="petstore" valuePlaceholder="https://petstore3.swagger.io/api/v3" suggestions={suggest} />
      </Field>
      <Field label={tt("aa.envcfg.vars", "Variables", "环境变量")} hint={tt("aa.envcfg.varsHint", "Referenced as {{ref}}; JSON values are parsed.", "以 {{ref}} 引用；JSON 值会被解析。", { ref: "{{env.<name>}}" })}>
        <KvEditor rows={vars} onChange={setVars} keyPlaceholder="default_sku" valuePlaceholder="SKU-001" />
      </Field>
      <Field label={tt("aa.envcfg.headers", "Common headers", "公共请求头")} hint={tt("aa.envcfg.headersHint", "Sent with every request in this environment.", "该环境下每个请求都会携带。")}>
        <KvEditor rows={headers} onChange={setHeaders} keyPlaceholder="fecshop-lang" valuePlaceholder="zh" />
      </Field>

      <div className="grid gap-3 md:grid-cols-2">
        <Field label={tt("aa.envcfg.protection", "Protection level", "保护级别")}>
          <Select
            value={cfg.protection}
            onChange={(v) => setCfg({ ...cfg, protection: v })}
            aria-label={tt("aa.envcfg.protection", "Protection level", "保护级别")}
            options={["normal", "sensitive", "production"].map((p) => ({ value: p, label: protectionLabel(tt, p) }))}
          />
        </Field>
        <Field label={tt("aa.envcfg.egress", "Extra allowed hosts", "额外允许访问的域名")} hint={tt("aa.envcfg.egressHint", "Service hosts are allowed automatically. One per line, *.example.com supported.", "服务地址的域名自动放行。每行一个，支持 *.example.com。")}>
          <textarea className={cn(FORM_INPUT_CLASS, "h-[38px] min-h-[38px] font-mono text-xs")} value={egress} onChange={(e) => setEgress(e.target.value)} />
        </Field>
        <Field label={tt("aa.envcfg.qps", "QPS limit", "QPS 上限")}>
          <input
            type="number"
            min={0.2}
            max={200}
            step={0.5}
            className={FORM_INPUT_CLASS}
            value={cfg.qps_limit}
            onChange={(e) => setCfg({ ...cfg, qps_limit: Number(e.target.value) })}
          />
        </Field>
        <Field label={tt("aa.envcfg.timeout", "Request timeout (s)", "请求超时（秒）")}>
          <input
            type="number"
            min={1}
            max={300}
            className={FORM_INPUT_CLASS}
            value={cfg.timeout_s}
            onChange={(e) => setCfg({ ...cfg, timeout_s: Number(e.target.value) })}
          />
        </Field>
      </div>
      <div className="flex flex-wrap gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={cfg.verify_tls} onChange={(e) => setCfg({ ...cfg, verify_tls: e.target.checked })} />
          {tt("aa.envcfg.tls", "Verify TLS certificates", "校验 TLS 证书")}
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={cfg.allow_private} onChange={(e) => setCfg({ ...cfg, allow_private: e.target.checked })} />
          {tt("aa.envcfg.private", "Allow private / intranet addresses (admin only)", "允许访问内网地址（仅管理员）")}
        </label>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Auth profiles
// ---------------------------------------------------------------------------

const AUTH_KINDS = ["none", "basic", "bearer", "apikey", "oauth2", "login"] as const;

function authKindLabel(tt: WaT, k: string) {
  switch (k) {
    case "none":
      return tt("aa.auth.none", "No auth", "无鉴权");
    case "basic":
      return "Basic Auth";
    case "bearer":
      return "Bearer Token";
    case "apikey":
      return "API Key";
    case "oauth2":
      return "OAuth2";
    case "login":
      return tt("aa.auth.login", "Login API flow", "登录接口取 Token");
    default:
      return k;
  }
}

const SECRET_FIELDS: Record<string, string[]> = {
  none: [],
  basic: ["password"],
  bearer: ["token"],
  apikey: ["key"],
  oauth2: ["client_secret", "password"],
  login: ["password"],
};

const LOGIN_TEMPLATE = {
  request: {
    method: "POST",
    url: "/login",
    json: { username: "demo", password: "{{secret.password}}" },
  },
  success: { jsonpath: "$.token", not_null: true },
  extract: { from: "jsonpath", path: "$.token" },
  inject: { in: "header", name: "Authorization", prefix: "Bearer " },
};

function AuthDialog({
  open,
  envId,
  profile,
  onClose,
  onSaved,
}: {
  open: boolean;
  envId: number;
  profile: AuthProfile | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { tt } = useWaT();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<string>("bearer");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [configText, setConfigText] = useState("{}");
  const [secrets, setSecrets] = useState<Row[]>([]);
  const [ttl, setTtl] = useState(1800);
  const [isDefault, setIsDefault] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setError("");
    setName(profile?.name ?? "");
    setKind(profile?.kind ?? "bearer");
    const cfg = profile?.config ?? {};
    setConfig(cfg);
    setConfigText(pretty(cfg) || "{}");
    const keys = new Set([...(profile?.secret_keys ?? []), ...(SECRET_FIELDS[profile?.kind ?? "bearer"] ?? [])]);
    setSecrets(Array.from(keys).map((k) => ({ k, v: "" })));
    setTtl(profile?.ttl_s ?? 1800);
    setIsDefault(profile?.is_default ?? false);
  }, [open, profile]);

  const changeKind = (k: string) => {
    setKind(k);
    if (!profile) {
      const cfg = k === "login" ? LOGIN_TEMPLATE : k === "apikey" ? { name: "X-API-Key", in: "header" } : k === "oauth2" ? { grant: "client_credentials", token_url: "", client_id: "" } : {};
      setConfig(cfg);
      setConfigText(pretty(cfg) || "{}");
      setSecrets((SECRET_FIELDS[k] ?? []).map((s) => ({ k: s, v: "" })));
    }
  };

  const setCfgField = (key: string, value: unknown) => {
    const next = { ...config, [key]: value };
    setConfig(next);
    setConfigText(pretty(next));
  };

  const submit = async () => {
    let cfg: Record<string, unknown>;
    try {
      cfg = configText.trim() ? JSON.parse(configText) : {};
    } catch {
      setError(tt("aa.auth.badJson", "Config is not valid JSON", "配置不是合法的 JSON"));
      return;
    }
    const sec: Record<string, string> = {};
    secrets.forEach((r) => {
      if (r.k.trim() && r.v) sec[r.k.trim()] = r.v;
    });
    const body: AuthProfileInput = { name: name.trim(), kind, config: cfg, ttl_s: ttl, is_default: isDefault };
    if (Object.keys(sec).length || !profile) body.secrets = sec;
    setBusy(true);
    setError("");
    try {
      if (profile) await updateAuthProfile(profile.id, body);
      else await createAuthProfile(envId, body);
      onSaved();
      onClose();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const str = (k: string) => String((config as Record<string, unknown>)[k] ?? "");
  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="lg"
      busy={busy}
      title={profile ? tt("aa.auth.edit", "Edit auth profile", "编辑鉴权配置") : tt("aa.auth.new", "New auth profile", "新建鉴权配置")}
      description={tt(
        "aa.auth.desc",
        "Cases reference a profile by name (auth: name). Tokens are cached and refreshed automatically; secrets are encrypted and masked in every log and AI prompt.",
        "用例通过名称引用（auth: 名称）。Token 自动缓存与刷新；密钥加密存储，在日志与 AI 提示词中一律脱敏。",
      )}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {tt("aa.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={submit} disabled={busy || !name.trim()}>
            {tt("aa.save", "Save", "保存")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tt("aa.auth.name", "Name", "名称")} hint={tt("aa.auth.nameHint", "Letters, digits, _ — e.g. buyer_login", "字母数字下划线，如 buyer_login")}>
            <input className={FORM_INPUT_CLASS} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={tt("aa.auth.kind", "Type", "类型")}>
            <Select value={kind} onChange={changeKind} aria-label={tt("aa.auth.kind", "Type", "类型")} options={AUTH_KINDS.map((k) => ({ value: k, label: authKindLabel(tt, k) }))} />
          </Field>
        </div>
        {kind === "basic" && (
          <Field label={tt("aa.auth.username", "Username", "用户名")}>
            <input className={FORM_INPUT_CLASS} value={str("username")} onChange={(e) => setCfgField("username", e.target.value)} />
          </Field>
        )}
        {kind === "apikey" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={tt("aa.auth.keyName", "Header / query name", "参数名")}>
              <input className={FORM_INPUT_CLASS} value={str("name")} onChange={(e) => setCfgField("name", e.target.value)} />
            </Field>
            <Field label={tt("aa.auth.keyIn", "Send in", "位置")}>
              <Select
                value={str("in") || "header"}
                onChange={(v) => setCfgField("in", v)}
                aria-label={tt("aa.auth.keyIn", "Send in", "位置")}
                options={[
                  { value: "header", label: "Header" },
                  { value: "query", label: "Query" },
                ]}
              />
            </Field>
          </div>
        )}
        {kind === "oauth2" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Token URL">
              <input className={FORM_INPUT_CLASS} value={str("token_url")} onChange={(e) => setCfgField("token_url", e.target.value)} />
            </Field>
            <Field label="Client ID">
              <input className={FORM_INPUT_CLASS} value={str("client_id")} onChange={(e) => setCfgField("client_id", e.target.value)} />
            </Field>
            <Field label="Grant">
              <Select
                value={str("grant") || "client_credentials"}
                onChange={(v) => setCfgField("grant", v)}
                aria-label={tt("aa.auth.grant", "Grant type", "授权方式")}
                options={[
                  { value: "client_credentials", label: "client_credentials" },
                  { value: "password", label: "password" },
                ]}
              />
            </Field>
            <Field label="Scope">
              <input className={FORM_INPUT_CLASS} value={str("scope")} onChange={(e) => setCfgField("scope", e.target.value)} />
            </Field>
          </div>
        )}
        {kind !== "none" && (
          <Field
            label={tt("aa.auth.config", "Config (JSON)", "配置（JSON）")}
            hint={
              kind === "login"
                ? tt(
                    "aa.auth.loginHint",
                    "request → success check → extract (jsonpath / header / cookie / regex) → inject (header / query / cookie). Use {{ref}} for secrets.",
                    "request 登录请求 → success 成功判断 → extract 提取（jsonpath / header / cookie / regex）→ inject 注入（header / query / cookie）。密钥用 {{ref}} 引用。",
                    { ref: "{{secret.password}}" },
                  )
                : tt("aa.auth.configHint", "Fields above edit this JSON; advanced keys (header, prefix) can be set here.", "上方字段会同步到此 JSON；高级项（header、prefix 等）可在此修改。")
            }
          >
            <textarea
              className={cn(FORM_INPUT_CLASS, "font-mono text-xs", kind === "login" ? "h-56" : "h-28")}
              value={configText}
              onChange={(e) => {
                setConfigText(e.target.value);
                try {
                  setConfig(JSON.parse(e.target.value));
                } catch {
                  /* keep typing */
                }
              }}
            />
          </Field>
        )}
        {kind !== "none" && (
          <Field
            label={tt("aa.auth.secrets", "Secrets", "密钥")}
            hint={
              profile?.has_secret
                ? tt("aa.auth.secretsKeep", "Stored: {{keys}}. Leave blank to keep the current value.", "已保存：{{keys}}。留空表示不修改。", {
                    keys: (profile.secret_keys ?? []).join(", ") || "—",
                  })
                : tt("aa.auth.secretsHint", "Encrypted at rest; never shown again.", "加密存储，保存后不再显示。")
            }
          >
            <div className="space-y-1.5">
              {secrets.map((r, i) => (
                <div key={i} className="flex gap-2">
                  <input
                    className={cn(FORM_INPUT_CLASS, "w-1/3 font-mono text-xs")}
                    value={r.k}
                    onChange={(e) => setSecrets(secrets.map((x, j) => (j === i ? { ...x, k: e.target.value } : x)))}
                  />
                  <input
                    type="password"
                    autoComplete="new-password"
                    className={cn(FORM_INPUT_CLASS, "flex-1 text-xs")}
                    value={r.v}
                    placeholder={profile?.secret_keys?.includes(r.k) ? "••••••" : ""}
                    onChange={(e) => setSecrets(secrets.map((x, j) => (j === i ? { ...x, v: e.target.value } : x)))}
                  />
                </div>
              ))}
              <button type="button" onClick={() => setSecrets([...secrets, { k: "", v: "" }])} className="inline-flex items-center gap-1 text-xs text-primary hover:underline">
                <Plus className="h-3 w-3" />
                {tt("aa.addRow", "Add", "添加")}
              </button>
            </div>
          </Field>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tt("aa.auth.ttl", "Token cache (s)", "Token 缓存（秒）")}>
            <input type="number" min={30} max={604800} className={FORM_INPUT_CLASS} value={ttl} onChange={(e) => setTtl(Number(e.target.value))} />
          </Field>
          <label className="mt-6 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
            {tt("aa.auth.default", "Default for cases without auth", "作为未指定 auth 的用例的默认鉴权")}
          </label>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

function AuthProfilesCard({ envId }: { envId: number }) {
  const { tt, lang } = useWaT();
  const [profiles, setProfiles] = useState<AuthProfile[] | null>(null);
  const [edit, setEdit] = useState<AuthProfile | null | undefined>(undefined);
  const [del, setDel] = useState<AuthProfile | null>(null);
  const [testing, setTesting] = useState<number | null>(null);
  const [results, setResults] = useState<Record<number, { ok: boolean; text: string }>>({});
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setProfiles(await listAuthProfiles(envId));
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [envId]);
  useEffect(() => {
    setProfiles(null);
    setResults({});
    load();
  }, [load]);

  const test = async (p: AuthProfile) => {
    setTesting(p.id);
    try {
      const r = await testAuthProfile(p.id);
      const injected = r.injects ? [...Object.keys(r.injects.headers), ...Object.keys(r.injects.params), ...Object.keys(r.injects.cookies)].join(", ") : "";
      setResults((m) => ({
        ...m,
        [p.id]: r.ok
          ? { ok: true, text: tt("aa.auth.testOk", "OK in {{ms}}ms · injects {{what}}", "成功，耗时 {{ms}}ms · 注入 {{what}}", { ms: Math.round(r.duration_ms ?? 0), what: injected || "—" }) }
          : { ok: false, text: r.error || "failed" },
      }));
    } catch (err) {
      setResults((m) => ({ ...m, [p.id]: { ok: false, text: errMsg(err) } }));
    } finally {
      setTesting(null);
    }
  };

  const remove = async () => {
    if (!del) return;
    try {
      await deleteAuthProfile(del.id);
      setDel(null);
      load();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">{tt("aa.auth.title", "Auth profiles", "鉴权配置")}</h2>
          <p className="text-xs text-muted-foreground">{tt("aa.auth.subtitle", "Cases say auth: <name>; the engine logs in, caches and refreshes tokens.", "用例写 auth: 名称，引擎负责登录、缓存与刷新 Token。")}</p>
        </div>
        <Button size="sm" variant="secondary" onClick={() => setEdit(null)}>
          <Plus className="mr-1.5 h-4 w-4" />
          {tt("aa.auth.add", "Add", "新建")}
        </Button>
      </div>
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!profiles ? (
        <Skeleton className="h-24" />
      ) : profiles.length === 0 ? (
        <EmptyState compact icon={<KeyRound className="h-6 w-6" />} title={tt("aa.auth.empty", "No auth profiles", "暂无鉴权配置")} />
      ) : (
        <ul className="divide-y divide-border">
          {profiles.map((p) => (
            <li key={p.id} className="py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-sm font-medium">{p.name}</span>
                <StatusChip tone="neutral">{authKindLabel(tt, p.kind)}</StatusChip>
                {p.is_default && <StatusChip tone="info">{tt("aa.auth.isDefault", "Default", "默认")}</StatusChip>}
                {p.has_secret && <span className="text-xs text-muted-foreground">🔒 {(p.secret_keys ?? []).join(", ")}</span>}
                <span className="ml-auto text-xs text-muted-foreground">{fmtTime(p.updated_at, lang)}</span>
                <Button size="sm" variant="ghost" onClick={() => test(p)} disabled={testing === p.id}>
                  {testing === p.id ? tt("aa.auth.testing", "Testing…", "测试中…") : tt("aa.auth.test", "Test", "测试")}
                </Button>
                <button type="button" aria-label={tt("aa.edit", "Edit", "编辑")} onClick={() => setEdit(p)} className="p-1 text-muted-foreground hover:text-foreground">
                  <Pencil className="h-4 w-4" />
                </button>
                <button type="button" aria-label={tt("aa.delete", "Delete", "删除")} onClick={() => setDel(p)} className="p-1 text-muted-foreground hover:text-destructive">
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              {results[p.id] && (
                <div className={cn("mt-1 flex items-center gap-1 text-xs", results[p.id].ok ? "text-emerald-600" : "text-destructive")}>
                  {results[p.id].ok ? <CheckCircle2 className="h-3.5 w-3.5" /> : <XCircle className="h-3.5 w-3.5" />}
                  {results[p.id].text}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <AuthDialog open={edit !== undefined} envId={envId} profile={edit ?? null} onClose={() => setEdit(undefined)} onSaved={load} />
      <ConfirmDialog
        open={!!del}
        tone="danger"
        title={tt("aa.auth.deleteTitle", "Delete auth profile “{{name}}”?", "删除鉴权配置「{{name}}」？", { name: del?.name ?? "" })}
        confirmLabel={tt("aa.delete", "Delete", "删除")}
        onConfirm={remove}
        onCancel={() => setDel(null)}
      >
        {tt("aa.auth.deleteDesc", "Cases that reference it will fail with an auth error.", "引用它的用例将因鉴权错误而失败。")}
      </ConfirmDialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Production approvals
// ---------------------------------------------------------------------------

export function approvalStatusChip(tt: WaT, a: Approval) {
  const expired = a.status === "approved" && a.expires_at != null && a.expires_at * 1000 < Date.now();
  if (expired || a.status === "expired") return <StatusChip tone="neutral">{tt("aa.appr.expired", "Expired", "已过期")}</StatusChip>;
  if (a.status === "approved") return <StatusChip tone="success">{tt("aa.appr.approved", "Approved", "已批准")}</StatusChip>;
  if (a.status === "rejected") return <StatusChip tone="danger">{tt("aa.appr.rejected", "Rejected", "已拒绝")}</StatusChip>;
  return <StatusChip tone="warning">{tt("aa.appr.pending", "Pending", "待审批")}</StatusChip>;
}

function ApprovalsCard({ envId }: { envId: number }) {
  const { tt, lang } = useWaT();
  const [items, setItems] = useState<Approval[] | null>(null);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [hours, setHours] = useState(2);
  const [methods, setMethods] = useState("POST,PUT,PATCH,DELETE");
  const [error, setError] = useState("");

  const load = useCallback(() => {
    listApprovals(envId)
      .then(setItems)
      .catch((err) => setError(errMsg(err)));
  }, [envId]);
  useEffect(load, [load]);

  const submit = async () => {
    try {
      await requestApproval({
        env_id: envId,
        reason,
        hours,
        methods: methods
          .split(/[,\s]+/)
          .map((m) => m.trim().toUpperCase())
          .filter(Boolean),
      });
      setOpen(false);
      setReason("");
      load();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const decide = async (id: number, ok: boolean) => {
    try {
      await decideApproval(id, ok);
      load();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-amber-600" />
          <h2 className="text-sm font-semibold">{tt("aa.appr.title", "Write approvals", "写操作审批")}</h2>
        </div>
        <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
          {tt("aa.appr.request", "Request approval", "申请审批")}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {tt(
          "aa.appr.desc",
          "This is a production environment: only GET / HEAD / OPTIONS run unless an approved, unexpired approval covers the method or case. Approvers must be admins and cannot approve their own request.",
          "这是生产环境：默认只允许 GET / HEAD / OPTIONS，写操作需在有效期内的审批覆盖对应方法或用例。审批人须为管理员，且不能审批自己的申请。",
        )}
      </p>
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!items ? (
        <Skeleton className="h-16" />
      ) : items.length === 0 ? (
        <div className="text-sm text-muted-foreground">{tt("aa.appr.empty", "No approvals", "暂无审批")}</div>
      ) : (
        <ul className="divide-y divide-border text-sm">
          {items.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center gap-2 py-2">
              {approvalStatusChip(tt, a)}
              <span className="min-w-0 flex-1 truncate">{a.reason || "—"}</span>
              <span className="text-xs text-muted-foreground">
                {a.scope.all ? tt("aa.appr.all", "all writes", "全部写操作") : (a.scope.methods ?? []).join("/")}
                {a.scope.case_ids?.length ? ` · ${a.scope.case_ids.length} cases` : ""}
              </span>
              <span className="text-xs text-muted-foreground">
                {a.requester}
                {a.approver ? ` → ${a.approver}` : ""}
              </span>
              <span className="text-xs text-muted-foreground">
                {a.expires_at ? tt("aa.appr.until", "until {{t}}", "至 {{t}}", { t: fmtTime(a.expires_at, lang) }) : fmtTime(a.created_at, lang)}
              </span>
              {a.status === "pending" && (
                <span className="flex gap-1">
                  <Button size="sm" variant="ghost" onClick={() => decide(a.id, false)}>
                    {tt("aa.appr.reject", "Reject", "拒绝")}
                  </Button>
                  <Button size="sm" onClick={() => decide(a.id, true)}>
                    {tt("aa.appr.approve", "Approve", "批准")}
                  </Button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={tt("aa.appr.request", "Request approval", "申请审批")}
        footer={
          <>
            <Button variant="secondary" onClick={() => setOpen(false)}>
              {tt("aa.cancel", "Cancel", "取消")}
            </Button>
            <Button onClick={submit} disabled={!reason.trim()}>
              {tt("aa.appr.submit", "Submit", "提交")}
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <Field label={tt("aa.appr.reason", "Reason", "理由")}>
            <textarea className={cn(FORM_INPUT_CLASS, "h-20")} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={tt("aa.appr.methods", "Methods", "方法")}>
              <input className={FORM_INPUT_CLASS} value={methods} onChange={(e) => setMethods(e.target.value)} />
            </Field>
            <Field label={tt("aa.appr.hours", "Valid for (hours)", "有效期（小时）")}>
              <input type="number" min={1} max={72} className={FORM_INPUT_CLASS} value={hours} onChange={(e) => setHours(Number(e.target.value))} />
            </Field>
          </div>
        </div>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function EnvsPage() {
  const { tt } = useWaT();
  const { apps, envs, loading } = useApps();
  const [envParam, setEnvParam] = useQueryParam("env", "");
  const [protection, setProtection] = useState("normal");
  const envId = envParam ? Number(envParam) : envs[0]?.id ?? null;
  const env = useMemo(() => envs.find((e) => e.id === envId), [envs, envId]);

  return (
    <ApiShell
      title={tt("aa.envs.title", "Environments & auth", "环境与鉴权")}
      subtitle={tt(
        "aa.envs.subtitle",
        "Applications and environments are shared with web automation; here you add service URLs, variables, auth and safety rules for API testing.",
        "应用与环境与 Web 自动化共用；此处为接口测试补充服务地址、变量、鉴权与安全规则。",
      )}
      actions={
        <Link href="/automation/apps">
          <Button size="sm" variant="secondary">
            <Server className="mr-1.5 h-4 w-4" />
            {tt("aa.envs.manage", "Manage apps & environments", "管理应用与环境")}
          </Button>
        </Link>
      }
    >
      {loading ? (
        <Skeleton className="h-64" />
      ) : envs.length === 0 ? (
        <EmptyState
          icon={<Server className="h-8 w-8" />}
          title={tt("aa.envs.emptyTitle", "No environments yet", "还没有环境")}
          description={tt("aa.envs.emptyDesc", "Create an application and an environment (base URL) first.", "请先创建应用和环境（基础地址）。")}
          action={
            <Link href="/automation/apps">
              <Button>{tt("aa.envs.manage", "Manage apps & environments", "管理应用与环境")}</Button>
            </Link>
          }
        />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
          <Card className="h-fit p-2">
            {apps
              .filter((a) => a.envs.length)
              .map((a) => (
                <div key={a.id} className="mb-1">
                  <div className="px-2 py-1 text-xs font-medium text-muted-foreground">{a.name}</div>
                  {a.envs.map((e) => (
                    <button
                      key={e.id}
                      type="button"
                      onClick={() => setEnvParam(String(e.id))}
                      className={cn("w-full truncate rounded-lg px-2 py-1.5 text-left text-sm", e.id === envId ? "bg-muted font-medium" : "hover:bg-muted/60")}
                    >
                      {e.name}
                      <span className="block truncate text-[11px] text-muted-foreground">{e.base_url}</span>
                    </button>
                  ))}
                </div>
              ))}
          </Card>
          {envId && env ? (
            <div className="min-w-0 space-y-4">
              <div className="flex items-center gap-2">
                <h2 className="text-base font-semibold">
                  {env.appName} · {env.name}
                </h2>
                {protection === "production" && <StatusChip tone="danger">{tt("aa.prot.prodShort", "Production", "生产")}</StatusChip>}
                {protection === "sensitive" && <StatusChip tone="warning">{tt("aa.prot.sensShort", "Sensitive", "敏感")}</StatusChip>}
              </div>
              <EnvConfigCard key={`cfg-${envId}`} envId={envId} onProtection={setProtection} />
              <AuthProfilesCard key={`auth-${envId}`} envId={envId} />
              {protection === "production" && <ApprovalsCard key={`appr-${envId}`} envId={envId} />}
            </div>
          ) : (
            <InlineAlert tone="warning">{tt("aa.envs.notFound", "Environment not found", "环境不存在")}</InlineAlert>
          )}
        </div>
      )}
    </ApiShell>
  );
}

