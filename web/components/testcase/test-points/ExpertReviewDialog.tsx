"use client";

/**
 * test-points/ExpertReviewDialog.tsx — the "ask a Partner to review" dialog:
 * pick a Partner or a Partner Group, choose the scope (selected points or all
 * pending in the batch), then watch the advisory verdicts stream in. Expert
 * verdicts never change review_status on their own — the human still decides.
 */
import { useEffect, useRef, useState } from "react";
import { GraduationCap, HeartHandshake, Users } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, Dialog, InlineAlert } from "@/shared/ui";
import {
  attachTestcaseTask,
  startExpertReview,
  type GenerationHandle,
} from "@/lib/testcase-api";
import { listPartners, type PartnerInfo } from "@/lib/partners-api";
import { listPartnerGroups, type PartnerGroup } from "@/lib/partner-groups-api";
import PartnerAvatar from "@/components/partners/PartnerAvatar";

type ReviewerChoice =
  | { kind: "partner"; id: string }
  | { kind: "group"; id: string }
  | null;

export function ExpertReviewDialog({
  batchId,
  selectedIds,
  pendingCount,
  onClose,
  onDone,
}: {
  batchId: string;
  /** Currently selected points; empty ⇒ the dialog offers the batch scope. */
  selectedIds: number[];
  /** Pending points in the batch, for the scope label. */
  pendingCount: number;
  onClose: () => void;
  /** Fired after a run completes so the page reloads points. */
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const [partners, setPartners] = useState<PartnerInfo[]>([]);
  const [groups, setGroups] = useState<PartnerGroup[]>([]);
  const [loadError, setLoadError] = useState("");
  const [reviewer, setReviewer] = useState<ReviewerChoice>(null);
  const [scope, setScope] = useState<"selected" | "pending">(
    selectedIds.length > 0 ? "selected" : "pending",
  );
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [summary, setSummary] = useState<{
    approve: number;
    reject: number;
    uncertain: number;
    failed: number;
  } | null>(null);
  const [error, setError] = useState("");
  const handleRef = useRef<GenerationHandle | null>(null);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([listPartners(), listPartnerGroups()])
      .then(([partnerList, groupList]) => {
        if (cancelled) return;
        setPartners(partnerList);
        setGroups(groupList);
      })
      .catch(() => {
        if (!cancelled) setLoadError("load");
      });
    return () => {
      cancelled = true;
      handleRef.current?.close();
    };
  }, []);

  const scopeCount = scope === "selected" ? selectedIds.length : pendingCount;
  const canStart =
    !running && reviewer !== null && scopeCount > 0 && !loadError;

  const start = async () => {
    if (!reviewer) return;
    setRunning(true);
    setError("");
    setSummary(null);
    setProgress({ done: 0, total: 0 });
    try {
      const { task_id } = await startExpertReview({
        batch_id: batchId,
        point_ids: scope === "selected" ? selectedIds : null,
        reviewer,
      });
      handleRef.current = attachTestcaseTask(task_id, {
        onExpertReviewProgress: (event) => {
          setProgress({ done: event.done ?? 0, total: event.total ?? 0 });
        },
        onExpertReviewSummary: (event) => {
          setSummary({
            approve: event.approve ?? 0,
            reject: event.reject ?? 0,
            uncertain: event.uncertain ?? 0,
            failed: event.failed ?? 0,
          });
          setRunning(false);
          onDone();
        },
        onError: (message) => {
          setRunning(false);
          setError(message);
        },
      });
    } catch (err) {
      setRunning(false);
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const reviewerSelected = (kind: "partner" | "group", id: string) =>
    reviewer?.kind === kind && reviewer.id === id;

  return (
    <Dialog
      open
      title={t("testpoint.expert.dialogTitle", {
        defaultValue: "Ask a Partner to review",
      })}
      onClose={onClose}
      busy={running}
      footer={
        summary ? (
          <Button variant="secondary" onClick={onClose}>
            {t("Close", { defaultValue: "Close" })}
          </Button>
        ) : running ? (
          <Button variant="secondary" onClick={onClose}>
            {t("testpoint.closeBackground", {
              defaultValue: "Close (continues in background)",
            })}
          </Button>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose}>
              {t("Cancel", { defaultValue: "Cancel" })}
            </Button>
            <Button
              icon={<GraduationCap className="h-4 w-4" />}
              onClick={() => void start()}
              disabled={!canStart}
            >
              {t("testpoint.expert.start", { defaultValue: "Start review" })}
            </Button>
          </>
        )
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">
          {t("testpoint.expert.dialogHint", {
            defaultValue:
              "The Partner judges each test point against its source quotes and leaves an advisory verdict — approve, reject or uncertain. Your review decision stays yours.",
          })}
        </p>

        {loadError ? (
          <InlineAlert tone="danger">
            {t("testpoint.expert.loadFailed", {
              defaultValue: "Could not load Partners. Close and try again.",
            })}
          </InlineAlert>
        ) : (
          <>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                {t("testpoint.expert.partners", { defaultValue: "Partners" })}
              </label>
              <div className="max-h-40 space-y-1 overflow-y-auto">
                {partners.map((partner) => (
                  <button
                    key={partner.partner_id}
                    type="button"
                    disabled={running}
                    onClick={() =>
                      setReviewer({ kind: "partner", id: partner.partner_id })
                    }
                    className={`flex w-full items-center gap-2.5 rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                      reviewerSelected("partner", partner.partner_id)
                        ? "border-[var(--ring)] bg-[var(--accent)]"
                        : "border-[var(--border)] hover:bg-[var(--muted)]"
                    }`}
                  >
                    <PartnerAvatar
                      name={partner.name}
                      emoji={partner.emoji}
                      color={partner.color}
                      image={partner.avatar}
                      size={24}
                    />
                    <span className="min-w-0 flex-1 truncate text-[13px] text-[var(--foreground)]">
                      {partner.name}
                    </span>
                    <HeartHandshake className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)]" />
                  </button>
                ))}
                {partners.length === 0 && (
                  <p className="py-2 text-center text-xs text-muted-foreground">
                    {t("testpoint.expert.noPartners", {
                      defaultValue: "No Partners yet — create one first.",
                    })}
                  </p>
                )}
              </div>
            </div>

            {groups.length > 0 && (
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">
                  {t("testpoint.expert.groups", {
                    defaultValue: "Partner Groups",
                  })}
                </label>
                <div className="max-h-32 space-y-1 overflow-y-auto">
                  {groups.map((group) => (
                    <button
                      key={group.group_id}
                      type="button"
                      disabled={running}
                      onClick={() =>
                        setReviewer({ kind: "group", id: group.group_id })
                      }
                      className={`flex w-full items-center gap-2.5 rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                        reviewerSelected("group", group.group_id)
                          ? "border-[var(--ring)] bg-[var(--accent)]"
                          : "border-[var(--border)] hover:bg-[var(--muted)]"
                      }`}
                    >
                      <div
                        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg text-sm"
                        style={{
                          backgroundColor: `${group.color}2e`,
                          color: group.color,
                        }}
                      >
                        {group.emoji || "👥"}
                      </div>
                      <span className="min-w-0 flex-1 truncate text-[13px] text-[var(--foreground)]">
                        {group.name}
                      </span>
                      <span className="inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--muted-foreground)]">
                        <Users className="h-3 w-3" />
                        {group.member_ids.length}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </>
        )}

        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.expert.scope", { defaultValue: "Review scope" })}
          </label>
          <div className="flex gap-2">
            {selectedIds.length > 0 && (
              <Button
                variant={scope === "selected" ? "primary" : "secondary"}
                disabled={running}
                onClick={() => setScope("selected")}
              >
                {t("testpoint.expert.scopeSelected", {
                  defaultValue: "Selected ({{count}})",
                  count: selectedIds.length,
                })}
              </Button>
            )}
            <Button
              variant={scope === "pending" ? "primary" : "secondary"}
              disabled={running}
              onClick={() => setScope("pending")}
            >
              {t("testpoint.expert.scopePending", {
                defaultValue: "All pending ({{count}})",
                count: pendingCount,
              })}
            </Button>
          </div>
        </div>

        {(running || summary) && (
          <InlineAlert tone={summary ? "success" : "info"}>
            {summary
              ? t("testpoint.expert.summary", {
                  defaultValue:
                    "Done: {{approve}} approve · {{reject}} reject · {{uncertain}} uncertain{{failedSuffix}}",
                  approve: summary.approve,
                  reject: summary.reject,
                  uncertain: summary.uncertain,
                  failedSuffix: summary.failed
                    ? ` · ${summary.failed} failed`
                    : "",
                })
              : progress.total > 0
                ? t("testpoint.expert.progress", {
                    defaultValue: "Reviewing… {{done}}/{{total}}",
                    done: progress.done,
                    total: progress.total,
                  })
                : t("testpoint.expert.starting", {
                    defaultValue: "Starting the review…",
                  })}
          </InlineAlert>
        )}
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}
