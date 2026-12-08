"use client";

import Link from "next/link";
import { type MouseEventHandler } from "react";

import { normalizeVersionTag } from "@/lib/version";

interface VersionBadgeProps {
  onNavigate?: MouseEventHandler<HTMLAnchorElement>;
}

export function VersionBadge({ onNavigate }: VersionBadgeProps) {
  const version =
    normalizeVersionTag(process.env.NEXT_PUBLIC_APP_VERSION) ?? "";

  return (
    <Link
      href="/settings/about"
      onClick={onNavigate}
      title={version}
      aria-label={version}
      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-background/50 hover:text-[var(--foreground)]"
    >
      <span
        aria-hidden="true"
        className="h-1.5 w-1.5 rounded-full bg-[color-mix(in_srgb,var(--muted-foreground)_35%,transparent)] transition-colors"
      />
    </Link>
  );
}
