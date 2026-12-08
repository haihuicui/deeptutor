"use client";

import { memo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { GenerationSource } from "@/lib/testcase-types";
import { selectedReadingsToPayload } from "@/lib/reading-references";
import { selectedBooksToPayload } from "@/lib/book-references";
import {
  DEFAULT_FORM_CONFIG,
  type PickerKind,
  type TestcaseFormConfig,
} from "./config-panel/types";
import { ModeSection } from "./config-panel/ModeSection";
import { ObjectiveSection } from "./config-panel/ObjectiveSection";
import { TextSourcesGroup } from "./config-panel/TextSourcesGroup";
import { KnowledgeSourcesGroup } from "./config-panel/KnowledgeSourcesGroup";
import { ResourceRefsGroup } from "./config-panel/ResourceRefsGroup";
import { TypeMixSection } from "./config-panel/TypeMixSection";
import { CountPrioritySection } from "./config-panel/CountPrioritySection";
import { ConfigPickers } from "./config-panel/ConfigPickers";

export { DEFAULT_FORM_CONFIG };
export type { TestcaseAttachment, TestcaseFormConfig } from "./config-panel/types";

/** Assemble the WS request sources from the form state. */
export function buildSources(config: TestcaseFormConfig): GenerationSource[] {
  const sources: GenerationSource[] = [];
  if (config.requirementText.trim()) {
    sources.push({ kind: "requirement_text", payload: config.requirementText.trim() });
  }
  if (config.openapiText.trim()) {
    sources.push({ kind: "openapi", payload: config.openapiText.trim() });
  }
  if (config.existingCasesText.trim()) {
    sources.push({ kind: "existing_cases", payload: config.existingCasesText.trim() });
  }
  for (const kbName of config.kbNames) {
    sources.push({ kind: "knowledge_base", payload: kbName });
  }

  for (const spaceId of config.wikiSpaceIds) {
    sources.push({ kind: "llm_wiki", payload: { space_id: spaceId } });
  }

  // One source per notebook, carrying only the picked record ids.
  const notebookGroups = new Map<string, string[]>();
  for (const record of config.notebookRecords) {
    const ids = notebookGroups.get(record.notebookId) ?? [];
    ids.push(record.id);
    notebookGroups.set(record.notebookId, ids);
  }
  for (const [notebook_id, record_ids] of notebookGroups) {
    sources.push({ kind: "notebook", payload: { notebook_id, record_ids } });
  }

  for (const item of selectedReadingsToPayload(config.readingReferences)) {
    sources.push({
      kind: "reading_material",
      payload: {
        material_id: item.material_id,
        revision: item.revision,
        locators: item.locators,
      },
    });
  }

  if (config.questionEntries.length > 0) {
    sources.push({
      kind: "question_bank",
      payload: { entry_ids: config.questionEntries.map((entry) => entry.id) },
    });
  }

  for (const item of selectedBooksToPayload(config.bookReferences)) {
    sources.push({
      kind: "book",
      payload: { book_id: item.book_id, page_ids: item.page_ids },
    });
  }

  if (config.historySessions.length > 0) {
    sources.push({
      kind: "chat_history",
      payload: {
        session_ids: Array.from(
          new Set(config.historySessions.map((session) => session.sessionId)),
        ),
      },
    });
  }

  for (const attachment of config.attachments) {
    sources.push({
      kind: "attachment",
      payload: {
        filename: attachment.filename,
        content_base64: attachment.content_base64,
        mime_type: attachment.mime_type,
      },
    });
  }

  return sources;
}

interface TestcaseConfigPanelProps {
  value: TestcaseFormConfig;
  onChange: (next: TestcaseFormConfig) => void;
  disabled?: boolean;
}

/**
 * Guided generation form: objective + sources + type mix + count.
 * Reference sources reuse the chat home pickers (notebook records, reading
 * sections, question bank, books, history sessions, file attachments) so the
 * selection UX stays identical across surfaces.
 */
export const TestcaseConfigPanel = memo(function TestcaseConfigPanel({
  value,
  onChange,
  disabled = false,
}: TestcaseConfigPanelProps) {
  const { t } = useTranslation();
  const [openPicker, setOpenPicker] = useState<PickerKind | null>(null);

  const patch = (partial: Partial<TestcaseFormConfig>) =>
    onChange({ ...value, ...partial });

  const closePicker = () => setOpenPicker(null);

  return (
    <div className="space-y-5">
      {/* Generation mode */}
      <ModeSection mode={value.mode} disabled={disabled} onPatch={patch} />

      {/* Objective — always present (natural_language source) */}
      <ObjectiveSection objective={value.objective} disabled={disabled} onPatch={patch} />

      {/* Sources */}
      <section>
        <p className="mb-1.5 text-sm font-medium text-foreground">
          {t("testcase.sources", { defaultValue: "Generation Sources" })}
        </p>
        <p className="mb-2 text-xs text-muted-foreground">
          {t("testcase.sourcesHint", {
            defaultValue: "Sources can be combined: the richer the material, the better the cases fit reality.",
          })}
        </p>

        <div className="space-y-3">
          <TextSourcesGroup
            requirementText={value.requirementText}
            openapiText={value.openapiText}
            existingCasesText={value.existingCasesText}
            disabled={disabled}
            onPatch={patch}
          />

          <KnowledgeSourcesGroup
            kbNames={value.kbNames}
            wikiSpaceIds={value.wikiSpaceIds}
            disabled={disabled}
            onPatch={patch}
          />

          <ResourceRefsGroup
            value={value}
            disabled={disabled}
            onPatch={patch}
            onChange={onChange}
            onOpenPicker={setOpenPicker}
          />
        </div>
      </section>

      {/* Type mix */}
      <TypeMixSection caseTypes={value.caseTypes} disabled={disabled} onPatch={patch} />

      {/* Count (auto / fixed) + priority */}
      <CountPrioritySection
        countAuto={value.countAuto}
        count={value.count}
        priority={value.priority}
        disabled={disabled}
        onPatch={patch}
      />

      {/* Pickers — each re-seeds from the applied selection on open */}
      <ConfigPickers
        openPicker={openPicker}
        value={value}
        onClose={closePicker}
        onPatch={patch}
      />
    </div>
  );
});
