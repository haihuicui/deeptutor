"use client";

import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import type { WikiSpaceDetail } from "@/lib/wiki-api";
import {
  WIKI_KIND_ACCENT,
  type WikiPage,
  type WikiPageKind,
} from "@/lib/wiki-types";

export function PagesPanel({
  detail,
  onRead,
}: {
  detail: WikiSpaceDetail | null;
  onRead: (page: WikiPage) => void;
}) {
  const { t } = useTranslation();
  const pages = detail?.pages ?? [];
  return (
    <div className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-border bg-card">
      <div className="border-b border-border px-4 py-3">
        <p className="text-sm font-medium text-foreground">
          {t("wiki.pages", { defaultValue: "Wiki pages" })}
          <span className="ml-1.5 text-xs font-normal text-muted-foreground">
            ({pages.length})
          </span>
        </p>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {pages.length === 0 ? (
          <p className="py-8 text-center text-xs text-muted-foreground">
            {t("wiki.noPages", { defaultValue: "No pages yet. Import documents, then click \"Build Wiki\"." })}
          </p>
        ) : (
          <ul className="space-y-1.5">
            {pages.map((page) => (
              <li key={page.id}>
                <button
                  type="button"
                  onClick={() => onRead(page)}
                  className="flex w-full items-center gap-2.5 rounded-xl border border-border/60 px-3 py-2.5 text-left transition-colors hover:bg-muted"
                >
                  <span
                    aria-hidden
                    className={cn(
                      "h-2.5 w-2.5 shrink-0 rounded-full",
                      WIKI_KIND_ACCENT[page.page_kind as WikiPageKind] ?? "bg-muted-foreground",
                    )}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-foreground">
                      {page.title}
                    </span>
                    <span className="text-[10px] text-muted-foreground">
                      {t(`wiki.kind.${page.page_kind}`, { defaultValue: page.page_kind })}
                      {` · v${page.version}`}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
