"use client";

import { isValidElement, type ReactNode } from "react";

import { Tooltip as SharedTooltip } from "@/shared/ui/Tooltip";

interface TooltipProps {
  label: string;
  description?: string;
  children: ReactNode;
  side?: "right" | "bottom";
}

/**
 * @deprecated Use `@/shared/ui/Tooltip` directly — this adapter only remains
 * for call sites written against the old props (ReactNode children,
 * description line). New code should import the shared Tooltip.
 */
export function Tooltip({
  label,
  description,
  children,
  side = "right",
}: TooltipProps) {
  const child = isValidElement(children) ? children : <span>{children}</span>;
  return (
    <SharedTooltip label={label} description={description} side={side}>
      {child}
    </SharedTooltip>
  );
}
