"use client";

import { useRef, useState, type ChangeEvent } from "react";
import { FileText, Loader2, Trash2, Upload } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, ConfirmDialog, FORM_INPUT_CLASS } from "@/shared/ui";
import {
  addWikiDocument,
  deleteWikiDocument,
  type WikiSpaceDetail,
} from "@/lib/wiki-api";

const DOC_ACCEPT = ".pdf,.docx,.xlsx,.pptx,.epub,.txt,.md,.csv,.json";
const MAX_DOC_BYTES = 10 * 1024 * 1024;

export function DocumentsPanel({
  detail,
  onChanged,
  onError,
}: {
  detail: WikiSpaceDetail | null;
  onChanged: () => void;
  onError: (message: string) => void;
}) {
  const { t } = useTranslation();
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState("");
  const [pasteName, setPasteName] = useState("");
  const [busy, setBusy] = useState(false);

  const upload = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!detail) return;
    for (const file of files) {
      if (file.size > MAX_DOC_BYTES) {
        // Never skip silently — the user must know a file was rejected.
        onError(
          t("wiki.docTooLarge", {
            defaultValue: "\"{{name}}\" exceeds the 10MB limit and was skipped.",
            name: file.name,
          }),
        );
        continue;
      }
      const reader = new FileReader();
      reader.onload = () => {
        void (async () => {
          const result = typeof reader.result === "string" ? reader.result : "";
          const comma = result.indexOf(",");
          try {
            await addWikiDocument(detail.space.id, {
              filename: file.name,
              mime_type: file.type || "application/octet-stream",
              content_base64: comma >= 0 ? result.slice(comma + 1) : result,
            });
            onChanged();
          } catch (err) {
            onError(err instanceof Error ? err.message : String(err));
          }
        })();
      };
      reader.readAsDataURL(file);
    }
  };

  const paste = async () => {
    if (!detail || !pasteText.trim()) return;
    setBusy(true);
    try {
      await addWikiDocument(detail.space.id, {
        filename: pasteName.trim() || "pasted.txt",
        content_text: pasteText.trim(),
      });
      setPasteText("");
      setPasteName("");
      setPasteOpen(false);
      onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const [pendingRemoveId, setPendingRemoveId] = useState<number | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);

  const confirmRemove = async () => {
    if (pendingRemoveId == null) return;
    setRemoveBusy(true);
    try {
      await deleteWikiDocument(pendingRemoveId);
      setPendingRemoveId(null);
      onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setRemoveBusy(false);
    }
  };

  const documents = detail?.documents ?? [];
  return (
    <div className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-border bg-card">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <p className="flex-1 text-sm font-medium text-foreground">
          {t("wiki.documents", { defaultValue: "Source documents" })}
          <span className="ml-1.5 text-xs font-normal text-muted-foreground">
            ({documents.length})
          </span>
        </p>
        <Button
          size="sm"
          variant="secondary"
          icon={<Upload className="h-3.5 w-3.5" />}
          onClick={() => fileRef.current?.click()}
        >
          {t("wiki.upload", { defaultValue: "Upload" })}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          icon={<FileText className="h-3.5 w-3.5" />}
          onClick={() => setPasteOpen((v) => !v)}
        >
          {t("wiki.paste", { defaultValue: "Paste text" })}
        </Button>
        <input
          ref={fileRef}
          type="file"
          multiple
          accept={DOC_ACCEPT}
          className="hidden"
          onChange={(e) => void upload(e)}
        />
      </div>
      {pasteOpen && (
        <div className="space-y-2 border-b border-border px-4 py-3">
          <input
            className={FORM_INPUT_CLASS}
            placeholder={t("wiki.pasteName", { defaultValue: "Document name (optional)" })}
            value={pasteName}
            onChange={(e) => setPasteName(e.target.value)}
          />
          <textarea
            className={cn(FORM_INPUT_CLASS, "min-h-24 resize-y")}
            placeholder={t("wiki.pastePlaceholder", {
              defaultValue: "Paste the full requirements document…",
            })}
            value={pasteText}
            onChange={(e) => setPasteText(e.target.value)}
          />
          <div className="flex justify-end">
            <Button size="sm" disabled={busy || !pasteText.trim()} onClick={() => void paste()}>
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : t("wiki.addDocument", { defaultValue: "Add" })}
            </Button>
          </div>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {documents.length === 0 ? (
          <p className="py-8 text-center text-xs text-muted-foreground">
            {t("wiki.noDocuments", { defaultValue: "No documents yet. Upload or paste requirements documents, then start a build." })}
          </p>
        ) : (
          <ul className="space-y-1.5">
            {documents.map((doc) => (
              <li
                key={doc.id}
                className="flex items-center gap-2 rounded-xl border border-border/60 px-3 py-2"
              >
                <FileText className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-foreground">
                    {doc.filename}
                  </span>
                  <span className="text-[10px] text-muted-foreground">
                    {t("wiki.docChars", {
                      defaultValue: "{{count}} chars",
                      count: doc.char_count,
                    })}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => setPendingRemoveId(doc.id)}
                  className="rounded-lg p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                  aria-label={t("Delete", { defaultValue: "Delete" })}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ConfirmDialog
        open={pendingRemoveId !== null}
        title={t("wiki.confirmRemoveDocTitle", { defaultValue: "Delete source document" })}
        confirmLabel={t("Delete", { defaultValue: "Delete" })}
        tone="danger"
        busy={removeBusy}
        onConfirm={() => void confirmRemove()}
        onCancel={() => setPendingRemoveId(null)}
      >
        {t("wiki.confirmRemoveDocBody", {
          defaultValue: "The document will be removed from this space. Already-generated Wiki pages are unaffected, but the next rebuild will lose this source.",
        })}
      </ConfirmDialog>
    </div>
  );
}
