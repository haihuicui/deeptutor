"use client";

/**
 * 「接入我的电脑」 wizard: install the helper → confirm → environment & phones → sample run.
 * With ``nodeId`` it opens straight at step 3, as the status page of a connected computer.
 * Port of zhice ``PairWizard.vue`` (2.18 – 2.31).
 */
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, Copy, Download, Link2, Loader2, Monitor, PlayCircle, Smartphone, TriangleAlert, XCircle, BarChart3 } from "lucide-react";

import { Button, Dialog, InlineAlert, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { copyText, DeviceStateChip, useToast, useWaT, Pick } from "./shared";

type Json = api.Json;
const STEPS = ["install", "confirm", "env", "sample"] as const;
const TOOL_MB: Record<string, number> = { java: 45, adb: 8, maestro: 350 };
const PROBE_ROWS = ["adb_dump", "mcp_inspect", "adb_screenshot", "mcp_screenshot", "adb_tap", "mcp_tap_via_flow", "mcp_tap_on", "cli_flow3", "mcp_flow3"];
const ZH_METHODS = ["maestro_inputText", "mcp_inputText", "maestro_copy_paste", "adb_input_text"];
const ACTIVE = ["queued", "sent", "running"];

const ver = (v: string) => (String(v || "").match(/\d+/g) || []).slice(0, 3).map(Number);
function older(a: string, b: string) {
  const x = ver(a),
    y = ver(b);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0);
  return false;
}

export function PairWizard({ open, nodeId, onClose, onChanged }: { open: boolean; nodeId?: string; onClose: () => void; onChanged?: () => void }) {
  const { tt } = useWaT();
  const [toast, show] = useToast();
  const [step, setStep] = useState<(typeof STEPS)[number]>("install");
  const [os, setOs] = useState("windows");
  const [pairing, setPairing] = useState<Json>(null);
  const [dead, setDead] = useState(false);
  const [deadText, setDeadText] = useState("");
  const [showCmd, setShowCmd] = useState(false);
  const [busy, setBusy] = useState(false);
  const [nodeName, setNodeName] = useState("");
  const [reuse, setReuse] = useState(true);
  const [nid, setNid] = useState(nodeId || "");
  const [view, setView] = useState<Json>(null);
  const [run, setRun] = useState<Json>(null);
  const [deviceId, setDeviceId] = useState("");
  const [logText, setLogText] = useState("");
  const [pending, setPending] = useState<Record<string, string>>({});
  const [busyProbe, setBusyProbe] = useState(false);
  const ticking = useRef(false);
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;
  const st = useRef({ step, pairing, dead, nid, view, run, pending, busy });
  st.current = { step, pairing, dead, nid, view, run, pending, busy };

  const fail = useCallback((e: unknown) => show(api.errText(e, tt("ap.common.failed", "Failed", "操作失败")), "danger"), [show, tt]);

  const toConfirm = useCallback((p: Json) => {
    setPairing((old: Json) => ({ ...(old || {}), ...p }));
    setNodeName(p.machine?.prev_name || p.machine?.host || "");
    setReuse(true);
    setStep("confirm");
  }, []);
  const joined = useCallback(
    (p: Json) => {
      if ((p.status !== "approved" && p.status !== "done") || !p.node_id) return false;
      setNid(p.node_id);
      setStep("env");
      changedRef.current?.();
      return true;
    },
    [],
  );

  const tick = useCallback(async () => {
    if (ticking.current) return;
    ticking.current = true;
    const s = st.current;
    try {
      if (s.step === "install" && s.pairing && !s.dead) {
        const p = await api.getPairing(s.pairing.id);
        if (p.status === "claimed") toConfirm(p);
        else if (p.claimed) toConfirm(p.claimed);
        else if (joined(p)) {
          /* same computer re-joined */
        } else if (p.status !== "pending") setDead(true);
      } else if (s.step === "confirm" && s.pairing) {
        const p = await api.getPairing(s.pairing.id);
        if (!s.busy && joined(p)) {
          /* confirmed elsewhere */
        } else if (!["claimed", "approved", "done"].includes(p.status)) {
          setStep("install");
          setDead(true);
        }
      } else if ((s.step === "env" || s.step === "sample") && s.nid) {
        const v = await api.nodeAssist(s.nid);
        if (nodeId || v.node.online || s.view) setView(v);
        const left = { ...s.pending };
        let changed = false;
        for (const [type, id] of Object.entries(s.pending)) {
          const a = (v.actions || []).find((x: Json) => x.id === id);
          if (!a || a.status === "done" || a.status === "failed") {
            delete left[type];
            changed = true;
            if (a && type === "logs") setLogText(a.result?.text || a.result?.error || "");
            else if (a?.status === "failed" && type !== "prepare" && type !== "probe") show(a.result?.error || tt("ap.common.failed", "Failed", "操作失败"), "danger");
          }
        }
        if (changed) setPending(left);
        if (s.run && (s.run.status === "queued" || s.run.status === "running")) setRun(await api.getRun(s.run.id));
      }
    } catch {
      /* poll failed: next round */
    } finally {
      ticking.current = false;
    }
  }, [joined, nodeId, show, toConfirm, tt]);

  const start = useCallback(async () => {
    setStep(nodeId ? "env" : "install");
    setPairing(null);
    setDead(false);
    setDeadText("");
    setShowCmd(false);
    setBusy(false);
    setNid(nodeId || "");
    setView(null);
    setRun(null);
    setDeviceId("");
    setLogText("");
    setPending({});
    if (!nodeId) {
      try {
        const p = await api.newPairing({ space_name: "DeepTutor" });
        setPairing(p);
        if (p.status === "claimed") toConfirm(p);
      } catch (e) {
        setDead(true);
        setDeadText(api.errText(e));
      }
    }
  }, [nodeId, toConfirm]);

  const tickRef = useRef(tick);
  tickRef.current = tick;
  const startRef = useRef(start);
  startRef.current = start;
  useEffect(() => {
    if (!open) return;
    const ua = navigator.userAgent || "";
    setOs(/Windows/i.test(ua) ? "windows" : /Mac/i.test(ua) ? "mac" : "linux");
    void startRef.current();
    const timer = setInterval(() => void tickRef.current(), 2000);
    return () => clearInterval(timer);
  }, [open, nodeId]);
  useEffect(() => {
    if (open && nid && (step === "env" || step === "sample")) void tickRef.current();
  }, [open, nid, step]);

  const code: string = pairing?.code || "";
  const hasInstaller = !!pairing?.installer?.windows;
  const linkUrl = `deeptutor-node://pair/${code}`;
  const installerUrl = pairing?.installer?.windows || "";
  const unixCmd = pairing?.command?.unix || "";
  const winCmd = pairing?.command?.windows || "";
  const apiBase = installerUrl ? installerUrl.split("/v1/")[0] : unixCmd.match(/"(https?:\/\/[^"]+?)\/v1\//)?.[1] || "";
  const winPyCmd = `curl.exe -fsSL ${apiBase}/v1/node/script -o deeptutor_node.py; python deeptutor_node.py setup --code ${code} --api ${apiBase}`;

  const doctor = view?.doctor || {};
  const checks: Json[] = doctor.checks || [];
  const missing = checks.filter((c) => ["java", "adb", "maestro"].includes(c.id) && c.status === "fail");
  const missingMb = missing.reduce((n, c) => n + (TOOL_MB[c.id] || 0), 0);
  const guides: string[] = (doctor.next_steps || []).filter((x: Json) => x.kind === "guide" && x.for !== "tools" && x.for !== "platform").map((x: Json) => x.text);
  const prepare = (view?.actions || []).find((a: Json) => a.type === "prepare");
  const prepareActive = ACTIVE.includes(prepare?.status);
  const ready: Json[] = (view?.devices || []).filter((d: Json) => d.state === "online" && d.enabled);
  const canSample = !!view?.node.online && ready.length > 0 && !missing.length;
  const onlyMobile = (view?.node.accept_kinds || []).join() === "mobile";
  const sampleOk = run?.totals?.total === 3 && run.totals.passed === 2 && run.totals.failed === 1;
  const doing = (type: string) => !!pending[type];
  const probe = (view?.actions || []).find((a: Json) => a.type === "probe");
  const probeActive = ACTIVE.includes(probe?.status);
  const probeRep = probe?.result?.probe;
  const needUpdate = view ? older(view.node.info?.version || "", "1.4.0") : false;
  const canProbe = !!view?.node.online && ready.length > 0 && !checks.some((c) => c.id === "adb" && c.status === "fail");
  const probeRows = useMemo(
    () =>
      PROBE_ROWS.filter((k) => probeRep?.timing?.[k]).map((k) => {
        const x = probeRep.timing[k];
        return { key: k, n: x.n || 0, ok: x.ok || 0, error: x.error || "", median: x.ok ? `${x.median_ms} ms` : "-", range: x.ok ? `${x.min_ms} – ${x.max_ms} ms` : String(x.error || "-").slice(0, 60) };
      }),
    [probeRep],
  );
  const zhMethods = ZH_METHODS.filter((k) => probeRep?.chinese?.methods?.[k]).map((k) => ({ key: k, ok: !!probeRep.chinese.methods[k].ok, got: String(probeRep.chinese.methods[k].got ?? probeRep.chinese.methods[k].error ?? "") }));
  const stepIndex = step === "env" && run ? 3 : STEPS.indexOf(step);

  async function act(type: string, extra: Json = {}) {
    try {
      const a = await api.nodeAction(nid, { type, ...extra });
      setPending((p) => ({ ...p, [type]: a.id }));
      if (type === "logs") setLogText("");
      void tick();
    } catch (e) {
      fail(e);
    }
  }
  async function runProbe() {
    setBusyProbe(true);
    const d = ready.find((x) => x.id === deviceId) || ready[0];
    await act("probe", { serial: d?.serial || "" });
    setBusyProbe(false);
  }
  async function approve() {
    setBusy(true);
    try {
      const d = await api.approvePairing(pairing.id, { name: nodeName.trim(), reuse });
      setNid(d.node.id);
      setStep("env");
      changedRef.current?.();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function reject() {
    try {
      await api.rejectPairing(pairing.id);
      show(tt("ap.assist.rejected", "Rejected. That computer will not be connected.", "已拒绝。那台电脑不会被接入。"));
      onClose();
    } catch (e) {
      fail(e);
    }
  }
  async function save(body: Json) {
    try {
      await api.updateNode(nid, body);
      show(tt("ap.common.saved", "Saved", "已保存"), "success");
      changedRef.current?.();
      void tick();
    } catch (e) {
      fail(e);
    }
  }
  async function sample() {
    setBusy(true);
    try {
      const id = deviceId && ready.some((d) => d.id === deviceId) ? deviceId : ready[0]?.id;
      setRun(await api.sampleRun(id));
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }
  async function copy(text: string) {
    if (await copyText(text)) show(tt("ap.common.copied", "Copied", "已复制"), "success");
  }

  const title = nodeId ? view?.node?.name || tt("ap.assist.status", "Status", "状态") : tt("ap.assist.title", "Connect my computer", "接入我的电脑");
  const stepLabel = (k: string) =>
    k === "install"
      ? tt("ap.assist.step.install", "Install the helper", "安装助手")
      : k === "confirm"
        ? tt("ap.assist.step.confirm", "Confirm", "确认接入")
        : k === "env"
          ? tt("ap.assist.step.env", "Environment & phones", "环境和手机")
          : tt("ap.assist.step.sample", "Sample run", "跑一次示例");

  return (
    <Dialog open={open} title={title} onClose={onClose} size="xl" closeOnBackdrop={false}>
      {toast}
      <div className="max-h-[75vh] space-y-4 overflow-y-auto pr-1 text-sm" data-testid="pair-wizard">
        {!nodeId && (
          <ol className="flex items-center gap-2 text-xs">
            {STEPS.map((k, i) => (
              <li key={k} className={cn("flex items-center gap-1.5", i <= stepIndex ? "text-foreground" : "text-muted-foreground")}>
                <span className={cn("flex h-5 w-5 items-center justify-center rounded-full border text-[11px]", i < stepIndex ? "border-primary bg-primary text-primary-foreground" : i === stepIndex ? "border-primary text-primary" : "border-border")}>
                  {i + 1}
                </span>
                {stepLabel(k)}
                {i < STEPS.length - 1 && <span className="mx-1 h-px w-6 bg-border" />}
              </li>
            ))}
          </ol>
        )}

        {step === "install" && (
          <div className="space-y-3">
            <p className="text-muted-foreground">
              {tt("ap.assist.intro", "Install a small program, “DeepTutor helper”, on the computer the Android phone is plugged into (or that runs an emulator). Everything else happens on this page.", "在连着 Android 手机（或开着模拟器）的电脑上装一个小程序「DeepTutor 助手」，之后都在这个页面上完成。")}
            </p>
            <div className="inline-flex rounded-lg border border-border p-0.5">
              {["windows", "mac", "linux"].map((k) => (
                <button key={k} type="button" onClick={() => setOs(k)} className={cn("rounded-md px-3 py-1 text-xs", os === k ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}>
                  {k === "windows" ? "Windows" : k === "mac" ? "macOS" : "Linux"}
                </button>
              ))}
            </div>
            {!pairing && !dead ? (
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            ) : dead ? (
              <div className="space-y-2">
                <InlineAlert tone="warning">{deadText || tt("ap.assist.expired", "The code has expired or been revoked", "接入码已过期或已作废")}</InlineAlert>
                <Button onClick={() => void start()}>{tt("ap.assist.renew", "Generate a new one", "重新生成")}</Button>
              </div>
            ) : (
              <>
                {os === "windows" ? (
                  <div className="space-y-2">
                    {hasInstaller ? (
                      <>
                        <div className="flex flex-wrap items-center gap-3">
                          <a href={installerUrl} data-testid="pw-download" className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90">
                            <Download className="h-4 w-4" />
                            {tt("ap.assist.download", "Download installer", "下载安装包")}
                          </a>
                          <span className="text-xs text-muted-foreground">{tt("ap.assist.downloadSize", "About 9 MB; installs into your user folder, no admin rights needed", "约 9 MB，装在你的用户目录里，不需要管理员权限")}</span>
                        </div>
                        <ol className="list-decimal space-y-1 pl-5">
                          <li>{tt("ap.assist.win1", "Double-click the downloaded installer (keep the file name — the code is in it)", "双击下载的安装包（不要改文件名，接入码在文件名里）")}</li>
                          <li>{tt("ap.assist.win2", "If a blue “Windows protected your PC” appears, click “More info” → “Run anyway”", "出现蓝色的「Windows 已保护你的电脑」时，点「更多信息」→「仍要运行」")}</li>
                          <li>{tt("ap.assist.win3", "Check the space name in the confirmation box and click “Yes”", "在弹出的确认框里核对空间名称，点「是」")}</li>
                        </ol>
                        <p className="text-xs text-muted-foreground">{tt("ap.assist.winWhy", "Why the blue prompt: the installer is not code-signed yet, and Windows shows this for every unsigned program. Make sure it was downloaded from this page.", "为什么会有蓝色提示：安装包目前没有购买代码签名证书，Windows 对所有未签名的程序都会这样提示。请确认安装包是从本页面下载的。")}</p>
                        <button type="button" className="text-xs text-primary hover:underline" onClick={() => setShowCmd((v) => !v)}>
                          {tt("ap.assist.cmdAlt", "Rather not download? Use one command", "不想下载安装包？用一行命令")}
                        </button>
                        {showCmd && <CmdBox text={winCmd} onCopy={copy} />}
                      </>
                    ) : (
                      <>
                        <InlineAlert tone="info">{tt("ap.assist.noInstaller", "This deployment ships no Windows installer; use the command below.", "这个部署里没有带 Windows 安装包，请用下面的一行命令。")}</InlineAlert>
                        <div className="text-xs font-medium">{tt("ap.assist.cmdTitle", "Run this line in a terminal on that computer", "在这台电脑的终端里运行这一行")}</div>
                        <CmdBox text={winPyCmd} onCopy={copy} />
                        <p className="text-xs text-muted-foreground">{tt("ap.assist.cmdHint", "Needs Python 3.8+. It only writes into your user folder.", "需要 Python 3.8 以上。它只往你的用户目录里放文件。")}</p>
                      </>
                    )}
                  </div>
                ) : (
                  <div className="space-y-2">
                    <div className="text-xs font-medium">{tt("ap.assist.cmdTitle", "Run this line in a terminal on that computer", "在这台电脑的终端里运行这一行")}</div>
                    <CmdBox text={unixCmd} onCopy={copy} />
                    <p className="text-xs text-muted-foreground">{tt("ap.assist.cmdHintUnix", "Needs Python 3.8+ (on macOS, xcode-select --install provides it). It only writes into your user folder.", "需要 Python 3.8 以上（macOS 上运行 xcode-select --install 可以装上）。它只往你的用户目录里放文件。")}</p>
                  </div>
                )}
                {os === "windows" && hasInstaller && (
                  <div className="space-y-1.5 rounded-lg border border-border bg-muted/30 p-3" data-testid="pw-have">
                    <div className="font-medium">{tt("ap.assist.haveTitle", "Helper already installed on this computer? No need to download again", "这台电脑已经装了助手？不用再下载")}</div>
                    <div className="flex flex-wrap items-center gap-2">
                      <a href={linkUrl} data-testid="pw-link" className="inline-flex items-center gap-1.5 rounded-lg border border-primary/50 px-3 py-1.5 text-sm text-primary hover:bg-primary/5">
                        <Link2 className="h-4 w-4" />
                        {tt("ap.assist.haveOpen", "Open the helper and connect", "打开助手并接入")}
                      </a>
                      <span className="text-xs text-muted-foreground">{tt("ap.assist.haveOpenHint", "The browser asks whether to open “DeepTutor helper” — choose Open, click Yes on the computer, then come back here to confirm.", "浏览器会问是否打开「DeepTutor 助手」，选「打开」；然后在电脑上点「是」，再回到这里确认。")}</span>
                    </div>
                    <p className="text-xs text-muted-foreground">{tt("ap.assist.haveManual", "Nothing happens: right-click the helper icon in the tray, choose “Enter pairing code…” and type the code below.", "点了没有反应：在屏幕右下角的助手图标上点右键，选「输入接入码…」，输入下面的接入码。")}</p>
                  </div>
                )}
                {code && (
                  <div className="flex flex-wrap items-baseline gap-3">
                    <span className="text-muted-foreground">{tt("ap.assist.code", "Pairing code", "接入码")}</span>
                    <b className="font-mono text-2xl tracking-widest" data-testid="pw-code">
                      {code.slice(0, 4)} {code.slice(4)}
                    </b>
                    <span className="text-xs text-muted-foreground">{tt("ap.assist.codeHint", "Valid for 10 minutes, single use.", "10 分钟内有效，只能用一次。")}</span>
                  </div>
                )}
                <div className="flex items-center gap-2 text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {tt("ap.assist.waiting", "Waiting for the helper on that computer to check in…", "等待这台电脑上的助手报到…")}
                </div>
              </>
            )}
          </div>
        )}

        {step === "confirm" && pairing && (
          <div className="space-y-3">
            <div className="font-medium">{tt("ap.assist.claimedTitle", "A computer asks to connect. Is it yours?", "有一台电脑请求接入，是你的吗？")}</div>
            <div className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 rounded-lg border border-border p-3" data-testid="pw-machine">
              <span className="text-muted-foreground">{tt("ap.assist.host", "Computer", "电脑名")}</span>
              <b>{pairing.machine?.host || "-"}</b>
              <span className="text-muted-foreground">{tt("ap.assist.system", "System", "系统")}</span>
              <span>{pairing.machine?.os || "-"}</span>
              <span className="text-muted-foreground">{tt("ap.assist.user", "User", "登录用户")}</span>
              <span>{pairing.machine?.user || "-"}</span>
              <span className="text-muted-foreground">{tt("ap.assist.from", "From IP", "来源 IP")}</span>
              <span>{pairing.machine?.ip || "-"}</span>
              <span className="text-muted-foreground">{tt("ap.assist.version", "Helper version", "助手版本")}</span>
              <span>{pairing.machine?.version || "-"}</span>
            </div>
            {pairing.machine?.prev_name && (
              <InlineAlert tone="info" data-testid="pw-reuse">
                {pairing.machine.prev_by === "host" ? (
                  <>
                    <div>{tt("ap.assist.reuseHost", "This space already has an offline node named “{{name}}”. If it is this computer, reuse it to avoid a duplicate.", "这个空间里已经有一个同名的节点「{{name}}」，它现在离线。如果就是这台电脑（比如上次接入没走完，或者重装过），沿用它就不会多出一个节点。", { name: pairing.machine.prev_name })}</div>
                    <label className="mt-1.5 flex items-center gap-2">
                      <input type="checkbox" checked={reuse} onChange={(e) => setReuse(e.target.checked)} data-testid="pw-reuse-check" />
                      {tt("ap.assist.reuseCheck", "Reuse “{{name}}” (settings, phones and history stay)", "沿用「{{name}}」（设置、手机和历史记录都在）", { name: pairing.machine.prev_name })}
                    </label>
                  </>
                ) : pairing.machine.prev_by === "token-disabled" ? (
                  tt("ap.assist.reuseDisabled", "This computer is node “{{name}}”, currently disabled. Confirming re-enables and reuses it.", "这台电脑就是节点「{{name}}」，它现在是停用状态。确认后重新启用并沿用它。", { name: pairing.machine.prev_name })
                ) : (
                  tt("ap.assist.reuse", "This computer was connected before as “{{name}}”. Confirming reuses that node.", "这台电脑以前接入过，叫「{{name}}」。确认后沿用原来的节点（设置、手机和历史记录都在），不会多出一个。", { name: pairing.machine.prev_name })
                )}
              </InlineAlert>
            )}
            <div className="space-y-1">
              <label className="text-xs font-medium" htmlFor="pw-name">
                {tt("ap.assist.nodeName", "Call it", "在平台上叫它")}
              </label>
              <input id="pw-name" className={cn(FORM_INPUT_CLASS, "max-w-xs")} maxLength={60} value={nodeName} onChange={(e) => setNodeName(e.target.value)} />
            </div>
            <p className="text-xs text-muted-foreground">{tt("ap.assist.approveNote", "Once confirmed, members of this space can run tests on the phones attached to this computer. By default it only takes mobile jobs with the built-in Maestro runner and never runs custom commands from projects.", "确认后，本空间的成员可以在这台电脑连接的手机上执行测试。默认只接移动端任务、只用内置的 Maestro 执行器，不会执行项目里自定义的命令。")}</p>
            <div className="flex gap-2">
              <Button onClick={() => void approve()} disabled={busy} data-testid="pw-approve">
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                {tt("ap.assist.approve", "Confirm", "确认接入")}
              </Button>
              <Button variant="danger" onClick={() => void reject()} disabled={busy}>
                {tt("ap.assist.reject", "Not my computer", "不是我的电脑")}
              </Button>
            </div>
          </div>
        )}

        {(step === "env" || step === "sample") &&
          (!view ? (
            <div className="flex items-center gap-2 text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              {tt("ap.assist.connecting", "Confirmed; waiting for the helper to connect…", "已确认，等待助手连上平台…")}
            </div>
          ) : (
            <div className="space-y-4">
              {!view.node.online && (
                <InlineAlert tone="warning" title={tt("ap.assist.offline", "Helper is offline", "助手不在线")}>
                  {tt("ap.assist.offlineHint", "This happens when the computer sleeps or the helper was quit. Start “Open DeepTutor” from the Start menu on that computer. Still offline after a minute: use “Connect my computer” again — the node is reused.", "电脑关机、休眠或助手被退出时会这样。在那台电脑的「开始」菜单里点「打开 DeepTutor」可以重新启动它。点了以后一分钟还是不在线：点「接入我的电脑」重新下载安装包装一次，会沿用这个节点。")}
                </InlineAlert>
              )}
              <section className="space-y-2 rounded-lg border border-border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <b>{tt("ap.assist.envTitle", "Environment", "环境")}</b>
                  {doctor.verdict && (
                    <span data-testid="pw-verdict" className={cn("rounded px-1.5 py-0.5 text-xs", doctor.verdict === "ready" ? "bg-success-surface text-success-foreground" : doctor.verdict === "blocked" ? "bg-warning-surface text-warning-foreground" : "bg-info-surface text-info-foreground")}>
                      {doctor.verdict === "ready" ? tt("ap.assist.vReady", "All set", "一切就绪") : doctor.verdict === "blocked" ? tt("ap.assist.vBlocked", "One step left", "还差一步") : tt("ap.assist.vDegraded", "Usable, with warnings", "可以用，有提醒")}
                    </span>
                  )}
                  <span className="flex-1" />
                  <Button size="sm" variant="ghost" disabled={!view.node.online || doing("doctor")} onClick={() => void act("doctor")}>
                    {doing("doctor") && <Loader2 className="h-3 w-3 animate-spin" />}
                    {tt("ap.assist.recheck", "Re-check", "重新检查")}
                  </Button>
                  <Button size="sm" variant="ghost" disabled={!view.node.online || doing("restart_adb")} onClick={() => void act("restart_adb")}>
                    {doing("restart_adb") && <Loader2 className="h-3 w-3 animate-spin" />}
                    {tt("ap.assist.reconnect", "Reconnect devices", "重连设备")}
                  </Button>
                  <Button size="sm" variant="ghost" disabled={!view.node.online || doing("logs")} onClick={() => void act("logs")}>
                    {doing("logs") && <Loader2 className="h-3 w-3 animate-spin" />}
                    {tt("ap.assist.logs", "View logs", "查看日志")}
                  </Button>
                </div>
                {!checks.length && <div className="text-xs text-muted-foreground">{tt("ap.assist.checking", "Checking…", "正在检查…")}</div>}
                {checks.map((c) => (
                  <div key={c.id} className="flex items-start gap-2" data-check={c.id} data-status={c.status}>
                    {c.status === "ok" ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" /> : c.status === "warn" ? <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-500" />}
                    <span className="shrink-0">{c.title}</span>
                    <span className="text-xs text-muted-foreground">{c.detail}</span>
                  </div>
                ))}
                {(missing.length > 0 || prepare) && (
                  <div className="flex flex-wrap items-center gap-3 rounded-md bg-muted/40 p-2" data-testid="pw-tools">
                    {prepare && prepareActive ? (
                      <span className="flex items-center gap-2">
                        <Loader2 className="h-4 w-4 animate-spin" />
                        {tt("ap.assist.installing", "Installing", "正在安装")}：{prepare.result?.text || "…"}
                      </span>
                    ) : missing.length ? (
                      <>
                        <div className="flex-1 space-y-1">
                          {prepare?.status === "failed" && <div className="text-destructive">{tt("ap.assist.installFailed", "Not finished: {{why}}", "没有装完：{{why}}", { why: prepare.result?.error || prepare.result?.text || "" })}</div>}
                          <div>{tt("ap.assist.installToolsHint", "Missing {{names}}. The helper downloads them into its own folder (about {{mb}} MB) without touching system settings.", "缺少 {{names}}。助手会自己下载并装到它自己的目录里（约 {{mb}} MB），不改系统设置。", { names: missing.map((c) => String(c.title).split("（")[0]).join("、"), mb: missingMb })}</div>
                        </div>
                        <Button disabled={!view.node.online} onClick={() => void act("prepare")} data-testid="pw-install-tools">
                          {prepare?.status === "failed" ? tt("ap.assist.retry", "Retry", "重试") : tt("ap.assist.installTools", "Install missing tools", "安装缺少的工具")}
                        </Button>
                      </>
                    ) : null}
                  </div>
                )}
                {guides.length > 0 && (
                  <div>
                    <div className="text-xs font-medium">{tt("ap.assist.todo", "Next", "接下来")}</div>
                    <ol className="list-decimal space-y-0.5 pl-5">
                      {guides.map((g, i) => (
                        <li key={i}>{g}</li>
                      ))}
                    </ol>
                  </div>
                )}
              </section>

              <section className="space-y-2 rounded-lg border border-border p-3">
                <b>{tt("ap.assist.devicesTitle", "Phones & emulators", "手机和模拟器")}</b>
                {view.devices.length ? (
                  view.devices.map((d: Json) => (
                    <div key={d.id} className="flex flex-wrap items-center gap-2" data-device={d.serial}>
                      {d.emulator ? <Monitor className="h-4 w-4" /> : <Smartphone className="h-4 w-4" />}
                      <b>{d.label || d.serial}</b>
                      <span className="text-xs text-muted-foreground">
                        Android {d.os_version || "?"} · {d.serial}
                      </span>
                      <DeviceStateChip state={d.state} />
                      {d.state !== "offline" && (
                        <Link href={`/app-automation/session?device=${d.id}`} className="text-xs text-primary hover:underline">
                          {tt("ap.session.open", "Operate", "操作")}
                        </Link>
                      )}
                    </div>
                  ))
                ) : (
                  <div className="space-y-1">
                    <div className="text-muted-foreground">{tt("ap.assist.noDevice", "No phone detected yet", "还没有检测到手机")}</div>
                    <ol className="list-decimal space-y-0.5 pl-5 text-xs text-muted-foreground">
                      <li>{tt("ap.assist.dh1", "Connect the phone with a data cable (some cables only charge — try another)", "用数据线把手机连到这台电脑（有些线只能充电，换一根试试）")}</li>
                      <li>{tt("ap.assist.dh2", "Enable “USB debugging” in Developer options: Settings → About phone → tap “Build number” 7 times", "手机上打开「开发者选项」里的「USB 调试」：设置 → 关于手机 → 连点 7 次「版本号」，再回到设置里找到开发者选项")}</li>
                      <li>{tt("ap.assist.dh3", "When the phone asks “Allow USB debugging?”, tick “Always allow” and confirm", "手机弹出「允许 USB 调试吗？」时勾选「始终允许」并确定")}</li>
                      <li>{tt("ap.assist.dh4", "For an emulator, just keep it running", "用模拟器的话，把模拟器开着就行")}</li>
                    </ol>
                  </div>
                )}
              </section>

              <section className="space-y-2 rounded-lg border border-border p-3">
                <b>{tt("ap.assist.sampleTitle", "Sample run", "跑一次示例")}</b>
                {!run ? (
                  <>
                    <p className="text-xs text-muted-foreground">{tt("ap.assist.sampleDesc", "Creates a sample project (3 flows against the phone’s own Settings app) and runs it on this device. Takes a minute or two.", "平台会建一个示例项目（3 条流程，被测应用是手机自带的「设置」），在这台设备上跑一遍。大约一两分钟。")}</p>
                    <div className="flex flex-wrap items-center gap-2">
                      {ready.length > 1 && (
                        <div className="w-60">
                          <Pick value={deviceId} onChange={setDeviceId} placeholder={tt("ap.assist.sampleOn", "Which device", "在哪台设备上跑")} options={ready.map((d) => ({ value: d.id, label: d.label || d.serial }))} />
                        </div>
                      )}
                      <Button disabled={!canSample || busy} onClick={() => void sample()} data-testid="pw-sample-run">
                        <PlayCircle className="h-4 w-4" />
                        {tt("ap.assist.sampleBtn", "Run the sample", "跑一次示例")}
                      </Button>
                    </div>
                  </>
                ) : run.status === "queued" || run.status === "running" ? (
                  <div className="flex items-center gap-2 text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    {run.status === "queued" ? tt("ap.assist.sampleWait", "Queued; waiting for the helper to pick it up…", "示例已排队，等助手领取…") : tt("ap.assist.sampleRunning", "Running on the phone (you will see it operate itself)…", "正在手机上执行（会看到手机自己在操作）…")}
                  </div>
                ) : (
                  <div className="space-y-2">
                    {run.totals?.total ? (
                      <InlineAlert tone={sampleOk ? "success" : "warning"} data-testid="pw-sample-result" title={tt("ap.assist.sampleDone", "Done: {{total}} flows, {{passed}} passed, {{failed}} failed", "完成：{{total}} 条流程，{{passed}} 条通过，{{failed}} 条失败", { total: run.totals.total, passed: run.totals.passed, failed: run.totals.failed })}>
                        {sampleOk
                          ? tt("ap.assist.sampleExpected", "TC-002 fails on purpose to prove screenshots and logs come back. “2 passed, 1 failed” means all is well.", "TC-002 是故意失败的，用来确认失败时的截图和日志能传上来。看到「2 条通过，1 条失败」就说明一切正常。")
                          : tt("ap.assist.sampleBad", "Not what we expected (2 passed, 1 failed). Open the result to see each step.", "结果和预期不一样（预期 2 条通过、1 条失败）。点「查看结果」看每一步的记录。")}
                      </InlineAlert>
                    ) : (
                      <InlineAlert tone="danger">{tt("ap.assist.sampleError", "Did not finish: {{why}}", "执行没有完成：{{why}}", { why: run.error || run.status })}</InlineAlert>
                    )}
                    <div className="flex flex-wrap gap-2">
                      <Link href={`/app-automation/runs/${run.id}`} className="inline-flex items-center rounded-lg bg-primary px-3 py-1.5 text-sm text-primary-foreground">
                        {tt("ap.assist.viewRun", "View result", "查看结果")}
                      </Link>
                      <Link href="/app-automation/projects?upload=1" className="inline-flex items-center rounded-lg border border-border px-3 py-1.5 text-sm">
                        {tt("ap.assist.uploadMine", "Upload my own flows", "上传我自己的流程")}
                      </Link>
                      <Button variant="ghost" onClick={() => setRun(null)}>
                        {tt("ap.assist.again", "Run again", "再跑一次")}
                      </Button>
                    </div>
                  </div>
                )}
              </section>

              <section className="space-y-2 rounded-lg border border-border p-3" data-testid="pw-probe">
                <div className="flex items-center gap-2">
                  <b>{tt("ap.probe.title", "Device probe", "设备探测")}</b>
                  <span className="rounded bg-info-surface px-1.5 py-0.5 text-xs text-info-foreground">{tt("ap.probe.tag", "Chat-driven automation · feasibility", "对话式自动化 · 技术验证")}</span>
                </div>
                <p className="text-xs text-muted-foreground">{tt("ap.probe.desc", "Before driving the phone from chat, measure a few things on this computer and device. Fully automatic, 5–8 minutes; the device takes no other jobs meanwhile — please do not touch it.", "「在对话里操作手机」开工前，先在这台电脑和这台设备上量清楚几件事。全程自动，大约 5 到 8 分钟，期间这台设备不接其他任务，请不要手动操作它。")}</p>
                {needUpdate ? (
                  <div className="flex flex-wrap items-center gap-2 rounded-md bg-muted/40 p-2" data-testid="pw-probe-update">
                    <span className="flex-1">{tt("ap.probe.needUpdate", "The helper here is {{v}}; probing needs {{want}}.", "这台电脑上的助手是 {{v}}，探测需要 {{want}}。助手空闲时会自己更新，也可以现在更新。", { v: view.node.info?.version || "?", want: view.release || "1.4.0" })}</span>
                    <Button size="sm" disabled={!view.node.online || doing("update")} onClick={() => void act("update")}>
                      {tt("ap.assist.update", "Update helper", "更新助手")}
                    </Button>
                  </div>
                ) : (
                  <>
                    {probeActive ? (
                      <div className="flex items-center gap-2 text-muted-foreground" data-testid="pw-probe-progress">
                        <Loader2 className="h-4 w-4 animate-spin" />
                        {probe?.result?.text || tt("ap.probe.waiting", "Sent to the helper; waiting for it to start…", "已发给助手，等它开始…")}
                      </div>
                    ) : probe ? (
                      <div className="space-y-2">
                        {probe.status === "failed" && <InlineAlert tone="danger">{tt("ap.probe.failed", "Probe did not finish: {{why}}", "探测没有做完：{{why}}", { why: probe.result?.error || "" })}</InlineAlert>}
                        {probeRep && (
                          <>
                            {probeRows.length > 0 && (
                              <table className="w-full text-xs" data-testid="pw-probe-table">
                                <thead className="text-muted-foreground">
                                  <tr className="text-left">
                                    <th className="py-1">{tt("ap.probe.colWhat", "Operation", "操作")}</th>
                                    <th>{tt("ap.probe.colMedian", "Median", "中位数")}</th>
                                    <th>{tt("ap.probe.colRange", "Fastest – slowest", "最快 – 最慢")}</th>
                                    <th>{tt("ap.probe.colOk", "OK / tries", "成功 / 次数")}</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {probeRows.map((r) => (
                                    <tr key={r.key} className={cn("border-t border-border", r.ok < r.n && "text-destructive")}>
                                      <td className="py-1 font-mono">{r.key}</td>
                                      <td>{r.median}</td>
                                      <td>{r.range}</td>
                                      <td title={r.error}>
                                        {r.ok} / {r.n}
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            )}
                            <div className="text-xs" data-testid="pw-probe-mcp">
                              <b>{tt("ap.probe.mcp", "Resident mode", "常驻模式")}：</b>
                              {probeRep.mcp?.started
                                ? tt("ap.probe.mcpYes", "available, started in {{ms}} ms, {{n}} commands", "可用，启动用了 {{ms}} ms，提供 {{n}} 个指令", { n: (probeRep.mcp.tools || []).length, ms: probeRep.mcp.start_ms })
                                : tt("ap.probe.mcpNo", "unavailable: {{why}}", "不可用：{{why}}", { why: probeRep.mcp?.error || "-" })}
                            </div>
                            {zhMethods.length > 0 && (
                              <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="pw-probe-zh">
                                <b>{tt("ap.probe.zh", "Chinese input", "输入中文")}：</b>
                                {zhMethods.map((m) => (
                                  <span key={m.key} title={m.got} className="inline-flex items-center gap-1">
                                    {m.ok ? <CheckCircle2 className="h-3 w-3 text-emerald-500" /> : <XCircle className="h-3 w-3 text-red-500" />}
                                    {m.key}
                                  </span>
                                ))}
                              </div>
                            )}
                            <div className="text-xs text-muted-foreground">
                              {probeRep.device?.model || probeRep.device?.serial || "-"} (Android {probeRep.device?.os_version || "-"}) · Maestro {probeRep.tools?.maestro || "-"} · {Math.round(probeRep.took_s || 0)} s · {probeRep.at || ""}
                            </div>
                          </>
                        )}
                      </div>
                    ) : null}
                    <div className="flex flex-wrap items-center gap-2">
                      <Button variant="secondary" disabled={!canProbe || probeActive || busyProbe} onClick={() => void runProbe()} data-testid="pw-probe-run">
                        <BarChart3 className="h-4 w-4" />
                        {probe ? tt("ap.probe.again", "Probe again", "再测一次") : tt("ap.probe.run", "Run probe", "运行探测")}
                      </Button>
                      {probe && !probeActive && probeRep && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={async () => {
                            try {
                              const r = await api.nodeProbes(nid);
                              await copy(JSON.stringify(r.items?.[0]?.result || {}, null, 2));
                            } catch (e) {
                              fail(e);
                            }
                          }}
                        >
                          <Copy className="h-3 w-3" />
                          {tt("ap.probe.copy", "Copy full result", "复制完整结果")}
                        </Button>
                      )}
                      {view.range_app?.available && (
                        <a href={api.rangeApkUrl()} className="text-xs text-primary hover:underline" data-testid="pw-range-apk">
                          {tt("ap.probe.download", "Download the practice app ({{v}}, {{kb}} KB)", "下载靶场应用安装包（{{v}}，{{kb}} KB）", { v: view.range_app.version, kb: Math.round(view.range_app.size / 1024) })}
                        </a>
                      )}
                    </div>
                    {!canProbe && !probeActive && <div className="text-xs text-muted-foreground">{tt("ap.probe.needDevice", "Needs the helper online and at least one usable device.", "需要助手在线，并且至少有一台可用的设备。")}</div>}
                  </>
                )}
              </section>

              <details className="rounded-lg border border-border p-3">
                <summary className="cursor-pointer font-medium">{tt("ap.assist.settings", "Settings for this computer", "这台电脑的设置")}</summary>
                <div className="mt-2 space-y-3">
                  <Opt checked={onlyMobile} onChange={(v) => void save({ accept_kinds: v ? ["mobile"] : [] })} label={tt("ap.assist.onlyMobile", "Mobile jobs only", "只接移动端任务")} hint={tt("ap.assist.onlyMobileHint", "When off, the computer also takes web/API jobs if it has Playwright etc.", "关掉后，这台电脑上装了 Playwright 等工具时也会领取 Web、接口任务。")} />
                  <Opt checked={!!view.node.builtin_only} onChange={(v) => void save({ builtin_only: v })} label={tt("ap.assist.builtinOnly", "Built-in runner only", "只用内置执行器")} hint={tt("ap.assist.builtinOnlyHint", "When off, the computer runs the entry command declared by a project. Only turn off if you trust everyone who can edit projects in this space.", "关掉后，这台电脑会执行项目里声明的入口命令。只在你信任本空间所有能改项目的人时关掉。")} />
                  <Opt checked={view.node.allow_sessions !== false} onChange={(v) => void save({ allow_sessions: v })} label={tt("ap.session.allow", "Allow operating phones on this computer from the web and chat", "允许在网页和对话里操作这台电脑上的手机")} hint={tt("ap.session.allowHint", "When off, nobody can open a device session here. Scheduled and manual runs are not affected.", "关掉后，任何人都不能对这台电脑上的设备开「设备会话」；定时和手动的回归执行不受影响。")} />
                  <div className="flex flex-wrap items-center gap-2">
                    <Opt checked={!!view.node.auto_update} onChange={(v) => void save({ auto_update: v })} label={tt("ap.assist.autoUpdate", "Update the helper automatically", "自动更新助手")} />
                    <span className="text-xs text-muted-foreground">{view.node.info?.version || ""}</span>
                    {view.release && view.node.info?.version && view.release !== view.node.info.version && (
                      <Button size="sm" variant="ghost" disabled={!view.node.online || doing("update")} onClick={() => void act("update")}>
                        {tt("ap.assist.updateTo", "New version {{v}}", "有新版本 {{v}}", { v: view.release })}
                      </Button>
                    )}
                  </div>
                </div>
              </details>
              {logText && (
                <div>
                  <div className="text-xs font-medium">{tt("ap.assist.logsTitle", "Helper log (last 500 lines)", "助手日志（最近 500 行）")}</div>
                  <pre className="mt-1 max-h-72 overflow-auto rounded-md bg-muted p-2 text-[11px]" data-testid="pw-logs">
                    {logText}
                  </pre>
                </div>
              )}
            </div>
          ))}
      </div>
    </Dialog>
  );
}

function CmdBox({ text, onCopy }: { text: string; onCopy: (t: string) => void }) {
  const { tt } = useWaT();
  return (
    <div className="flex items-start gap-2 rounded-md bg-muted p-2">
      <code className="min-w-0 flex-1 break-all font-mono text-xs" data-testid="pw-cmd">
        {text}
      </code>
      <Button size="sm" variant="secondary" onClick={() => onCopy(text)}>
        {tt("ap.common.copy", "Copy", "复制")}
      </Button>
    </div>
  );
}

function Opt({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <div>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        {label}
      </label>
      {hint && <div className="ml-6 text-xs text-muted-foreground">{hint}</div>}
    </div>
  );
}
