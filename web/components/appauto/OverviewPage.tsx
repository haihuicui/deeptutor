"use client";

/** App automation overview (概览): getting-started steps, live counters and recent runs. */
import Link from "next/link";
import { CheckCircle2, Circle, Laptop, MessageSquare, PlayCircle, Smartphone, Upload } from "lucide-react";

import { InlineAlert, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AppShell, Card, Empty, RunStatusChip, StatCard, Totals, fmtAt, usePolling, useLoad, useWaT } from "./shared";

type Json = api.Json;

export default function OverviewPage() {
  const { tt, lang } = useWaT();
  const data = useLoad(async () => {
    const [nodes, devices, projects, runs, findings] = await Promise.all([
      api.listNodes(),
      api.listDevices(),
      api.listProjects({ page_size: 200 }),
      api.listRuns({ page_size: 8 }),
      api.listFindings({ status: "pending", page_size: 1 }),
    ]);
    return { nodes, devices, projects, runs, findings };
  }, []);
  usePolling(() => void data.reload(), 10000, true);
  const d = data.data;
  const nodes: Json[] = (d?.nodes.items || []).filter((n: Json) => !n.builtin);
  const devices: Json[] = d?.devices || [];
  const onlineDev = devices.filter((x) => x.state === "online" || x.state === "busy");
  const runs: Json[] = d?.runs.items || [];
  const projects: Json[] = d?.projects.items || [];

  const steps = [
    { done: nodes.length > 0, icon: Laptop, href: "/app-automation/devices?assist=1", title: tt("ap.ov.s1", "Connect the computer your phone is plugged into", "接入连着手机的电脑"), hint: tt("ap.ov.s1h", "Install the DeepTutor helper (Windows installer or one command on macOS / Linux).", "装上 DeepTutor 助手（Windows 安装包，macOS / Linux 一行命令）。") },
    { done: onlineDev.length > 0, icon: Smartphone, href: "/app-automation/devices", title: tt("ap.ov.s2", "Plug in a phone or start an emulator", "连上手机或打开模拟器"), hint: tt("ap.ov.s2h", "Enable USB debugging; the helper reports the device within seconds.", "打开 USB 调试，几秒内助手就会报上来。") },
    { done: runs.length > 0, icon: PlayCircle, href: "/app-automation/devices?assist=1", title: tt("ap.ov.s3", "Run the sample", "跑一次示例"), hint: tt("ap.ov.s3h", "3 flows against the phone’s Settings app prove screenshots and logs come back.", "3 条针对手机「设置」应用的流程，确认截图和日志能传回来。") },
    { done: projects.some((p) => !String(p.name).includes("示例")), icon: Upload, href: "/app-automation/projects?upload=1", title: tt("ap.ov.s4", "Bring your own flows", "放上你自己的流程"), hint: tt("ap.ov.s4h", "Upload Maestro YAML, record steps in a device session, or ask the chat expert to write them.", "上传 Maestro YAML、在设备会话里一步步录，或者让对话里的专家帮你写。") },
  ];

  return (
    <AppShell title={tt("ap.title", "App Automation", "App 自动化")} subtitle={tt("ap.ov.subtitle", "Test Android apps on real phones and emulators through a helper on your own computer: Maestro flows, schedules, evidence, findings, and hands-on device sessions.", "通过你自己电脑上的助手，在真机和模拟器上测试 Android 应用：Maestro 流程、定时计划、截图证据、问题跟踪，以及在网页上直接操作手机。")}>
      <div className="space-y-5">
        {data.error && <InlineAlert tone="danger">{data.error}</InlineAlert>}
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <StatCard label={tt("ap.ov.nodes", "Computers online", "在线电脑")} value={d ? `${nodes.filter((n) => n.online).length} / ${nodes.length}` : "—"} href="/app-automation/devices" />
          <StatCard label={tt("ap.ov.devices", "Devices online", "在线设备")} value={d ? `${onlineDev.length} / ${devices.length}` : "—"} href="/app-automation/devices" />
          <StatCard label={tt("ap.ov.projects", "Projects", "测试项目")} value={d ? projects.length : "—"} href="/app-automation/projects" />
          <StatCard label={tt("ap.ov.queued", "Queued / running", "排队 / 执行中")} value={d ? `${d.nodes.queued ?? 0} / ${runs.filter((r) => r.status === "running").length}` : "—"} href="/app-automation/runs" />
          <StatCard label={tt("ap.ov.findings", "Findings to review", "待处理问题")} value={d ? d.findings.counts?.pending ?? d.findings.total : "—"} tone={(d?.findings.counts?.pending ?? 0) > 0 ? "warning" : undefined} href="/app-automation/findings" />
        </div>

        <Card className="space-y-3">
          <b className="text-sm">{tt("ap.ov.start", "Getting started", "开始使用")}</b>
          <div className="grid gap-2 md:grid-cols-2">
            {steps.map((s, i) => (
              <Link key={i} href={s.href} className={cn("flex items-start gap-3 rounded-lg border p-3 transition-colors hover:border-primary/40", s.done ? "border-border bg-muted/30" : "border-border")}>
                {s.done ? <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-500" /> : <Circle className="mt-0.5 h-5 w-5 shrink-0 text-muted-foreground" />}
                <div>
                  <div className={cn("text-sm font-medium", s.done && "text-muted-foreground line-through")}>
                    {i + 1}. {s.title}
                  </div>
                  <div className="text-xs text-muted-foreground">{s.hint}</div>
                </div>
                <s.icon className="ml-auto h-4 w-4 shrink-0 text-muted-foreground" />
              </Link>
            ))}
          </div>
          <div className="flex items-start gap-2 rounded-lg bg-info-surface p-3 text-xs text-info-foreground">
            <MessageSquare className="mt-0.5 h-4 w-4 shrink-0" />
            {tt("ap.ov.chat", "In chat, ask DeepTutor to “test the login of the shop app on my phone”: it can look at the screen, write Maestro flows, run them and save the project here.", "在对话里对 DeepTutor 说「在我的手机上测一下商城应用的登录」：它会看屏幕、写 Maestro 流程、执行并把项目存到这里。")}
          </div>
        </Card>

        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold">{tt("ap.ov.recent", "Recent runs", "最近的执行")}</h2>
            <Link href="/app-automation/runs" className="text-xs text-primary hover:underline">
              {tt("ap.ov.all", "All", "全部")}
            </Link>
          </div>
          {runs.length === 0 ? (
            <Empty>{tt("ap.runs.empty", "No runs yet.", "还没有执行记录。")}</Empty>
          ) : (
            <div className="overflow-hidden rounded-xl border border-border">
              {runs.map((r) => (
                <Link key={r.id} href={`/app-automation/runs/${r.id}`} className="flex flex-wrap items-center gap-3 border-b border-border px-3 py-2 text-sm last:border-b-0 hover:bg-muted/30">
                  <span className="font-mono text-xs">#{r.seq}</span>
                  <span className="min-w-0 flex-1 truncate">{r.project_name}</span>
                  <RunStatusChip status={r.status} />
                  <Totals totals={r.totals} />
                  <span className="text-xs text-muted-foreground">{r.device?.label || r.node_name}</span>
                  <span className="text-xs text-muted-foreground">{fmtAt(r.created_at, lang)}</span>
                </Link>
              ))}
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
