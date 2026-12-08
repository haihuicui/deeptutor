"use client";

/**
 * test-points/GenerateDialog.tsx — the "generate cases from approved test
 * points" dialog: cases-per-point selector, streaming progress, and a
 * link to the case library once generation completes.
 */
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { FlaskConical, ListChecks } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, Dialog, InlineAlert, Select } from "@/shared/ui";
import { startTestcaseGeneration, type GenerationHandle } from "@/lib/testcase-api";
import { type TestPoint } from "@/lib/testcase-types";

export function GenerateDialog({
  batchId,
  points,
  onClose,
}: {
  batchId: string;
  points: TestPoint[];
  onClose: () => void;
}) {
  const { t } = useTranslation();
  // 0 = auto: the pipeline sizes each point by its design methods
  // (boundary rules get boundary rows, decision tables get variants, …).
  const [casesPerPoint, setCasesPerPoint] = useState(0);
  const [running, setRunning] = useState(false);
  const [done, setDone] = useState(false);
  const [generated, setGenerated] = useState(0);
  const [error, setError] = useState("");
  const handleRef = useRef<GenerationHandle | null>(null);

  useEffect(
    () => () => {
      handleRef.current?.close();
    },
    [],
  );

  const start = () => {
    setRunning(true);
    setError("");
    setGenerated(0);
    handleRef.current = startTestcaseGeneration(
      {
        objective: "",
        sources: [],
        count: points.length,
        case_types: [],
        per_type_counts: {},
        priority: "",
        analysis_batch_id: batchId,
        point_ids: points.map((p) => p.id),
        cases_per_point: casesPerPoint,
      },
      {
        onCase: () => setGenerated((n) => n + 1),
        onComplete: () => {
          setRunning(false);
          setDone(true);
        },
        onError: (message) => {
          setRunning(false);
          setError(message);
        },
      },
    );
  };

  return (
    <Dialog
      open
      title={t("testpoint.generateTitle", { defaultValue: "Generate cases from test points" })}
      onClose={onClose}
      busy={running}
      footer={
        done ? (
          <>
            <Button variant="secondary" onClick={onClose}>
              {t("Close", { defaultValue: "Close" })}
            </Button>
            <Link href="/cases">
              <Button icon={<ListChecks className="h-4 w-4" />}>
                {t("testcase.gotoLibrary", { defaultValue: "Go to case library" })}
              </Button>
            </Link>
          </>
        ) : running ? (
          <Button variant="secondary" onClick={onClose}>
            {t("testpoint.closeBackground", { defaultValue: "Close (continues in background)" })}
          </Button>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose}>
              {t("Cancel", { defaultValue: "Cancel" })}
            </Button>
            <Button icon={<FlaskConical className="h-4 w-4" />} onClick={start}>
              {t("testcase.start", { defaultValue: "Start generating" })}
            </Button>
          </>
        )
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">
          {t("testpoint.generateHint", {
            defaultValue: "Cases will be generated for {{count}} approved test points; each case is automatically linked to its test point and source quotes.",
            count: points.length,
          })}
        </p>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.casesPerPoint", { defaultValue: "Cases per test point" })}
          </label>
          <Select
            aria-label={t("testpoint.casesPerPoint", { defaultValue: "Cases per test point" })}
            className="w-full"
            value={String(casesPerPoint)}
            disabled={running || done}
            onChange={(v) => setCasesPerPoint(Number(v))}
            options={[
              {
                value: "0",
                label: t("testpoint.casesPerPointAuto", {
                  defaultValue: "Auto (AI analyzes each test point's content and picks the best design methods and case count for it)",
                }),
              },
              ...[1, 2, 3].map((n) => ({ value: String(n), label: String(n) })),
            ]}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            {t("testpoint.casesPerPointManualHint", {
              defaultValue: "Choosing 1/2/3 applies the same count to every selected point; Auto analyzes each point individually.",
            })}
          </p>
        </div>
        {(running || done) && (
          <InlineAlert tone={done ? "success" : "info"}>
            {done
              ? t("testpoint.generateDone", {
                  defaultValue: "Done: {{count}} cases generated (drafts); view them in the case library.",
                  count: generated,
                })
              : t("testpoint.generateRunning", {
                  defaultValue: "Generating… {{count}} completed.",
                  count: generated,
                })}
          </InlineAlert>
        )}
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}
