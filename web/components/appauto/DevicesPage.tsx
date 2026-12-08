"use client";

/**
 * Computers & devices (电脑与设备): connected helpers (nodes), the phones / emulators they
 * report, the 「接入我的电脑」 wizard (``?assist=1``) and a node's status page (``?node=<id>``).
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Laptop, Monitor, Plus, RefreshCw, Smartphone, Trash2, Wrench } from "lucide-react";

import { Button, Dialog, InlineAlert, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { PairWizard } from "./PairWizard";
import { AppShell, Card, DeviceStateChip, Empty, NodeOnlineChip, copyText, fmtAt, usePolling, useLoad, useToast, useWaT } from "./shared";

type Json = api.Json;

export default function DevicesPage() {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const sp = useSearchParams();
  const [toast, show] = useToast();
  const nodes = useLoad(() => api.listNodes(), []);
  const devices = useLoad(() => api.listDevices(), []);
  const [wizard, setWizard] = useState<{ open: boolean; nodeId?: string }>({ open: false });
  const [manual, setManual] = useState(false);
  const [rename, setRename] = useState<Json>(null);

  // ``?assist=1`` opens the wizard, ``?node=<id>`` a computer's status page (links from the helper / run pages)
  const fromUrl = sp.get("assist") === "1" ? { open: true } : sp.get("node") ? { open: true, nodeId: sp.get("node") || undefined } : null;
  const shown = fromUrl ?? wizard;

  const reload = useCallback(() => {
    void nodes.reload();
    void devices.reload();
  }, [nodes, devices]);
  usePolling(reload, 8000, !shown.open);


  function closeWizard() {
    setWizard({ open: false });
    if (sp.get("assist") || sp.get("node")) router.replace("/app-automation/devices");
    reload();
  }

  const fail = (e: unknown) => show(api.errText(e), "danger");
  const nodeItems: Json[] = (nodes.data?.items || []).filter((n: Json) => !n.builtin);
  const devItems: Json[] = devices.data || [];

  return (
    <AppShell
      title={tt("ap.devices.title", "Computers & devices", "电脑与设备")}
      subtitle={tt("ap.devices.subtitle", "Phones are reached through a small helper on the computer they are plugged into. Tests and device sessions run there; nothing is uploaded except results.", "手机通过它所连接的电脑上的一个小程序（助手）接入。执行和设备会话都在那台电脑上进行，只把结果传回来。")}
      actions={
        <>
          <Button variant="ghost" size="sm" onClick={reload}>
            <RefreshCw className="h-4 w-4" />
          </Button>
          <Button variant="secondary" onClick={() => setManual(true)}>
            <Wrench className="h-4 w-4" />
            {tt("ap.devices.manual", "Add node manually", "手工添加节点")}
          </Button>
          <Button onClick={() => setWizard({ open: true })} data-testid="assist-open">
            <Plus className="h-4 w-4" />
            {tt("ap.assist.title", "Connect my computer", "接入我的电脑")}
          </Button>
        </>
      }
    >
      {toast}
      <div className="space-y-6">
        {(nodes.error || devices.error) && <InlineAlert tone="danger">{nodes.error || devices.error}</InlineAlert>}
        <section className="space-y-2">
          <h2 className="text-sm font-semibold">{tt("ap.devices.nodes", "Computers", "电脑（助手）")}</h2>
          {nodes.loading && !nodes.data ? null : nodeItems.length === 0 ? (
            <Empty>
              <Laptop className="mx-auto mb-2 h-8 w-8 opacity-40" />
              {tt("ap.devices.noNodes", "No computer connected yet. Click “Connect my computer” and follow the steps.", "还没有接入电脑。点「接入我的电脑」，按步骤装好助手。")}
            </Empty>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {nodeItems.map((n) => (
                <Card key={n.id} className="space-y-2">
                  <div className="flex items-center gap-2">
                    <Laptop className="h-4 w-4 text-muted-foreground" />
                    <b className="truncate">{n.name}</b>
                    <NodeOnlineChip online={n.online} />
                    {!n.enabled && <span className="text-xs text-muted-foreground">{tt("ap.devices.disabled", "Disabled", "已停用")}</span>}
                    <span className="flex-1" />
                    {n.paired && (
                      <Button size="sm" variant="secondary" onClick={() => setWizard({ open: true, nodeId: n.id })}>
                        {tt("ap.assist.status", "Status", "状态")}
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      title={tt("ap.common.delete", "Delete", "删除")}
                      onClick={async () => {
                        if (!window.confirm(tt("ap.devices.delNode", "Delete node “{{name}}”? The helper on that computer stops working until it is connected again.", "删除节点「{{name}}」？那台电脑上的助手会停止工作，直到重新接入。", { name: n.name }))) return;
                        try {
                          await api.deleteNode(n.id);
                          reload();
                        } catch (e) {
                          fail(e);
                        }
                      }}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    <span>
                      {tt("ap.devices.seen", "Last seen", "最后在线")}：{fmtAt(n.last_seen_at, lang)}
                    </span>
                    {n.info?.os && <span>{n.info.os}</span>}
                    {n.info?.version && <span>v{n.info.version}</span>}
                    {n.running > 0 && <span className="text-primary">{tt("ap.devices.running", "{{n}} running", "{{n}} 个执行中", { n: n.running })}</span>}
                    {n.verdict && <span>{n.verdict === "ready" ? tt("ap.assist.vReady", "All set", "一切就绪") : n.verdict === "blocked" ? tt("ap.assist.vBlocked", "One step left", "还差一步") : tt("ap.assist.vDegraded", "Usable, with warnings", "可以用，有提醒")}</span>}
                  </div>
                </Card>
              ))}
            </div>
          )}
        </section>

        <section className="space-y-2">
          <h2 className="text-sm font-semibold">{tt("ap.assist.devicesTitle", "Phones & emulators", "手机和模拟器")}</h2>
          {devItems.length === 0 ? (
            <Empty>
              <Smartphone className="mx-auto mb-2 h-8 w-8 opacity-40" />
              {tt("ap.devices.noDevices", "No devices yet. Plug an Android phone (USB debugging on) into a connected computer, or start an emulator.", "还没有设备。把打开了 USB 调试的 Android 手机连到已接入的电脑上，或者开一个模拟器。")}
            </Empty>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-border">
              <table className="w-full text-sm">
                <thead className="bg-muted/40 text-xs text-muted-foreground">
                  <tr className="text-left">
                    <th className="px-3 py-2">{tt("ap.devices.device", "Device", "设备")}</th>
                    <th className="px-3 py-2">{tt("ap.devices.system", "System", "系统")}</th>
                    <th className="px-3 py-2">{tt("ap.devices.node", "Computer", "所在电脑")}</th>
                    <th className="px-3 py-2">{tt("ap.devices.state", "State", "状态")}</th>
                    <th className="px-3 py-2" />
                  </tr>
                </thead>
                <tbody>
                  {devItems.map((d) => (
                    <tr key={d.id} className={cn("border-t border-border", !d.enabled && "opacity-60")} data-device={d.serial}>
                      <td className="px-3 py-2">
                        <div className="flex items-center gap-2">
                          {d.emulator ? <Monitor className="h-4 w-4 text-muted-foreground" /> : <Smartphone className="h-4 w-4 text-muted-foreground" />}
                          <div>
                            <div className="font-medium">{d.label || d.serial}</div>
                            <div className="text-xs text-muted-foreground">
                              {d.serial}
                              {d.screen ? ` · ${d.screen}` : ""}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-2 text-xs">
                        Android {d.os_version || "?"}
                        {d.sdk ? ` (SDK ${d.sdk})` : ""}
                      </td>
                      <td className="px-3 py-2 text-xs">{d.node_name}</td>
                      <td className="px-3 py-2">
                        <div className="flex flex-col items-start gap-1">
                          <DeviceStateChip state={d.state} />
                          {d.run && (
                            <Link href={`/app-automation/runs/${d.run.id}`} className="text-xs text-primary hover:underline">
                              #{d.run.seq}
                            </Link>
                          )}
                          {d.session && <span className="text-xs text-muted-foreground">{tt("ap.session.busyBy", "{{who}} is operating {{app}}", "{{who}} 正在操作 {{app}}", { who: d.session.by || "", app: d.session.app_id || "" })}</span>}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex justify-end gap-1">
                          {d.state !== "offline" && d.enabled && (
                            <Link href={`/app-automation/session?device=${d.id}`} className="rounded-md border border-border px-2 py-1 text-xs hover:bg-muted">
                              {d.session ? tt("ap.session.resume", "Resume", "继续操作") : tt("ap.session.open", "Operate", "操作")}
                            </Link>
                          )}
                          <Button size="sm" variant="ghost" onClick={() => setRename({ ...d, newName: d.name || "" })}>
                            {tt("ap.common.edit", "Edit", "编辑")}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={async () => {
                              try {
                                await api.updateDevice(d.id, { enabled: !d.enabled });
                                reload();
                              } catch (e) {
                                fail(e);
                              }
                            }}
                          >
                            {d.enabled ? tt("ap.common.disable", "Disable", "停用") : tt("ap.common.enable", "Enable", "启用")}
                          </Button>
                          {d.state === "offline" && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={async () => {
                                if (!window.confirm(tt("ap.devices.delDevice", "Remove this device from the list?", "把这台设备从列表里去掉？"))) return;
                                try {
                                  await api.deleteDevice(d.id);
                                  reload();
                                } catch (e) {
                                  fail(e);
                                }
                              }}
                            >
                              <Trash2 className="h-4 w-4" />
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      <PairWizard open={shown.open} nodeId={shown.nodeId} onClose={closeWizard} onChanged={reload} />
      <ManualNodeDialog open={manual} onClose={() => { setManual(false); reload(); }} show={show} />
      <Dialog
        open={!!rename}
        title={tt("ap.devices.rename", "Device name", "设备名称")}
        onClose={() => setRename(null)}
        size="sm"
        footer={
          <Button
            onClick={async () => {
              try {
                await api.updateDevice(rename.id, { name: rename.newName });
                setRename(null);
                reload();
              } catch (e) {
                fail(e);
              }
            }}
          >
            {tt("ap.common.save", "Save", "保存")}
          </Button>
        }
      >
        {rename && <input className={FORM_INPUT_CLASS} maxLength={40} value={rename.newName} placeholder={rename.serial} onChange={(e) => setRename({ ...rename, newName: e.target.value })} />}
      </Dialog>
    </AppShell>
  );
}

function ManualNodeDialog({ open, onClose, show }: { open: boolean; onClose: () => void; show: (m: string, t?: "info" | "danger" | "success") => void }) {
  const { tt } = useWaT();
  const [name, setName] = useState("");
  const [made, setMade] = useState<Json>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) {
      setName("");
      setMade(null);
    }
  }, [open]);
  return (
    <Dialog
      open={open}
      title={tt("ap.devices.manual", "Add node manually", "手工添加节点")}
      onClose={onClose}
      size="lg"
      footer={
        made ? (
          <Button onClick={onClose}>{tt("ap.common.done", "Done", "完成")}</Button>
        ) : (
          <Button
            disabled={!name.trim() || busy}
            onClick={async () => {
              setBusy(true);
              try {
                setMade(await api.createNode({ name: name.trim() }));
              } catch (e) {
                show(api.errText(e), "danger");
              } finally {
                setBusy(false);
              }
            }}
          >
            {tt("ap.common.create", "Create", "创建")}
          </Button>
        )
      }
    >
      {!made ? (
        <div className="space-y-2 text-sm">
          <p className="text-muted-foreground">{tt("ap.devices.manualHint", "For servers or CI machines without a desktop. Most people should use “Connect my computer” instead.", "给没有桌面的服务器、CI 机器用。一般用「接入我的电脑」更省事。")}</p>
          <input className={FORM_INPUT_CLASS} placeholder={tt("ap.devices.nodeName", "Node name", "节点名称")} maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
      ) : (
        <div className="space-y-3 text-sm">
          <InlineAlert tone="warning">{tt("ap.devices.tokenOnce", "The node token is shown only once. Save it now.", "节点令牌只显示这一次，请现在保存。")}</InlineAlert>
          <Step label={tt("ap.devices.s1", "1. Download the node program", "1. 下载节点程序")} text={`curl -fsSL ${made.native?.download} -o deeptutor_node.py`} />
          <Step label={tt("ap.devices.s2", "2. Save as .env next to it", "2. 在同一目录保存为 .env")} text={made.native?.env_file || ""} />
          <Step label={tt("ap.devices.s3", "3. Self-check, then start", "3. 先自检再启动")} text={`${made.native?.doctor}\n${made.native?.start}`} />
        </div>
      )}
    </Dialog>
  );
}

function Step({ label, text }: { label: string; text: string }) {
  const { tt } = useWaT();
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs font-medium">
        {label}
        <button type="button" className="text-primary hover:underline" onClick={() => void copyText(text)}>
          {tt("ap.common.copy", "Copy", "复制")}
        </button>
      </div>
      <pre className="whitespace-pre-wrap break-all rounded-md bg-muted p-2 font-mono text-xs">{text}</pre>
    </div>
  );
}
