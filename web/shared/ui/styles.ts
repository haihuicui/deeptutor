import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...values: ClassValue[]) {
  return twMerge(clsx(values));
}

/**
 * Shared form-control chrome. Pages used to redefine these inline
 * (``INPUT_CLS``/``FILTER_CLS`` in five different files); import these
 * instead so inputs stay visually identical across surfaces.
 */
export const TEXT_INPUT_CLASS =
  "rounded-xl border border-input bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring";

/** Filter-bar variant — identical to TEXT_INPUT_CLASS today, kept as a
 *  separate name so filter chrome can diverge without touching call sites. */
export const FILTER_INPUT_CLASS = TEXT_INPUT_CLASS;

/** Full-width form-field chrome with placeholder tint — the canonical input
 *  look for dialogs and config panels. */
export const FORM_INPUT_CLASS =
  "w-full rounded-xl border border-input bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring";
