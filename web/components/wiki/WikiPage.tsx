"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpenText,
  Loader2,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, ConfirmDialog, EmptyState, InlineAlert, Skeleton, StatusChip } from "@/shared/ui";
import {
  deleteWikiSpace,
  getWikiSpace,
  listWikiSpaces,
  startWikiBuild,
  type WikiBuildHandle,
  type WikiSpaceDetail,
} from "@/lib/wiki-api";
import { type WikiPage, type WikiSpace } from "@/lib/wiki-types";
import { CreateSpaceDialog } from "./CreateSpaceDialog";
import { DocumentsPanel } from "./DocumentsPanel";
import { PageReader } from "./PageReader";
import { PagesPanel } from "./PagesPanel";

function spaceStatusTone(status: string): "success" | "info" | "danger" | "neutral" {
  switch (status) {
    case "ready":
      return "success";
    case "building":
      return "info";
    case "failed":
      return "danger";
    default:
      return "neutral";
  }
}

/**
 * `/wiki` — LLM-Wiki spaces: import requirement documents, digest them into
 * structured wiki pages (overview / module / rule / glossary / scenario),
 * and read/edit the result. Wiki spaces mount as the ``llm_wiki`` source in
 * the test-design workbench.
 */
export default function WikiPage() {
  const { t } = useTranslation();
  const [spaces, setSpaces] = useState<WikiSpace[]>([]);
  const [activeId, setActiveId] = useState("");
  const [detail, setDetail] = useState<WikiSpaceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [creating, setCreating] = useState(false);
  const [reading, setReading] = useState<WikiPage | null>(null);
  const [building, setBuilding] = useState(false);
  const [buildNote, setBuildNote] = useState("");
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const buildRef = useRef<WikiBuildHandle | null>(null);

  const loadSpaces = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const list = await listWikiSpaces();
      setSpaces(list);
      setActiveId((cur) => cur || list[0]?.id || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSpaces();
  }, [loadSpaces]);

  const loadDetail = useCallback(async () => {
    if (!activeId) {
      setDetail(null);
      return;
    }
    try {
      setDetail(await getWikiSpace(activeId));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [activeId]);

  const space = detail?.space ?? spaces.find((s) => s.id === activeId) ?? null;

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  // Poll while the space is building (the registry-owned task keeps running
  // server-side even if this page was re-opened mid-build).
  useEffect(() => {
    if (space?.status !== "building") return;
    const timer = setInterval(() => {
      void loadDetail();
      void loadSpaces();
    }, 5000);
    return () => clearInterval(timer);
  }, [space?.status, loadDetail, loadSpaces]);

  useEffect(
    () => () => {
      buildRef.current?.close();
    },
    [],
  );

  const handleDeleteSpace = useCallback(async () => {
    if (!activeId) return;
    setDeleteBusy(true);
    try {
      await deleteWikiSpace(activeId);
      setConfirmingDelete(false);
      setActiveId("");
      setDetail(null);
      await loadSpaces();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeleteBusy(false);
    }
  }, [activeId, loadSpaces]);

  const handleBuild = useCallback(() => {
    if (!activeId || building) return;
    setBuilding(true);
    setBuildNote("");
    setError("");
    buildRef.current = startWikiBuild(activeId, {
      onPage: (page, index, total) =>
        setBuildNote(
          t("wiki.buildProgress", {
            defaultValue: "Generated {{done}}/{{total}} pages: {{title}}",
            done: index + 1,
            total,
            title: page.title,
          }),
        ),
      onComplete: () => {
        setBuilding(false);
        setBuildNote(t("wiki.buildDone", { defaultValue: "Build complete." }));
        void loadDetail();
        void loadSpaces();
      },
      onError: (message) => {
        setBuilding(false);
        setError(message);
        void loadSpaces();
      },
    });
  }, [activeId, building, t, loadDetail, loadSpaces]);


  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <header className="flex flex-wrap items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <BookOpenText className="h-5 w-5" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold text-foreground">
            {t("wiki.title", { defaultValue: "Knowledge Wiki" })}
          </h1>
          <p className="text-xs text-muted-foreground">
            {t("wiki.subtitle", {
              defaultValue: "Import requirements documents and let the AI digest them into a structured Wiki — the knowledge source for test design.",
            })}
          </p>
        </div>
        <Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
          {t("wiki.newSpace", { defaultValue: "New space" })}
        </Button>
      </header>

      {error && <InlineAlert tone="danger">{error}</InlineAlert>}

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(240px,300px)_1fr]">
        {/* Left: space list */}
        <aside className="min-h-0 space-y-2 overflow-y-auto rounded-2xl border border-border bg-card p-3">
          {loading && spaces.length === 0 ? (
            <div className="space-y-2" aria-busy="true">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="rounded-xl px-3 py-2.5">
                  <Skeleton className="mb-1.5 h-4 w-2/3" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              ))}
            </div>
          ) : spaces.length === 0 ? (
            <EmptyState
              compact
              icon={<BookOpenText className="h-7 w-7" aria-hidden />}
              title={t("wiki.empty", { defaultValue: "No Wiki spaces yet" })}
              description={t("wiki.emptyHint", {
                defaultValue: "Create a space and import requirements documents to build a knowledge Wiki.",
              })}
            />
          ) : (
            spaces.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveId(item.id)}
                className={cn(
                  "w-full rounded-xl px-3 py-2.5 text-left transition-colors",
                  item.id === activeId
                    ? "bg-primary/10 text-primary"
                    : "text-foreground hover:bg-muted",
                )}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium">{item.name}</span>
                  <StatusChip tone={spaceStatusTone(item.status)}>
                    {t(`wiki.status.${item.status}`, { defaultValue: item.status })}
                  </StatusChip>
                </span>
                <span className="mt-0.5 block text-[11px] text-muted-foreground">
                  {t("wiki.spaceMeta", {
                    defaultValue: "{{docs}} documents · {{pages}} pages",
                    docs: item.document_count ?? 0,
                    pages: item.page_count ?? 0,
                  })}
                </span>
              </button>
            ))
          )}
        </aside>

        {/* Right: space detail */}
        <section className="flex min-h-0 flex-col gap-3 overflow-hidden">
          {!space ? (
            <EmptyState
              icon={<BookOpenText className="h-8 w-8" aria-hidden />}
              title={t("wiki.noSelection", { defaultValue: "Select a Wiki space" })}
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-card px-4 py-3">
                <div className="min-w-0 flex-1">
                  <h2 className="truncate text-sm font-semibold text-foreground">{space.name}</h2>
                  {space.description && (
                    <p className="truncate text-xs text-muted-foreground">{space.description}</p>
                  )}
                  {space.status === "failed" && space.error && (
                    <p className="mt-1 text-xs text-destructive">{space.error}</p>
                  )}
                </div>
                {building && (
                  <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                    {buildNote || t("wiki.building", { defaultValue: "Building…" })}
                  </span>
                )}
                {!building && buildNote && (
                  <span className="text-xs text-success-foreground">{buildNote}</span>
                )}
                <Button
                  size="sm"
                  icon={<Sparkles className="h-4 w-4" />}
                  disabled={building || (detail?.documents.length ?? 0) === 0}
                  onClick={handleBuild}
                >
                  {(detail?.pages.length ?? 0) > 0
                    ? t("wiki.rebuild", { defaultValue: "Rebuild Wiki" })
                    : t("wiki.build", { defaultValue: "Build Wiki" })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<RefreshCw className="h-4 w-4" />}
                  onClick={() => void loadDetail()}
                >
                  {t("Refresh", { defaultValue: "Refresh" })}
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  icon={<Trash2 className="h-4 w-4" />}
                  onClick={() => setConfirmingDelete(true)}
                >
                  {t("Delete", { defaultValue: "Delete" })}
                </Button>
              </div>

              {reading ? (
                <PageReader
                  page={reading}
                  onBack={() => setReading(null)}
                  onSaved={async (page) => {
                    setReading(page);
                    await loadDetail();
                  }}
                />
              ) : (
                <div className="grid min-h-0 flex-1 gap-3 overflow-hidden lg:grid-cols-[minmax(260px,340px)_1fr]">
                  <DocumentsPanel
                    detail={detail}
                    onChanged={() => void loadDetail()}
                    onError={setError}
                  />
                  <PagesPanel detail={detail} onRead={setReading} />
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {creating && (
        <CreateSpaceDialog
          onClose={() => setCreating(false)}
          onCreated={async (id) => {
            setCreating(false);
            await loadSpaces();
            setActiveId(id);
          }}
        />
      )}

      {/* Space delete — wipes the space, its documents and every wiki page. */}
      <ConfirmDialog
        open={confirmingDelete}
        title={t("wiki.confirmDeleteSpaceTitle", { defaultValue: "Delete Wiki space" })}
        confirmLabel={t("Delete", { defaultValue: "Delete" })}
        tone="danger"
        busy={deleteBusy}
        onConfirm={() => void handleDeleteSpace()}
        onCancel={() => setConfirmingDelete(false)}
      >
        {t("wiki.confirmDeleteSpaceBody", {
          defaultValue:
            "This will permanently delete the space \"{{name}}\" along with all its source documents and Wiki pages. This cannot be undone.",
          name: space?.name ?? "",
        })}
      </ConfirmDialog>

    </div>
  );
}
