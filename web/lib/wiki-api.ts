/**
 * LLM-Wiki API client — REST wrappers for spaces / documents / pages plus
 * the WebSocket digest-build client. Mirrors ``deeptutor/api/routers/wiki.py``.
 */

import { apiFetch } from "@/shared/api/client";
import { startTaskSocket } from "@/lib/ws-task-client";
import type { WikiDocument, WikiPage, WikiSpace } from "@/lib/wiki-types";

// ---------------------------------------------------------------------------
// REST: spaces
// ---------------------------------------------------------------------------

export async function listWikiSpaces(): Promise<WikiSpace[]> {
  const res = await apiFetch("/api/wiki/spaces");
  if (!res.ok) throw new Error(`list wiki spaces failed: ${res.status}`);
  const data = (await res.json()) as { spaces: WikiSpace[] };
  return data.spaces;
}

export async function createWikiSpace(input: {
  name: string;
  description?: string;
  language?: string;
}): Promise<WikiSpace> {
  const res = await apiFetch("/api/wiki/spaces", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(`create wiki space failed: ${res.status}`);
  return res.json();
}

export interface WikiSpaceDetail {
  space: WikiSpace;
  documents: WikiDocument[];
  pages: WikiPage[];
}

export async function getWikiSpace(spaceId: string): Promise<WikiSpaceDetail> {
  const res = await apiFetch(`/api/wiki/spaces/${encodeURIComponent(spaceId)}`);
  if (!res.ok) throw new Error(`get wiki space failed: ${res.status}`);
  return res.json();
}

export async function deleteWikiSpace(spaceId: string): Promise<boolean> {
  const res = await apiFetch(`/api/wiki/spaces/${encodeURIComponent(spaceId)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`delete wiki space failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

// ---------------------------------------------------------------------------
// REST: documents
// ---------------------------------------------------------------------------

export interface AddWikiDocumentInput {
  filename?: string;
  mime_type?: string;
  content_text?: string;
  content_base64?: string;
}

export async function addWikiDocument(
  spaceId: string,
  input: AddWikiDocumentInput,
): Promise<{ id: number | null; duplicate: boolean }> {
  const res = await apiFetch(
    `/api/wiki/spaces/${encodeURIComponent(spaceId)}/documents`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
  );
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`add wiki document failed: ${res.status} ${detail}`);
  }
  return res.json();
}

export async function deleteWikiDocument(documentId: number): Promise<boolean> {
  const res = await apiFetch(`/api/wiki/documents/${documentId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`delete wiki document failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

// ---------------------------------------------------------------------------
// REST: pages
// ---------------------------------------------------------------------------

export async function getWikiPage(pageId: number): Promise<WikiPage> {
  const res = await apiFetch(`/api/wiki/pages/${pageId}`);
  if (!res.ok) throw new Error(`get wiki page failed: ${res.status}`);
  return res.json();
}

export async function updateWikiPage(
  pageId: number,
  fields: { title?: string; content_md?: string },
): Promise<WikiPage> {
  const res = await apiFetch(`/api/wiki/pages/${pageId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });
  if (!res.ok) throw new Error(`update wiki page failed: ${res.status}`);
  const data = (await res.json()) as { page: WikiPage };
  return data.page;
}

export async function deleteWikiPage(pageId: number): Promise<boolean> {
  const res = await apiFetch(`/api/wiki/pages/${pageId}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`delete wiki page failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

// ---------------------------------------------------------------------------
// WS: digest build
// ---------------------------------------------------------------------------

export interface WikiBuildEvent {
  type: string;
  stage?: string;
  content?: string;
  page?: WikiPage;
  index?: number;
  total?: number;
  pages_written?: number;
  pages_removed?: number;
  documents?: number;
}

export interface WikiBuildHandlers {
  onStage?: (stage: string, state: "start" | "end") => void;
  onPage?: (page: WikiPage, index: number, total: number) => void;
  onNotice?: (message: string) => void;
  onSummary?: (summary: WikiBuildEvent) => void;
  onComplete?: () => void;
  onError?: (message: string) => void;
}

export interface WikiBuildHandle {
  close: () => void;
}

/** Start a digest build over ``/ws/wiki/build``. */
export function startWikiBuild(
  spaceId: string,
  handlers: WikiBuildHandlers,
): WikiBuildHandle {
  return startTaskSocket<WikiBuildEvent>({
    path: "/ws/wiki/build",
    request: { space_id: spaceId },
    timeoutMessage: "Build timed out. Please try again.",
    defaultErrorMessage: "Build failed.",
    onComplete: handlers.onComplete,
    onError: handlers.onError,
    onEvent: (event, finalize) => {
      switch (event.type) {
        case "stage_start":
          handlers.onStage?.(event.stage ?? "", "start");
          break;
        case "stage_end":
          handlers.onStage?.(event.stage ?? "", "end");
          break;
        case "page":
          if (event.page) handlers.onPage?.(event.page, event.index ?? 0, event.total ?? 0);
          break;
        case "progress":
          if (event.content) handlers.onNotice?.(event.content);
          break;
        case "build_summary":
          handlers.onSummary?.(event);
          break;
        case "complete":
          finalize("complete");
          break;
        case "error":
          finalize("error", event.content);
          break;
        default:
          break;
      }
    },
  });
}
