"use client";

import * as RadixSelect from "@radix-ui/react-select";
import { Check, ChevronDown } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "./styles";

/**
 * Select primitive on Radix — replaces native <select> on the platform
 * surfaces. Gains: keyboard typeahead, proper focus management, theme-token
 * styling, and a dropdown that never clips out of the viewport.
 *
 * Keeps the shared filter-bar chrome (FILTER_INPUT_CLASS) on the trigger so
 * it sits seamlessly next to the remaining native controls.
 */

export interface SelectOption {
  value: string;
  label: ReactNode;
}

export interface SelectProps {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  /** aria-label for the trigger — required, the control has no visible label. */
  "aria-label": string;
  className?: string;
  disabled?: boolean;
}

// Radix forbids an empty-string item value (it is reserved for "no value /
// show placeholder"), yet "" is the natural value for an "All …" option.
// Map it to a private sentinel whenever such an option exists.
const EMPTY_OPTION = "__select_empty__";

export function Select({
  value,
  onChange,
  options,
  placeholder,
  className,
  disabled,
  ...rest
}: SelectProps) {
  const hasEmpty = options.some((option) => option.value === "");
  const toRadix = (v: string) => (hasEmpty && v === "" ? EMPTY_OPTION : v);
  return (
    <RadixSelect.Root
      value={toRadix(value)}
      onValueChange={(v) => onChange(v === EMPTY_OPTION ? "" : v)}
      disabled={disabled}
    >
      <RadixSelect.Trigger
        aria-label={rest["aria-label"]}
        className={cn(
          "inline-flex items-center justify-between gap-2 whitespace-nowrap rounded-xl border border-input bg-background px-3 py-2 text-sm text-foreground [&>span:first-child]:truncate",
          "focus:outline-none focus:ring-2 focus:ring-ring",
          "data-[placeholder]:text-muted-foreground disabled:opacity-50",
          className,
        )}
      >
        <RadixSelect.Value placeholder={placeholder} />
        <RadixSelect.Icon>
          <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
        </RadixSelect.Icon>
      </RadixSelect.Trigger>
      <RadixSelect.Portal>
        <RadixSelect.Content
          position="popper"
          sideOffset={4}
          className="z-[120] max-h-72 min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-xl border border-border bg-popover text-popover-foreground shadow-xl"
        >
          <RadixSelect.Viewport className="p-1">
            {options.map((option) => (
              <RadixSelect.Item
                key={option.value}
                value={toRadix(option.value)}
                className={cn(
                  "flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-sm outline-none",
                  "data-[highlighted]:bg-muted data-[state=checked]:font-medium",
                )}
              >
                <RadixSelect.ItemText>{option.label}</RadixSelect.ItemText>
                <RadixSelect.ItemIndicator>
                  <Check className="h-3.5 w-3.5 text-primary" aria-hidden />
                </RadixSelect.ItemIndicator>
              </RadixSelect.Item>
            ))}
          </RadixSelect.Viewport>
        </RadixSelect.Content>
      </RadixSelect.Portal>
    </RadixSelect.Root>
  );
}
