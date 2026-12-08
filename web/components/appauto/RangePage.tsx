"use client";

/**
 * Practice app (靶场应用): the 「但问商城」 Android app with planted defects (scenes s0–s4,
 * m1–m3), plus the web version of the same shop. Used by the sample, the device probe,
 * device sessions and for learning to write flows.
 */
import { useState } from "react";
import { Download, ExternalLink, FileText, Loader2, ShoppingBag } from "lucide-react";

import { Button, InlineAlert } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AA_BASE } from "@/lib/appauto-api";
import { AppShell, Card, fmtSize, useLoad, useWaT } from "./shared";

const WEB_SCENES = ["s0", "s1", "s2", "s3", "s4"];

export default function RangePage() {
  const { tt } = useWaT();
  const info = useLoad(() => api.rangeMobile(), []);
  const [spec, setSpec] = useState("");
  const [specBusy, setSpecBusy] = useState(false);
  const i = info.data;

  async function loadSpec(path: string) {
    setSpecBusy(true);
    try {
      const b = await api.aaBlob(path);
      setSpec(await b.text());
    } catch (e) {
      setSpec(api.errText(e));
    } finally {
      setSpecBusy(false);
    }
  }

  return (
    <AppShell title={tt("ap.range.title", "Practice app", "靶场应用")} subtitle={tt("ap.range.subtitle", "“Danwen Shop” is a small shopping app with known, switchable defects. Write flows against it, check that your tests catch the defects, and learn the device session without risking a real app.", "「但问商城」是一个带有已知、可切换缺陷的小购物应用。用它练习写流程、验证测试能不能发现缺陷、熟悉设备会话，不用拿真实应用冒险。")}>
      <div className="space-y-4">
        {info.error && <InlineAlert tone="danger">{info.error}</InlineAlert>}
        <div className="grid gap-4 lg:grid-cols-2">
          <Card className="space-y-3">
            <div className="flex items-center gap-2">
              <ShoppingBag className="h-5 w-5 text-primary" />
              <b>{tt("ap.range.android", "Android app", "Android 应用")}</b>
            </div>
            {!i ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : !i.available ? (
              <InlineAlert tone="info">{tt("ap.range.noApk", "This deployment ships no practice APK.", "这个部署里没有带靶场应用安装包。")}</InlineAlert>
            ) : (
              <>
                <div className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
                  <span className="text-muted-foreground">{tt("ap.range.package", "Package", "包名")}</span>
                  <span className="font-mono">{i.package}</span>
                  <span className="text-muted-foreground">{tt("ap.range.version", "Version", "版本")}</span>
                  <span>
                    {i.version} · {fmtSize(i.size)}
                  </span>
                  <span className="text-muted-foreground">{tt("ap.range.minAndroid", "Requires", "最低系统")}</span>
                  <span>Android {i.min_android}+</span>
                  <span className="text-muted-foreground">SHA-256</span>
                  <span className="break-all font-mono text-[11px]">{i.sha256}</span>
                  <span className="text-muted-foreground">{tt("ap.range.scenes", "Scenes", "场景")}</span>
                  <span className="font-mono text-xs">{(i.scenes || []).join(" · ")}</span>
                </div>
                <p className="text-xs text-muted-foreground">{tt("ap.range.howScene", "Switch the scene at the bottom of the login page, or launch with the argument scene=s1. s0 has no defects; the others switch on different ones (switching wipes the app data). Test accounts: demo / demo123, locked / demo123. Device sessions install the app automatically.", "在登录页底部「测试场景」切换，或者启动时带参数 scene=s1。s0 没有缺陷，其他场景打开不同的缺陷（切换会清空应用数据）。测试账号：demo / demo123，locked / demo123。设备会话会自动装好应用。")}</p>
                <div className="flex flex-wrap gap-2">
                  <a href={api.rangeApkUrl()} className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-sm text-primary-foreground">
                    <Download className="h-4 w-4" />
                    {tt("ap.range.download", "Download APK", "下载安装包")}
                  </a>
                  <Button variant="secondary" onClick={() => void loadSpec("/v1/range/mobile/spec")}>
                    <FileText className="h-4 w-4" />
                    {tt("ap.range.spec", "Requirements", "需求说明")}
                  </Button>
                </div>
              </>
            )}
          </Card>
          <Card className="space-y-3">
            <div className="flex items-center gap-2">
              <ExternalLink className="h-5 w-5 text-primary" />
              <b>{tt("ap.range.web", "Web shop (same rules)", "网页版商城（同一套规则）")}</b>
            </div>
            <p className="text-xs text-muted-foreground">{tt("ap.range.webHint", "The web version follows the same requirements, handy for comparing behaviour or for web automation. Each scene keeps its own cart and orders per browser.", "网页版遵循同一份需求，方便对照行为，也可以给 Web 自动化练手。每个场景按浏览器各自保存购物车和订单。")}</p>
            <div className="flex flex-wrap gap-2">
              {WEB_SCENES.map((s) => (
                <a key={s} href={`${AA_BASE}/range/${s}/`} target="_blank" rel="noreferrer" className="rounded-md border border-border px-3 py-1 font-mono text-sm hover:bg-muted">
                  {s}
                </a>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">{tt("ap.range.login", "Test accounts: demo / demo123 (normal), locked / demo123 (locked).", "测试账号：demo / demo123（正常），locked / demo123（已锁定）。")}</p>
            <Button variant="secondary" onClick={() => void loadSpec("/range/spec")}>
              <FileText className="h-4 w-4" />
              {tt("ap.range.spec", "Requirements", "需求说明")}
            </Button>
          </Card>
        </div>
        {specBusy && <Loader2 className="h-4 w-4 animate-spin" />}
        {spec && <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-xl border border-border bg-muted/30 p-4 text-xs">{spec}</pre>}
      </div>
    </AppShell>
  );
}
