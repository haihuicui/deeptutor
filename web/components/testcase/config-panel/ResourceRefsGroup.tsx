"use client";

import { useEffect, useRef, type ChangeEvent } from "react";
import {
  BookMarked,
  BookOpen,
  Bot,
  ClipboardList,
  History,
  Layers,
  Paperclip,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { RemovableChip, SourceButton, SourceGroup } from "./shared";
import type {
  ConfigPatch,
  PickerKind,
  TestcaseAttachment,
  TestcaseFormConfig,
} from "./types";

const ATTACHMENT_ACCEPT = ".pdf,.docx,.xlsx,.pptx,.epub,.txt,.md,.csv,.json";
const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;

export function ResourceRefsGroup({
  value,
  disabled,
  onPatch,
  onChange,
  onOpenPicker,
}: {
  value: TestcaseFormConfig;
  disabled?: boolean;
  onPatch: ConfigPatch;
  onChange: (next: TestcaseFormConfig) => void;
  onOpenPicker: (kind: PickerKind) => void;
}) {
  const { t } = useTranslation();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // FileReader resolves asynchronously — mirror the latest config so each
  // onload appends to fresh state instead of a stale render closure.
  const valueRef = useRef(value);
  useEffect(() => {
    valueRef.current = value;
  }, [value]);

  const handleFiles = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    // Reset so picking the same file twice still fires onChange.
    event.target.value = "";
    for (const file of files) {
      if (file.size > MAX_ATTACHMENT_BYTES) {
        console.warn(
          `[testcase] attachment skipped (>10MB): ${file.name} (${file.size} bytes)`,
        );
        continue;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const result = typeof reader.result === "string" ? reader.result : "";
        const comma = result.indexOf(",");
        const contentBase64 = comma >= 0 ? result.slice(comma + 1) : result;
        const attachment: TestcaseAttachment = {
          filename: file.name,
          content_base64: contentBase64,
          mime_type: file.type || "application/octet-stream",
        };
        onChange({
          ...valueRef.current,
          attachments: [...valueRef.current.attachments, attachment],
        });
      };
      reader.readAsDataURL(file);
    }
  };

  // Notebook records collapse to one chip per notebook.
  const notebookChips: Array<{ notebookId: string; name: string; count: number }> = [];
  {
    const groups = new Map<string, { name: string; count: number }>();
    for (const record of value.notebookRecords) {
      const group = groups.get(record.notebookId);
      if (group) group.count += 1;
      else groups.set(record.notebookId, { name: record.notebookName, count: 1 });
    }
    for (const [notebookId, group] of groups) {
      notebookChips.push({ notebookId, ...group });
    }
  }

  const hasChips =
    value.attachments.length > 0 ||
    value.historySessions.length > 0 ||
    value.bookReferences.length > 0 ||
    value.readingReferences.length > 0 ||
    value.notebookRecords.length > 0 ||
    value.questionEntries.length > 0;

  const removeLabel = t("testcase.ref.remove", { defaultValue: "Remove" });

  return (
    <SourceGroup
      title={t("testcase.sourceGroup.resources", { defaultValue: "Resource Center References & Attachments" })}
      count={
        value.attachments.length +
        value.historySessions.length +
        value.bookReferences.length +
        value.readingReferences.length +
        value.notebookRecords.length +
        value.questionEntries.length
      }
    >
    {/* References — same pickers as the chat composer */}
    <fieldset className="rounded-xl border border-input px-3 py-2">
      <legend className="px-1 text-xs text-muted-foreground">
        {t("testcase.source.references", { defaultValue: "References" })}
      </legend>
      <div className="flex flex-wrap gap-1.5">
        <SourceButton
          icon={Paperclip}
          label={t("testcase.ref.attachment", { defaultValue: "Upload Attachment" })}
          disabled={disabled}
          onClick={() => fileInputRef.current?.click()}
        />
        <SourceButton
          icon={History}
          label={t("testcase.ref.chatHistory", { defaultValue: "Chat History" })}
          disabled={disabled}
          onClick={() => onOpenPicker("history")}
        />
        <SourceButton
          icon={Bot}
          label={t("testcase.ref.agentHistory", { defaultValue: "Agent History" })}
          disabled={disabled}
          onClick={() => onOpenPicker("agents")}
        />
        <SourceButton
          icon={BookOpen}
          label={t("testcase.ref.book", { defaultValue: "Book" })}
          disabled={disabled}
          onClick={() => onOpenPicker("book")}
        />
        <SourceButton
          icon={BookMarked}
          label={t("testcase.ref.reading", { defaultValue: "Reading" })}
          disabled={disabled}
          onClick={() => onOpenPicker("reading")}
        />
        <SourceButton
          icon={Layers}
          label={t("testcase.ref.notebook", { defaultValue: "Notebook" })}
          disabled={disabled}
          onClick={() => onOpenPicker("notebook")}
        />
        <SourceButton
          icon={ClipboardList}
          label={t("testcase.ref.questionBank", { defaultValue: "Question Bank" })}
          disabled={disabled}
          onClick={() => onOpenPicker("question")}
        />
      </div>
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept={ATTACHMENT_ACCEPT}
        className="hidden"
        onChange={handleFiles}
      />

      {hasChips && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {value.attachments.map((attachment, index) => (
            <RemovableChip
              key={`attachment:${attachment.filename}:${index}`}
              label={attachment.filename}
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  attachments: value.attachments.filter((_, i) => i !== index),
                })
              }
            />
          ))}
          {value.historySessions.map((session) => (
            <RemovableChip
              key={`session:${session.sessionId}`}
              label={session.title}
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  historySessions: value.historySessions.filter(
                    (item) => item.sessionId !== session.sessionId,
                  ),
                })
              }
            />
          ))}
          {value.bookReferences.map((ref) => (
            <RemovableChip
              key={`book:${ref.bookId}`}
              label={`${ref.bookTitle} (${ref.pages.length})`}
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  bookReferences: value.bookReferences.filter(
                    (item) => item.bookId !== ref.bookId,
                  ),
                })
              }
            />
          ))}
          {value.readingReferences.map((ref) => (
            <RemovableChip
              key={`reading:${ref.materialId}:${ref.revision}`}
              label={`${ref.materialTitle} (${ref.units.length})`}
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  readingReferences: value.readingReferences.filter(
                    (item) =>
                      !(
                        item.materialId === ref.materialId &&
                        item.revision === ref.revision
                      ),
                  ),
                })
              }
            />
          ))}
          {notebookChips.map((chip) => (
            <RemovableChip
              key={`notebook:${chip.notebookId}`}
              label={`${chip.name} (${chip.count})`}
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  notebookRecords: value.notebookRecords.filter(
                    (record) => record.notebookId !== chip.notebookId,
                  ),
                })
              }
            />
          ))}
          {value.questionEntries.map((entry) => (
            <RemovableChip
              key={`question:${entry.id}`}
              label={
                entry.question.length > 24
                  ? `${entry.question.slice(0, 24)}…`
                  : entry.question
              }
              disabled={disabled}
              ariaLabel={removeLabel}
              onRemove={() =>
                onPatch({
                  questionEntries: value.questionEntries.filter(
                    (item) => item.id !== entry.id,
                  ),
                })
              }
            />
          ))}
        </div>
      )}
    </fieldset>
    </SourceGroup>
  );
}
