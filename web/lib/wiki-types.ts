/**
 * LLM-Wiki domain types — mirrors ``deeptutor/services/wiki/store.py`` and
 * the digest pipeline (``deeptutor/agents/wiki/pipeline.py``).
 */

export const WIKI_PAGE_KINDS = [
  "overview",
  "module",
  "rule",
  "glossary",
  "scenario",
] as const;
export type WikiPageKind = (typeof WIKI_PAGE_KINDS)[number];

export type WikiSpaceStatus = "empty" | "building" | "ready" | "failed";

export interface WikiSpace {
  id: string;
  name: string;
  description: string;
  language: string;
  status: WikiSpaceStatus | string;
  error?: string;
  document_count?: number;
  page_count?: number;
  created_at: number;
  updated_at: number;
}

export interface WikiDocument {
  id: number;
  space_id: string;
  filename: string;
  mime_type: string;
  char_count: number;
  created_at: number;
}

export interface WikiPage {
  id: number;
  space_id: string;
  page_key: string;
  title: string;
  page_kind: WikiPageKind | string;
  content_md?: string;
  source_doc_ids: number[];
  sort: number;
  version: number;
  created_at: number;
  updated_at: number;
}

/** Per-kind accent colors (static classes for Tailwind's JIT). */
export const WIKI_KIND_ACCENT: Record<WikiPageKind, string> = {
  overview: "bg-blue-500",
  module: "bg-emerald-500",
  rule: "bg-amber-500",
  glossary: "bg-violet-500",
  scenario: "bg-cyan-500",
};
