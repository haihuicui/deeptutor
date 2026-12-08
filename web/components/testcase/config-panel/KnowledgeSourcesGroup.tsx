"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import { useKnowledgeBases } from "@/hooks/useKnowledgeBases";
import { listWikiSpaces } from "@/lib/wiki-api";
import type { WikiSpace } from "@/lib/wiki-types";
import { SourceGroup } from "./shared";
import type { ConfigPatch } from "./types";

export function KnowledgeSourcesGroup({
  kbNames,
  wikiSpaceIds,
  disabled,
  onPatch,
}: {
  kbNames: string[];
  wikiSpaceIds: string[];
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();
  const { kbs } = useKnowledgeBases();
  const [wikiSpaces, setWikiSpaces] = useState<WikiSpace[]>([]);

  useEffect(() => {
    let cancelled = false;
    void listWikiSpaces()
      .then((spaces) => {
        if (!cancelled) setWikiSpaces(spaces.filter((s) => s.status === "ready"));
      })
      .catch(() => {
        /* wiki is optional — the picker just stays empty */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <SourceGroup
      title={t("testcase.sourceGroup.kb", { defaultValue: "Knowledge Bases & Wiki" })}
      count={kbNames.length + wikiSpaceIds.length}
    >
    {kbs.length > 0 && (
      <fieldset className="rounded-xl border border-input px-3 py-2">
        <legend className="px-1 text-xs text-muted-foreground">
          {t("testcase.source.kb", { defaultValue: "Knowledge Base" })}
          {kbNames.length > 0 &&
            ` (${t("testcase.kbSelected", { defaultValue: "{{count}} selected", count: kbNames.length })})`}
        </legend>
        <div className="flex flex-wrap gap-1.5">
          {kbs.map((kb) => {
            const active = kbNames.includes(kb.name);
            return (
              <button
                key={kb.name}
                type="button"
                disabled={disabled}
                onClick={() =>
                  onPatch({
                    kbNames: active
                      ? kbNames.filter((n) => n !== kb.name)
                      : [...kbNames, kb.name],
                  })
                }
                className={cn(
                  "rounded-full border px-3 py-1 text-xs transition-colors",
                  active
                    ? "border-primary bg-primary/10 text-primary"
                    : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {kb.name}
              </button>
            );
          })}
        </div>
      </fieldset>
    )}

    {wikiSpaces.length > 0 && (
      <fieldset className="rounded-xl border border-input px-3 py-2">
        <legend className="px-1 text-xs text-muted-foreground">
          {t("testcase.source.wiki", { defaultValue: "Knowledge Wiki" })}
          {wikiSpaceIds.length > 0 &&
            ` (${t("testcase.kbSelected", { defaultValue: "{{count}} selected", count: wikiSpaceIds.length })})`}
        </legend>
        <div className="flex flex-wrap gap-1.5">
          {wikiSpaces.map((space) => {
            const active = wikiSpaceIds.includes(space.id);
            return (
              <button
                key={space.id}
                type="button"
                disabled={disabled}
                onClick={() =>
                  onPatch({
                    wikiSpaceIds: active
                      ? wikiSpaceIds.filter((id) => id !== space.id)
                      : [...wikiSpaceIds, space.id],
                  })
                }
                className={cn(
                  "rounded-full border px-3 py-1 text-xs transition-colors",
                  active
                    ? "border-primary bg-primary/10 text-primary"
                    : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {space.name}
              </button>
            );
          })}
        </div>
      </fieldset>
    )}

    </SourceGroup>
  );
}
