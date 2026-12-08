"use client";

/**
 * Device session (设备会话): drive one app on a helper-attached phone step by step from
 * the web — look, tap, type, assert. Successful steps become a Maestro flow.
 * When the session was opened by the chat expert (``info.via === "agent"``) the page only
 * watches: it asks the platform every 2 s (never the device) and shows each new step.
 * Port of zhice ``DevicePanel.vue`` (2.20).
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { Loader2, Monitor, Smartphone } from "lucide-react";

import { Button, InlineAlert, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AppShell, Card, DeviceStateChip, Empty, copyText, fmtAt, useLoad, useToast, useWaT, type WaT, Pick } from "./shared";

type Json = api.Json;
const RANGE_APP = "chat.huice.shop";
const VAR = "${NAME}";
const OP_TONE: Record<string, string> = {
  done: "bg-success-surface text-success-foreground",
  failed: "bg-destructive/10 text-destructive",
  rejected: "bg-warning-surface text-warning-foreground",
  sent: "bg-info-surface text-info-foreground",
  queued: "bg-muted text-muted-foreground",
  canceled: "bg-muted text-muted-foreground",
};

const shortId = (rid?: string) => (rid || "").split(":id/").pop() || "";
function bounds(e: Json): number[] | null {
  const m = /\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]/.exec(e?.b || "");
  return m ? m.slice(1).map(Number) : null;
}

export default function SessionPage() {
  const { tt, lang } = useWaT();
  const sp = useSearchParams();
  const router = useRouter();
  const deviceId = sp.get("device") || "";
  const devices = useLoad(() => api.listDevices(), []);
  const recent = useLoad(() => api.listSessions(), []);
  const device = (devices.data || []).find((d: Json) => d.id === deviceId);

  return (
    <AppShell
      title={tt("ap.nav.session", "Device session", "设备会话")}
      subtitle={tt("ap.session.intro", "Open one app on a device and drive it step by step: look, tap, type, assert. The steps you take become a Maestro flow.", "在设备上打开一个应用，一步一步操作它：看画面、点、填、断言。做过的步骤会拼成一份 Maestro 流程脚本。")}
      actions={
        <div className="w-72">
          <Pick
            value={deviceId}
            onChange={(v) => router.replace(`/app-automation/session?device=${v}`)}
            placeholder={tt("ap.session.pickDevice", "Choose a device", "选择设备")}
            options={(devices.data || []).map((d: Json) => ({ value: d.id, label: `${d.label || d.serial} · ${d.node_name}` }))}
          />
        </div>
      }
    >
      {!deviceId ? (
        <div className="space-y-4">
          {(devices.data || []).length === 0 && !devices.loading ? (
            <Empty>
              {tt("ap.session.noDevices", "No devices. Connect a computer with a phone first.", "还没有设备。先接入一台连着手机的电脑。")}{" "}
              <Link href="/app-automation/devices?assist=1" className="text-primary hover:underline">
                {tt("ap.assist.title", "Connect my computer", "接入我的电脑")}
              </Link>
            </Empty>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
              {(devices.data || []).map((d: Json) => (
                <Card key={d.id} className="space-y-2">
                  <div className="flex items-center gap-2">
                    {d.emulator ? <Monitor className="h-4 w-4" /> : <Smartphone className="h-4 w-4" />}
                    <b className="truncate">{d.label || d.serial}</b>
                    <DeviceStateChip state={d.state} />
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {d.node_name} · Android {d.os_version || "?"}
                  </div>
                  {d.session_blocked ? (
                    <div className="text-xs text-amber-600 dark:text-amber-400">{d.session_blocked}</div>
                  ) : (
                    <Button size="sm" onClick={() => router.replace(`/app-automation/session?device=${d.id}`)}>
                      {d.session ? (d.session.via === "agent" ? tt("ap.session.watch", "Watch", "看它操作") : tt("ap.session.resume", "Resume", "继续操作")) : tt("ap.session.open", "Operate", "操作")}
                    </Button>
                  )}
                </Card>
              ))}
            </div>
          )}
          {(recent.data?.items || []).length > 0 && (
            <section className="space-y-2">
              <h2 className="text-sm font-semibold">{tt("ap.session.recent", "Recent sessions", "最近的会话")}</h2>
              <div className="overflow-x-auto rounded-xl border border-border">
                <table className="w-full text-sm">
                  <tbody>
                    {(recent.data?.items || []).map((x: Json) => (
                      <tr key={x.id} className="border-t border-border first:border-t-0">
                        <td className="px-3 py-2 font-mono text-xs">{x.app_id}</td>
                        <td className="px-3 py-2 text-xs">{x.serial}</td>
                        <td className="px-3 py-2 text-xs">{x.status}</td>
                        <td className="px-3 py-2 text-xs">{tt("ap.session.ops", "{{n}} steps", "{{n}} 步", { n: x.op_count })}</td>
                        <td className="px-3 py-2 text-xs">{x.created_by_name}</td>
                        <td className="px-3 py-2 text-xs text-muted-foreground">{fmtAt(x.created_at, lang)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      ) : !device ? (
        devices.loading ? (
          <Loader2 className="h-5 w-5 animate-spin" />
        ) : (
          <InlineAlert tone="warning">{tt("ap.session.noSuchDevice", "That device does not exist (any more).", "这台设备不存在（或已删除）。")}</InlineAlert>
        )
      ) : (
        <DevicePanel key={device.id} device={device} onChanged={() => void devices.reload()} />
      )}
    </AppShell>
  );
}

function DevicePanel({ device, onChanged }: { device: Json; onChanged: () => void }) {
  const { tt } = useWaT();
  const [toast, show] = useToast();
  const [sess, setSess] = useState<Json>(null);
  const [appKind, setAppKind] = useState("range");
  const [pkg, setPkg] = useState("");
  const [projectId, setProjectId] = useState("");
  const [projects, setProjects] = useState<Json[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tab, setTab] = useState<"els" | "log" | "script">("els");
  const [tree, setTree] = useState<Json>(null);
  const [shot, setShot] = useState("");
  const [sel, setSel] = useState<Json>(null);
  const [text, setText] = useState("");
  const [clearFirst, setClearFirst] = useState(false);
  const [filter, setFilter] = useState("");
  const [lastTrip, setLastTrip] = useState(0);
  const img = useRef<HTMLImageElement | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const alive = useRef(true);
  const seenSeq = useRef(0);
  const seenOps = useRef(-1);
  const sessRef = useRef<Json>(null);
  sessRef.current = sess;
  const busyRef = useRef(false);

  const live = sess?.status === "ready";
  const watching = live && sess?.info?.via === "agent";
  const log: Json[] = sess?.ops || [];
  const script: string = sess?.script || "";

  const els = useMemo(() => {
    const out: Json[] = [];
    const walk = (n: Json) => {
      if (!n || typeof n !== "object") return;
      if ((n.txt || n.rid || n.a11y || n.hint) && bounds(n)) out.push(n);
      (n.c || n.elements || []).forEach(walk);
    };
    walk(tree);
    return out;
  }, [tree]);
  const shownEls = useMemo(() => {
    const k = filter.trim().toLowerCase();
    return k ? els.filter((e) => `${e.txt || ""} ${e.rid || ""} ${e.a11y || ""} ${e.hint || ""}`.toLowerCase().includes(k)) : els;
  }, [els, filter]);
  const size = useMemo(() => {
    let w = 0,
      h = 0;
    const walk = (n: Json) => {
      if (!n || typeof n !== "object") return;
      const b = bounds(n);
      if (b) {
        w = Math.max(w, b[2]);
        h = Math.max(h, b[3]);
      }
      (n.c || n.elements || []).forEach(walk);
    };
    walk(tree);
    const m = /(\d+)x(\d+)/.exec(device?.screen || sess?.device?.screen || "");
    return m ? [Math.max(w, +m[1]), Math.max(h, +m[2])] : [w || 1080, h || 2400];
  }, [tree, device, sess]);
  const box = useMemo(() => {
    const b = bounds(sel);
    if (!b) return null;
    const [w, h] = size;
    return { left: `${(b[0] / w) * 100}%`, top: `${(b[1] / h) * 100}%`, width: `${((b[2] - b[0]) / w) * 100}%`, height: `${((b[3] - b[1]) / h) * 100}%` };
  }, [sel, size]);

  const how = useCallback(
    (e: Json): { kind: "id" | "text" | "point"; label: string; body: Json } => {
      const id = shortId(e.rid);
      if (id && els.filter((x) => shortId(x.rid) === id).length === 1) return { kind: "id", label: id, body: { id } };
      if (e.txt && els.filter((x) => x.txt === e.txt).length === 1) return { kind: "text", label: e.txt, body: { text: e.txt } };
      const b = bounds(e) || [0, 0, 0, 0];
      return { kind: "point", label: "", body: { point: [Math.round((b[0] + b[2]) / 2), Math.round((b[1] + b[3]) / 2)] } };
    },
    [els],
  );

  function pick(ev: MouseEvent<HTMLImageElement>) {
    const el = img.current;
    if (!el) return;
    const [w, h] = size;
    const rect = el.getBoundingClientRect();
    const x = ((ev.clientX - rect.left) / rect.width) * w,
      y = ((ev.clientY - rect.top) / rect.height) * h;
    let best: Json = null,
      area = Infinity;
    for (const e of els) {
      const b = bounds(e)!;
      const a = (b[2] - b[0]) * (b[3] - b[1]);
      if (x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3] && a > 0 && a < area) {
        best = e;
        area = a;
      }
    }
    setSel(best);
  }

  const showScreen = useCallback(async (seq: number) => {
    try {
      const blob = await api.sessionScreen(sessRef.current.id, seq);
      setShot((old) => {
        if (old) URL.revokeObjectURL(old);
        return URL.createObjectURL(blob);
      });
    } catch {
      /* keep the last picture */
    }
  }, []);
  const refreshSession = useCallback(async () => {
    const d = await api.getSession(sessRef.current.id);
    sessRef.current = d;
    setSess(d);
    return d;
  }, []);
  const laterScreen = useCallback(async () => {
    for (let i = 0; i < 16 && alive.current && sessRef.current; i++) {
      const seq = sessRef.current.screen?.seq || 0;
      if (seq && seq !== seenSeq.current) {
        seenSeq.current = seq;
        await showScreen(seq);
        return;
      }
      await new Promise((r) => setTimeout(r, 500));
      try {
        await refreshSession();
      } catch {
        return;
      }
    }
  }, [refreshSession, showScreen]);

  const brief = useCallback(
    (o: Json) => {
      const a = o.args || {};
      if (o.op === "flow") {
        const name = String(a.path || "").split("/").pop()!.replace(/\.ya?ml$/, "");
        if (!name || name === "_adhoc") return tt("ap.session.flowAdhoc", "Exploring ({{n}} commands)", "探索（{{n}} 条命令）", { n: a.commands || 1 });
        const n = a.commands || "?";
        if (!Array.isArray(a.slice)) return tt("ap.session.flowWhole", "{{name}} (whole flow, {{n}} commands)", "{{name}}（整条，{{n}} 条命令）", { name, n });
        return a.slice[1] - a.slice[0] > 1
          ? tt("ap.session.flowPart", "{{name}} · locating the failure: commands {{a}} – {{b}} of {{n}}", "{{name}} · 找失败的命令：第 {{a}} – {{b}} 条（共 {{n}} 条）", { name, a: a.slice[0] + 1, b: a.slice[1], n })
          : tt("ap.session.flowStep", "{{name}} · locating the failure: command {{i}} of {{n}}", "{{name}} · 找失败的命令：第 {{i}} 条（共 {{n}} 条）", { name, i: a.slice[1], n });
      }
      const tgt = a.target || a;
      return [tgt.id, tgt.text, a.point ? `(${a.point})` : "", o.op === "input" ? `「${a.text}」` : "", a.key, a.direction].filter(Boolean).join(" ");
    },
    [tt],
  );

  const run = useCallback(
    async (body: Json) => {
      const s = sessRef.current;
      if (busyRef.current || s?.status !== "ready" || s?.info?.via === "agent") return;
      busyRef.current = true;
      setBusy(true);
      setNotice("");
      try {
        const o = await api.sessionOp(s.id, { ...body, shot: "after" });
        setLastTrip(o.round_trip_ms || 0);
        const res = o.result || {};
        if (res.tree) {
          setTree(res.tree);
          setSel(null);
        }
        if (res.screen?.seq) {
          seenSeq.current = res.screen.seq;
          await showScreen(res.screen.seq);
        } else if (o.status !== "rejected" && !res.left_app) {
          await refreshSession();
          void laterScreen();
        }
        if (res.left_app) {
          setNotice(tt("ap.session.left", "After this step {{app}} is in front; you left the app under test. Press Back or Launch app to return.", "这一步之后前台变成了 {{app}}，已经不在被测应用里。按「返回」或「启动应用」回去。", { app: res.foreground || "?" }));
          setTree(null);
          setSel(null);
        } else if (o.status === "rejected" || o.status === "failed") setNotice(res.error || tt("ap.common.failed", "Failed", "操作失败"));
        await refreshSession();
      } catch (e) {
        setNotice(api.errText(e));
        try {
          await refreshSession();
        } catch {
          /* next op retries */
        }
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [laterScreen, refreshSession, showScreen, tt],
  );

  const watchAgent = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      if (!alive.current || !sessRef.current) return;
      try {
        const d = await refreshSession();
        const seq = d.screen?.seq || 0;
        if (seq && seq !== seenSeq.current) {
          seenSeq.current = seq;
          await showScreen(seq);
        }
        const last = (d.ops || [])[(d.ops || []).length - 1];
        if (last && d.op_count !== seenOps.current && !["queued", "sent"].includes(last.status)) {
          seenOps.current = d.op_count;
          const res = ((await api.getSessionOp(d.id, last.id)) || {}).result || {};
          if (res.tree) {
            setTree(res.tree);
            setSel(null);
          }
          setNotice(res.left_app ? tt("ap.session.left", "After this step {{app}} is in front; you left the app under test. Press Back or Launch app to return.", "这一步之后前台变成了 {{app}}，已经不在被测应用里。按「返回」或「启动应用」回去。", { app: res.foreground || "?" }) : "");
        }
      } catch {
        /* next round */
      }
      const s = sessRef.current;
      if (s?.status === "ready" && s?.info?.via === "agent") watchAgent();
      else {
        setTab(s?.script ? "script" : "log");
        onChanged();
      }
    }, 2000);
  }, [onChanged, refreshSession, showScreen, tt]);

  const watchStart = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      if (!alive.current || !sessRef.current) return;
      try {
        await refreshSession();
      } catch {
        /* next round */
      }
      const s = sessRef.current;
      if (s.status === "starting") return watchStart();
      if (s.status === "ready" && s.info?.via === "agent") return watchAgent();
      if (s.status === "ready") void run({ op: "launch" });
      else onChanged();
    }, 1200);
  }, [onChanged, refreshSession, run, watchAgent]);

  // mount: projects for secrets, and resume a session already open on this device
  useEffect(() => {
    alive.current = true;
    api
      .listProjects({ page_size: 100 })
      .then((r) => setProjects(r.items || []))
      .catch(() => setProjects([]));
    const cur = device?.session;
    if (cur?.id) {
      sessRef.current = { id: cur.id };
      refreshSession()
        .then((s) => {
          if (s.status === "starting") watchStart();
          else if (s.status === "ready" && s.info?.via === "agent") {
            setTab("log");
            watchAgent();
          } else if (s.status === "ready") void run({ op: "inspect" });
        })
        .catch((e) => {
          sessRef.current = null;
          setSess(null);
          setError(api.errText(e));
        });
    }
    return () => {
      alive.current = false;
      if (timer.current) clearTimeout(timer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => () => void (shot && URL.revokeObjectURL(shot)), [shot]);

  async function start() {
    const app = appKind === "range" ? RANGE_APP : pkg.trim();
    setError("");
    setBusy(true);
    try {
      const s = await api.createSession({ device_id: device.id, app_id: app, project_id: projectId || "" });
      sessRef.current = s;
      setSess(s);
      onChanged();
      watchStart();
    } catch (e) {
      setError(api.errText(e));
    } finally {
      setBusy(false);
    }
  }
  async function close() {
    if (!sessRef.current) return;
    try {
      const s = await api.closeSession(sessRef.current.id);
      sessRef.current = s;
      setSess(s);
      setTab(s.script ? "script" : "log");
    } catch (e) {
      show(api.errText(e), "danger");
    }
    onChanged();
  }
  function reset() {
    seenSeq.current = 0;
    seenOps.current = -1;
    sessRef.current = null;
    setSess(null);
    setTree(null);
    setSel(null);
    setNotice("");
    setError("");
    setShot("");
  }
  const tap = (mode = "") => sel && void run({ op: "tap", ...how(sel).body, ...(mode ? { how: mode } : {}) });
  const assertSel = () => sel && void run({ op: "assert", ...(sel.txt ? { text: sel.txt } : how(sel).body) });
  function type() {
    if (!text) return;
    const h = sel ? how(sel) : null;
    void run({ op: "input", text, clear: clearFirst, ...(h && h.kind !== "point" ? { target: h.body } : {}) }).then(() => setText(""));
  }

  const title = tt("ap.session.title", "Operate device: {{name}}", "操作设备：{{name}}", { name: device?.label || "" });

  if (!sess)
    return (
      <Card className="max-w-2xl space-y-4">
        {toast}
        <h2 className="font-semibold">{title}</h2>
        <InlineAlert tone="info">{tt("ap.session.scope", "This session can only touch the app you choose. When another app is in front, the helper does not read, capture or operate it.", "这次会话只能操作你选的这一个应用。前台换成别的应用时，助手不读它的界面、不截图、不操作。")}</InlineAlert>
        {device.session_blocked && <InlineAlert tone="warning">{device.session_blocked}</InlineAlert>}
        <div className="space-y-2 text-sm">
          <div className="text-xs font-medium">{tt("ap.session.app", "App to operate", "要操作的应用")}</div>
          <label className="flex items-center gap-2">
            <input type="radio" checked={appKind === "range"} onChange={() => setAppKind("range")} />
            {tt("ap.session.appRange", "Danwen Shop (practice app, installed automatically)", "但问商城（练习用的靶场应用，助手会自动装好）")}
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" checked={appKind === "other"} onChange={() => setAppKind("other")} />
            {tt("ap.session.appOther", "Another app", "别的应用")}
          </label>
          {appKind === "other" && <input className={cn(FORM_INPUT_CLASS, "max-w-md")} maxLength={150} placeholder={tt("ap.session.pkgPh", "e.g. com.example.app", "例如 com.example.app")} value={pkg} onChange={(e) => setPkg(e.target.value)} data-testid="dp-pkg" />}
        </div>
        <div className="space-y-1 text-sm">
          <div className="text-xs font-medium">{tt("ap.session.project", "Use secrets from a project (optional)", "用哪个项目的密钥（可选）")}</div>
          <div className="max-w-md">
            <Pick value={projectId} onChange={setProjectId} options={[{ value: "", label: tt("ap.session.noProject", "None", "不用") }, ...projects.map((p) => ({ value: p.id, label: p.name }))]} />
          </div>
          <div className="text-xs text-muted-foreground">{tt("ap.session.projectHint", "Then you can type {{v}}; your computer fills in the value from “Environments & secrets”. Pages and records only show {{v}}.", "选了以后，输入文字时可以写 {{v}}，由你的电脑把「环境与密钥」里的值填进去；页面和记录里只出现 {{v}}。", { v: VAR })}</div>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        <Button disabled={busy || (appKind === "other" && !pkg.trim())} onClick={() => void start()} data-testid="dp-start">
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          {tt("ap.session.start", "Start", "开始")}
        </Button>
      </Card>
    );

  if (sess.status === "starting")
    return (
      <Card className="max-w-2xl space-y-2">
        <div className="flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" />
          <b>{tt("ap.session.starting", "Starting…", "正在启动…")}</b>
        </div>
        {sess.info?.step && <div className="text-sm text-muted-foreground">{tt("ap.session.step", "Helper: {{s}}", "助手正在：{{s}}", { s: sess.info.step })}</div>}
        <div className="text-xs text-muted-foreground">{tt("ap.session.startingHint", "The first time, the Maestro driver is installed on the device; this can take a minute or two.", "第一次要在设备上装好 Maestro 的驱动，可能要一两分钟。")}</div>
        <Button size="sm" variant="secondary" onClick={() => void close()}>
          {tt("ap.session.close", "End session", "结束会话")}
        </Button>
      </Card>
    );

  return (
    <div className="flex flex-col gap-4 lg:flex-row" data-testid="device-panel">
      {toast}
      <div className="shrink-0 lg:w-[340px]">
        <div className={cn("relative overflow-hidden rounded-xl border border-border bg-black/90", busy && "opacity-70")}>
          {shot ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img ref={img} src={shot} alt="" draggable={false} className="block w-full cursor-crosshair select-none" onClick={pick} data-testid="dp-screen" />
          ) : (
            <div className="flex aspect-[9/19] items-center justify-center text-xs text-white/60">{tt("ap.session.noScreen", "No picture yet", "还没有画面")}</div>
          )}
          {shot && box && <div className="pointer-events-none absolute border-2 border-red-500 bg-red-500/10" style={box} />}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">{live && !watching ? tt("ap.session.clickHint", "Click a control on the picture to select it", "点画面上的控件来选中它") : ""}</div>
      </div>
      <div className="min-w-0 flex-1 space-y-3">
        <h2 className="font-semibold">{title}</h2>
        {!live ? (
          <InlineAlert
            tone={sess.status === "failed" ? "danger" : "info"}
            data-testid="dp-ended"
            action={
              <Button size="sm" variant="ghost" onClick={reset}>
                {tt("ap.session.again", "Start again", "重新开始")}
              </Button>
            }
          >
            {(sess.status === "failed" ? tt("ap.session.failed", "Session interrupted", "会话中断了") : tt("ap.session.closed", "Session ended", "会话已结束")) + (sess.error || sess.close_reason ? "：" + (sess.error || sess.close_reason) : "")}
          </InlineAlert>
        ) : watching ? (
          <InlineAlert
            tone="info"
            data-testid="dp-watching"
            action={
              <Button size="sm" variant="danger" onClick={() => void close()} data-testid="dp-close">
                {tt("ap.session.close", "End session", "结束会话")}
              </Button>
            }
          >
            {tt("ap.session.watching", "An expert in a conversation is operating this device. Each step shows up here (the picture lags a second or two). You can end the session at any time.", "对话里的专家正在操作这台设备，这里实时显示它做的每一步（画面比它慢一两秒）。你可以随时结束会话；会话结束后才能在这里自己操作。")}
          </InlineAlert>
        ) : (
          <>
            <div className="flex flex-wrap gap-1.5">
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "launch" })} data-testid="dp-launch">
                {tt("ap.session.launch", "Launch app", "启动应用")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "launch", clear: true })}>
                {tt("ap.session.relaunch", "Clear data & relaunch", "清数据并重启")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "key", key: "back" })}>
                {tt("ap.session.back", "Back", "返回")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "key", key: "enter" })}>
                {tt("ap.session.enter", "Enter", "回车")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "key", key: "hide_keyboard" })}>
                {tt("ap.session.hideKb", "Hide keyboard", "收起键盘")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "swipe", direction: "up" })}>
                {tt("ap.session.up", "Swipe up", "上滑")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "swipe", direction: "down" })}>
                {tt("ap.session.down", "Swipe down", "下滑")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void run({ op: "inspect", auto: false })} data-testid="dp-refresh">
                {busy && <Loader2 className="h-3 w-3 animate-spin" />}
                {tt("ap.session.refresh", "Refresh", "刷新画面")}
              </Button>
              <Button size="sm" variant="danger" onClick={() => void close()} data-testid="dp-close">
                {tt("ap.session.close", "End session", "结束会话")}
              </Button>
            </div>
            {notice && <InlineAlert tone="warning" data-testid="dp-notice">{notice}</InlineAlert>}
            <div className="space-y-2 rounded-lg border border-border p-3" data-testid="dp-selected">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <b>{tt("ap.session.selected", "Selected control", "选中的控件")}</b>
                {sel ? (
                  <span>
                    {sel.txt || sel.a11y || sel.hint || shortId(sel.rid) || sel.cls}
                    <span className="text-muted-foreground">
                      {" · "}
                      {byLabel(tt, how(sel).kind)}
                      {how(sel).kind !== "point" ? `：${how(sel).label}` : ""}
                    </span>
                  </span>
                ) : (
                  <span className="text-muted-foreground">{tt("ap.session.none", "Nothing selected", "没有选中控件")}</span>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <Button size="sm" disabled={busy || !sel} onClick={() => tap()} data-testid="dp-tap">
                  {tt("ap.session.tap", "Tap", "点击")}
                </Button>
                <Button size="sm" variant="secondary" disabled={busy || !sel} onClick={() => tap("long")}>
                  {tt("ap.session.longTap", "Long press", "长按")}
                </Button>
                <Button size="sm" variant="secondary" disabled={busy || !sel || (!sel?.txt && how(sel).kind === "point")} onClick={assertSel} data-testid="dp-assert">
                  {tt("ap.session.assert", "Assert visible", "断言它可见")}
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className={cn(FORM_INPUT_CLASS, "max-w-sm")}
                  maxLength={500}
                  placeholder={tt("ap.session.inputPh", "Text, or {{v}}", "文字，或 {{v}}", { v: VAR })}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && type()}
                  data-testid="dp-text"
                />
                <label className="flex items-center gap-1 text-xs">
                  <input type="checkbox" checked={clearFirst} onChange={(e) => setClearFirst(e.target.checked)} />
                  {tt("ap.session.clear", "Clear first", "先清空")}
                </label>
                <Button size="sm" variant="secondary" disabled={busy || !text} onClick={type} data-testid="dp-type">
                  {sel && how(sel).kind !== "point" ? tt("ap.session.inputTo", "Into the selected control", "填到选中的控件") : tt("ap.session.inputHere", "Into the focused field", "填到当前焦点")}
                </Button>
              </div>
            </div>
          </>
        )}

        <div className="flex gap-1 border-b border-border text-sm">
          {(["els", "log", "script"] as const).map((k) => (
            <button key={k} type="button" onClick={() => setTab(k)} className={cn("-mb-px border-b-2 px-3 py-1.5", tab === k ? "border-primary font-medium" : "border-transparent text-muted-foreground")}>
              {k === "els" ? tt("ap.session.tabEls", "Controls", "界面上的控件") + (els.length ? ` (${els.length})` : "") : k === "log" ? tt("ap.session.tabLog", "History", "操作记录") + (log.length ? ` (${log.length})` : "") : tt("ap.session.tabScript", "Flow script", "流程脚本")}
            </button>
          ))}
        </div>
        {tab === "els" && (
          <div className="space-y-2">
            <input className={cn(FORM_INPUT_CLASS, "max-w-sm")} placeholder={tt("ap.session.filter", "Filter by text or id", "筛选文字或标识")} value={filter} onChange={(e) => setFilter(e.target.value)} />
            <div className="max-h-80 overflow-y-auto rounded-md border border-border" data-testid="dp-els">
              {shownEls.map((e, i) => (
                <div key={i} onClick={() => setSel(e)} className={cn("flex cursor-pointer items-center justify-between gap-2 border-b border-border px-2 py-1 text-sm last:border-b-0 hover:bg-muted", e === sel && "bg-primary/10")}>
                  <span className="truncate">{e.txt || e.a11y || e.hint || "—"}</span>
                  <span className="shrink-0 font-mono text-xs text-muted-foreground">{shortId(e.rid)}</span>
                </div>
              ))}
              {!shownEls.length && <div className="p-2 text-xs text-muted-foreground">{tt("ap.session.noEls", "No controls were read on this screen", "这一屏没有读到控件")}</div>}
            </div>
          </div>
        )}
        {tab === "log" && (
          <div className="max-h-96 space-y-1 overflow-y-auto" data-testid="dp-log">
            {[...log].reverse().map((o) => (
              <div key={o.id} className="rounded-md border border-border px-2 py-1 text-sm" data-status={o.status}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className={cn("rounded px-1.5 py-0.5 text-[11px]", OP_TONE[o.status] || "bg-muted")}>{opStatus(tt, o.status)}</span>
                  <span>
                    #{o.seq} {o.op}
                  </span>
                  <span className="truncate text-xs text-muted-foreground">{brief(o)}</span>
                  {o.ms ? <span className="ml-auto text-xs text-muted-foreground">{o.ms} ms</span> : null}
                </div>
                {o.result?.error && <div className="mt-1 text-xs text-destructive">{o.result.error}</div>}
              </div>
            ))}
          </div>
        )}
        {tab === "script" && (
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              {tt("ap.session.scriptHint", "Successful steps in order, as a Maestro flow. Failed and blocked steps are left out.", "成功的步骤按顺序拼成的 Maestro 流程。失败的、被拦下的步骤不在里面。")}
              {script && (
                <Button size="sm" variant="ghost" onClick={async () => (await copyText(script)) && show(tt("ap.common.copied", "Copied", "已复制"), "success")}>
                  {tt("ap.common.copy", "Copy", "复制")}
                </Button>
              )}
            </div>
            {script ? (
              <pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 font-mono text-xs" data-testid="dp-script">
                {script}
              </pre>
            ) : (
              <div className="text-xs text-muted-foreground">{tt("ap.session.noScript", "No successful steps yet", "还没有成功的操作步骤")}</div>
            )}
          </div>
        )}
        {live && (
          <div className="text-xs text-muted-foreground">
            {tt("ap.session.idle", "Ends automatically after {{n}} minutes without activity", "{{n}} 分钟不操作会自动结束", { n: Math.round((sess.idle_seconds || 300) / 60) })}
            {lastTrip ? ` · ${tt("ap.session.total", "round trip {{n}} ms", "往返 {{n}} 毫秒", { n: lastTrip })}` : ""}
          </div>
        )}
      </div>
    </div>
  );
}

function byLabel(tt: WaT, kind: string) {
  return kind === "id" ? tt("ap.session.byId", "by id", "按标识") : kind === "text" ? tt("ap.session.byText", "by text", "按文字") : tt("ap.session.byPoint", "by coordinates (avoid in scripts)", "按坐标（不建议写进脚本）");
}
function opStatus(tt: WaT, s: string) {
  switch (s) {
    case "done":
      return tt("ap.session.stDone", "OK", "成功");
    case "failed":
      return tt("ap.session.stFailed", "Failed", "失败");
    case "rejected":
      return tt("ap.session.stRejected", "Blocked", "被拦下");
    case "sent":
      return tt("ap.session.stSent", "Running", "执行中");
    case "queued":
      return tt("ap.session.stQueued", "Queued", "排队");
    default:
      return tt("ap.session.stCanceled", "Canceled", "已取消");
  }
}
