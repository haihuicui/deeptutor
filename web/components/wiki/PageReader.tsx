"use client";

import { useEffect, useState } from "react";
import { Loader2, Pencil } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, FORM_INPUT_CLASS, InlineAlert, Skeleton, StatusChip } from "@/shared/ui";
import { getWikiPage, updateWikiPage } from "@/lib/wiki-api";
import {
  WIKI_KIND_ACCENT,
  type WikiPage,
  type WikiPageKind,
} from "@/lib/wiki-types";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";

export function PageReader({
  page,
  onBack,
  onSaved,
}: {
  page: WikiPage;
  onBack: () => void;
  onSaved: (page: WikiPage) => Promise<void>;
}) {
  const { t } = useTranslation();
  // The space-detail listing omits page bodies — fetch the full page on open.
  const [full, setFull] = useState<WikiPage>(page);
  const [loading, setLoading] = useState(page.content_md == null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(page.content_md ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    void getWikiPage(page.id)
      .then((fullPage) => {
        if (cancelled) return;
        setFull(fullPage);
        setDraft(fullPage.content_md ?? "");
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [page.id]);

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const updated = await updateWikiPage(page.id, { content_md: draft });
      await onSaved(updated);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-border bg-card">
      <header className="flex items-center gap-2 border-b border-border px-4 py-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          {t("wiki.backToPages", { defaultValue: "Back to page list" })}
        </button>
        <span
          aria-hidden
          className={cn(
            "h-2.5 w-2.5 rounded-full",
            WIKI_KIND_ACCENT[full.page_kind as WikiPageKind] ?? "bg-muted-foreground",
          )}
        />
        <h2 className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground">
          {full.title}
        </h2>
        <StatusChip tone="neutral">
          {t(`wiki.kind.${full.page_kind}`, { defaultValue: full.page_kind })}
        </StatusChip>
        <span className="text-[10px] text-muted-foreground">{`v${full.version}`}</span>
        {editing ? (
          <>
            <Button variant="secondary" size="sm" onClick={() => setEditing(false)}>
              {t("Cancel", { defaultValue: "Cancel" })}
            </Button>
            <Button size="sm" disabled={busy} onClick={() => void save()}>
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : t("Save", { defaultValue: "Save" })}
            </Button>
          </>
        ) : (
          <Button
            variant="secondary"
            size="sm"
            icon={<Pencil className="h-3.5 w-3.5" />}
            disabled={loading}
            onClick={() => {
              setDraft(full.content_md ?? "");
              setEditing(true);
            }}
          >
            {t("Edit", { defaultValue: "Edit" })}
          </Button>
        )}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
        {loading ? (
          <div className="mx-auto max-w-3xl space-y-3" aria-busy="true">
            <Skeleton className="h-5 w-1/3" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-5/6" />
            <Skeleton className="h-3 w-2/3" />
          </div>
        ) : editing ? (
          <div className="space-y-3">
            <textarea
              className={cn(FORM_INPUT_CLASS, "min-h-[50vh] resize-y font-mono text-xs")}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
            {error && <InlineAlert tone="danger">{error}</InlineAlert>}
          </div>
        ) : (
          <div className="mx-auto max-w-3xl text-sm">
            <RichMarkdownRenderer content={full.content_md ?? ""} />
            {error && <InlineAlert tone="danger">{error}</InlineAlert>}
          </div>
        )}
      </div>
    </div>
  );
}
