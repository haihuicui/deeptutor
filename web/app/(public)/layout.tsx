import type { Metadata } from "next";

/**
 * Public route group: pages reachable without an account (the product
 * showcase). Auth is enforced client-side by `apiFetch`'s 401 gate, and this
 * page issues no API calls, so anonymous visitors simply render it.
 */
export const metadata: Metadata = {
  title: "但问智能 · 平台能力",
  description:
    "企业级智能体测试平台:需求进,用例出 —— 五段式 AI 流水线、可溯源测试点、20+ IM 渠道、8 大知识引擎。",
};

export default function PublicLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // globals.css pins `html, body { overflow: hidden }` for the app shell, so
  // every route group owns its scroll container — marketing pages included.
  return (
    <div className="h-dvh overflow-y-auto overscroll-contain bg-[var(--background)]">
      {children}
    </div>
  );
}
