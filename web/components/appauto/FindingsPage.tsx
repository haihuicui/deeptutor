"use client";

/**
 * Findings (问题): failures grouped into problems across runs. Each one carries a category
 * (product defect / script / environment / data / flaky), a status, and where it was seen.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { Button, Dialog, InlineAlert, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { categoryLabel } from "./RunDetailPage";
import { AppShell, Empty, fmtAt, useLoad, useToast, useWaT, type WaT, Pick } from "./shared";

type Json = api.Json;
const CATS = ["product_defect", "script_issue", "environment", "test_data", "flaky", "unknown"];
const STATUSES = ["pending", "confirmed", "ignored", "fixed"];

function statusLabel(tt: WaT, s: string) {
  switch (s) {
    case "pending":
      return tt("ap.finding.pending", "To review", "待处理");
    case "confirmed":
      return tt("ap.finding.confirmed", "Confirmed", "已确认");
    case "ignored":
      return tt("ap.finding.ignored", "Ignored", "已忽略");
    case "fixed":
      return tt("ap.finding.fixed", "Fixed", "已修复");
    default:
      return s;
  }
}

export default function FindingsPage() {
  const { tt, lang } = useWaT();
  const sp = useSearchParams();
  const router = useRouter();
  const [toast, show] = useToast();
  const [status, setStatus] = useState("pending");
  const [category, setCategory] = useState("");
  const list = useLoad(() => api.listFindings({ status, category, page_size: 100 }), [status, category]);
  const openId = sp.get("id") || "";
  const detail = useLoad(() => (openId ? api.aaGet(`/v1/findings/${openId}`) : Promise.resolve(null)), [openId]);
  const counts = list.data?.counts || {};
  const items: Json[] = list.data?.items || [];
  const [note, setNote] = useState("");

  async function update(body: Json) {
    try {
      await api.updateFinding(openId, body);
      void detail.reload();
      void list.reload();
      show(tt("ap.common.saved", "Saved", "已保存"), "success");
    } catch (e) {
      show(api.errText(e), "danger");
    }
  }
  const f = detail.data;

  return (
    <AppShell title={tt("ap.findings.title", "Findings", "问题")} subtitle={tt("ap.findings.subtitle", "The same failure across runs is one finding. Confirm real product defects, ignore noise, and mark them fixed — the next run checks.", "同一个失败在多次执行里只算一个问题。确认真正的产品缺陷、忽略噪音、标记修复——下一次执行会自动核对。")}>
      {toast}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {STATUSES.map((k) => (
            <button key={k} type="button" onClick={() => setStatus(k)} className={cn("rounded-full border px-3 py-1 text-xs", status === k ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground")}>
              {statusLabel(tt, k)}
              {counts[k] != null ? ` ${counts[k]}` : ""}
            </button>
          ))}
          <div className="ml-auto w-44">
            <Pick value={category} onChange={setCategory} options={[{ value: "", label: tt("ap.findings.allCats", "All categories", "全部类别") }, ...CATS.map((c) => ({ value: c, label: categoryLabel(tt, c) }))]} />
          </div>
        </div>
        {list.error && <InlineAlert tone="danger">{list.error}</InlineAlert>}
        {items.length === 0 && !list.loading ? (
          <Empty>{tt("ap.findings.empty", "Nothing here.", "这里没有问题。")}</Empty>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-xs text-muted-foreground">
                <tr className="text-left">
                  <th className="px-3 py-2">{tt("ap.findings.code", "Code", "编号")}</th>
                  <th className="px-3 py-2">{tt("ap.findings.titleCol", "Title", "标题")}</th>
                  <th className="px-3 py-2">{tt("ap.findings.category", "Category", "类别")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.project", "Project", "项目")}</th>
                  <th className="px-3 py-2">{tt("ap.findings.seen", "Seen", "出现次数")}</th>
                  <th className="px-3 py-2">{tt("ap.findings.updated", "Updated", "更新")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((x) => (
                  <tr key={x.id} className="cursor-pointer border-t border-border hover:bg-muted/30" onClick={() => { setNote(x.note || ""); router.replace(`/app-automation/findings?id=${x.id}`); }}>
                    <td className="px-3 py-2 font-mono text-xs">{x.code}</td>
                    <td className="max-w-md truncate px-3 py-2">{x.title}</td>
                    <td className="px-3 py-2 text-xs">{categoryLabel(tt, x.category)}</td>
                    <td className="px-3 py-2 text-xs">{x.project_name}</td>
                    <td className="px-3 py-2 text-xs tabular-nums">{x.occurrences}</td>
                    <td className="px-3 py-2 text-xs text-muted-foreground">{fmtAt(x.updated_at, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Dialog open={!!openId} title={f ? `${f.code} ${f.title}` : "…"} onClose={() => router.replace("/app-automation/findings")} size="xl">
        {f && (
          <div className="max-h-[70vh] space-y-3 overflow-y-auto text-sm">
            <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
              <span>{f.project_name}</span>
              <span>{f.case_key}</span>
              <span>{tt("ap.findings.seenN", "seen {{n}} times", "出现 {{n}} 次", { n: f.occurrences })}</span>
              {f.last_run_id && (
                <Link href={`/app-automation/runs/${f.last_run_id}`} className="text-primary hover:underline">
                  {tt("ap.findings.lastRun", "Last run", "最近一次执行")}
                </Link>
              )}
            </div>
            {f.detail?.error && <pre className="whitespace-pre-wrap rounded-md bg-destructive/10 p-2 text-xs text-destructive">{f.detail.error}</pre>}
            <div className="grid gap-2 md:grid-cols-3">
              <div>
                <div className="text-xs font-medium">{tt("ap.findings.status", "Status", "状态")}</div>
                <Pick value={f.status} onChange={(v) => void update({ status: v })} options={STATUSES.map((k) => ({ value: k, label: statusLabel(tt, k) }))} />
              </div>
              <div>
                <div className="text-xs font-medium">{tt("ap.findings.category", "Category", "类别")}</div>
                <Pick value={f.category} onChange={(v) => void update({ category: v })} options={CATS.map((c) => ({ value: c, label: categoryLabel(tt, c) }))} />
              </div>
              <div>
                <div className="text-xs font-medium">{tt("ap.findings.severity", "Severity", "严重程度")}</div>
                <Pick value={f.severity || ""} onChange={(v) => void update({ severity: v })} options={["", "P0", "P1", "P2", "P3"].map((k) => ({ value: k, label: k || "—" }))} />
              </div>
            </div>
            <div className="space-y-1">
              <div className="text-xs font-medium">{tt("ap.findings.note", "Note", "备注")}</div>
              <textarea className={cn(FORM_INPUT_CLASS, "h-20")} value={note} onChange={(e) => setNote(e.target.value)} />
              <Button size="sm" onClick={() => void update({ note })}>
                {tt("ap.common.save", "Save", "保存")}
              </Button>
            </div>
            {(f.history || []).length > 0 && (
              <div className="space-y-1">
                <div className="text-xs font-medium">{tt("ap.findings.history", "Where it was seen", "出现记录")}</div>
                {(f.history || []).map((h: Json, i: number) => (
                  <Link key={i} href={`/app-automation/runs/${h.run_id || h.id}`} className="flex gap-3 text-xs hover:text-primary">
                    <span className="font-mono">#{h.seq}</span>
                    <span>{h.status}</span>
                    <span className="text-muted-foreground">{fmtAt(h.created_at, lang)}</span>
                  </Link>
                ))}
              </div>
            )}
          </div>
        )}
      </Dialog>
    </AppShell>
  );
}
