"use client";

import NotebookRecordPicker from "@/components/notebook/NotebookRecordPicker";
import ReadingReferencePicker from "@/components/chat/ReadingReferencePicker";
import QuestionBankPicker from "@/components/chat/QuestionBankPicker";
import BookReferencePicker from "@/components/chat/BookReferencePicker";
import HistorySessionPicker, {
  type SelectedHistorySession,
} from "@/components/chat/HistorySessionPicker";
import MyAgentsPicker from "@/components/chat/MyAgentsPicker";
import type { ConfigPatch, PickerKind, TestcaseFormConfig } from "./types";

/** Merge newly applied sessions into the current list, keyed on sessionId. */
function mergeHistorySessions(
  current: SelectedHistorySession[],
  incoming: SelectedHistorySession[],
): SelectedHistorySession[] {
  const byId = new Map(current.map((session) => [session.sessionId, session]));
  for (const session of incoming) {
    if (session.sessionId) byId.set(session.sessionId, session);
  }
  return Array.from(byId.values());
}

/** Picker dialogs — each re-seeds from the applied selection on open. */
export function ConfigPickers({
  openPicker,
  value,
  onClose,
  onPatch,
}: {
  openPicker: PickerKind | null;
  value: TestcaseFormConfig;
  onClose: () => void;
  onPatch: ConfigPatch;
}) {
  return (
    <>
      <HistorySessionPicker
        open={openPicker === "history"}
        onClose={onClose}
        onApply={(sessions) =>
          onPatch({ historySessions: mergeHistorySessions(value.historySessions, sessions) })
        }
      />
      <MyAgentsPicker
        open={openPicker === "agents"}
        onClose={onClose}
        onApply={(sessions) =>
          onPatch({ historySessions: mergeHistorySessions(value.historySessions, sessions) })
        }
      />
      <BookReferencePicker
        open={openPicker === "book"}
        initialReferences={value.bookReferences}
        onClose={onClose}
        onApply={(refs) => onPatch({ bookReferences: refs })}
      />
      <ReadingReferencePicker
        open={openPicker === "reading"}
        initialReferences={value.readingReferences}
        onClose={onClose}
        onApply={(refs) => onPatch({ readingReferences: refs })}
      />
      <NotebookRecordPicker
        open={openPicker === "notebook"}
        onClose={onClose}
        onApply={(records) => onPatch({ notebookRecords: records })}
      />
      <QuestionBankPicker
        open={openPicker === "question"}
        onClose={onClose}
        onApply={(entries) => onPatch({ questionEntries: entries })}
      />
    </>
  );
}
