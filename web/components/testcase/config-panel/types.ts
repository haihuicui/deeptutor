import type { CasePriority, TestCaseType } from "@/lib/testcase-types";
import type { SelectedRecord } from "@/lib/notebook-selection-types";
import type { SelectedReadingReference } from "@/lib/reading-references";
import type { SelectedQuestionEntry } from "@/components/chat/QuestionBankPicker";
import type { SelectedBookReference } from "@/lib/book-references";
import type { SelectedHistorySession } from "@/components/chat/HistorySessionPicker";

export interface TestcaseAttachment {
  filename: string;
  content_base64: string;
  mime_type: string;
}

export interface TestcaseFormConfig {
  /** review: extract test points first (human gate); direct: one-shot. */
  mode: "review" | "direct";
  objective: string;
  requirementText: string;
  openapiText: string;
  existingCasesText: string;
  kbNames: string[];
  wikiSpaceIds: string[];
  notebookRecords: SelectedRecord[];
  readingReferences: SelectedReadingReference[];
  questionEntries: SelectedQuestionEntry[];
  bookReferences: SelectedBookReference[];
  /** Chat history + imported agent conversations, de-duped by sessionId. */
  historySessions: SelectedHistorySession[];
  attachments: TestcaseAttachment[];
  /** true → let the pipeline size the batch (count is sent as 0). */
  countAuto: boolean;
  count: number;
  caseTypes: TestCaseType[];
  perTypeCounts: Partial<Record<TestCaseType, number>>;
  priority: "" | CasePriority;
}

export const DEFAULT_FORM_CONFIG: TestcaseFormConfig = {
  mode: "review",
  objective: "",
  requirementText: "",
  openapiText: "",
  existingCasesText: "",
  kbNames: [],
  wikiSpaceIds: [],
  notebookRecords: [],
  readingReferences: [],
  questionEntries: [],
  bookReferences: [],
  historySessions: [],
  attachments: [],
  countAuto: true,
  count: 10,
  caseTypes: ["functional", "boundary", "exception", "scenario", "api"],
  perTypeCounts: {},
  priority: "",
};

export type PickerKind =
  | "history"
  | "agents"
  | "book"
  | "reading"
  | "notebook"
  | "question";

export type ConfigPatch = (partial: Partial<TestcaseFormConfig>) => void;
