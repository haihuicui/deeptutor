"use client";

import { useState, type ReactNode } from "react";
import { ChevronDown, X, type LucideIcon } from "lucide-react";

import { cn } from "@/shared/ui";

export function SourceButton({
  icon: Icon,
  label,
  onClick,
  disabled,
}: {
  icon: LucideIcon;
  label: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-full border border-border bg-background px-3 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
    >
      <Icon className="h-3.5 w-3.5" aria-hidden />
      {label}
    </button>
  );
}

export function RemovableChip({
  label,
  onRemove,
  disabled,
  ariaLabel,
}: {
  label: string;
  onRemove: () => void;
  disabled?: boolean;
  ariaLabel: string;
}) {
  return (
    <span className="inline-flex max-w-56 items-center gap-1 rounded-full border border-border bg-muted/60 py-1 pl-2.5 pr-1.5 text-xs text-foreground">
      <span className="truncate" title={label}>
        {label}
      </span>
      <button
        type="button"
        disabled={disabled}
        onClick={onRemove}
        aria-label={ariaLabel}
        className="rounded-full p-0.5 text-muted-foreground transition-colors hover:bg-background hover:text-foreground disabled:opacity-50"
      >
        <X className="h-3 w-3" aria-hidden />
      </button>
    </span>
  );
}

/** Collapsible source group with a selected-count badge. */
export function SourceGroup({
  title,
  count,
  defaultOpen = false,
  children,
}: {
  title: string;
  count: number;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded-xl border border-input">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium text-foreground hover:bg-muted/60"
      >
        <ChevronDown
          className={cn("h-3.5 w-3.5 text-muted-foreground transition-transform", open ? "" : "-rotate-90")}
          aria-hidden
        />
        {title}
        {count > 0 && (
          <span className="ml-auto rounded-full bg-primary/10 px-2 py-0.5 text-[10px] text-primary">
            {count}
          </span>
        )}
      </button>
      {open && <div className="border-t border-border/60 px-3 py-3">{children}</div>}
    </div>
  );
}
