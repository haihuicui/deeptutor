"use client";

import { Check } from "lucide-react";

import type { UiSettings } from "@/features/settings/store/SettingsStore";

type Theme = UiSettings["theme"];

/**
 * Single source of truth: the preview applies the *actual* theme class from
 * app/globals.css to its own subtree, so every colour below is a live
 * `var(--…)` reference — change a theme in globals.css and its preview
 * follows automatically. No hex is copied here.
 *
 * theme id "light" applies no class → the :root Cream palette.
 */
const THEME_CLASS: Record<Theme, string> = {
  // `.theme-light` aliases :root (globals.css) so the Cream palette stays
  // pinned even when the document runs dark/glass.
  light: "theme-light",
  snow: "theme-snow",
  dark: "dark",
  glass: "theme-glass",
};

// Renders a miniature DeepTutor UI mockup in the given theme's palette —
// a left sidebar with one highlighted nav row, a content area with two
// text lines and an accent button. Pure SVG so it stays crisp at any
// device pixel ratio without leaking real interactive controls.
function MiniPreview({ glass = false }: { glass?: boolean }) {
  return (
    <svg viewBox="0 0 160 96" className="block h-full w-full" aria-hidden>
      {/* Outer frame */}
      <rect x="0" y="0" width="160" height="96" rx="6" fill="var(--background)" />
      {glass && (
        <>
          <defs>
            <radialGradient id="glass-shine" cx="20%" cy="0%" r="80%">
              <stop offset="0%" stopColor="rgba(168,85,247,0.38)" />
              <stop offset="100%" stopColor="rgba(168,85,247,0)" />
            </radialGradient>
          </defs>
          <rect
            x="0"
            y="0"
            width="160"
            height="96"
            rx="6"
            fill="url(#glass-shine)"
          />
        </>
      )}

      {/* Sidebar */}
      <rect x="0" y="0" width="44" height="96" fill="var(--muted)" />
      {/* Sidebar nav rows */}
      <rect
        x="8"
        y="14"
        width="28"
        height="3"
        rx="1.5"
        fill="var(--foreground)"
        opacity="0.45"
      />
      <rect x="6" y="26" width="32" height="10" rx="3" fill="var(--card)" />
      <rect
        x="10"
        y="30"
        width="20"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.9"
      />
      <circle cx="40" cy="31" r="1.5" fill="var(--primary)" />
      <rect
        x="8"
        y="44"
        width="24"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.45"
      />
      <rect
        x="8"
        y="54"
        width="26"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.45"
      />
      <rect
        x="8"
        y="64"
        width="22"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.45"
      />

      {/* Sidebar divider */}
      <line x1="44" y1="0" x2="44" y2="96" stroke="var(--border)" strokeWidth="0.5" />

      {/* Content card */}
      <rect
        x="54"
        y="14"
        width="96"
        height="68"
        rx="4"
        fill="var(--card)"
        stroke="var(--border)"
        strokeWidth="0.5"
      />
      {/* Title line */}
      <rect
        x="62"
        y="22"
        width="40"
        height="3.5"
        rx="1.5"
        fill="var(--foreground)"
        opacity="0.85"
      />
      {/* Body lines */}
      <rect
        x="62"
        y="34"
        width="78"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.35"
      />
      <rect
        x="62"
        y="42"
        width="64"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.35"
      />
      <rect
        x="62"
        y="50"
        width="72"
        height="2.5"
        rx="1.25"
        fill="var(--foreground)"
        opacity="0.35"
      />
      {/* Accent button */}
      <rect x="62" y="64" width="22" height="9" rx="2.5" fill="var(--primary)" />
    </svg>
  );
}

export function ThemePreviewCard({
  theme,
  label,
  selected,
  onSelect,
}: {
  theme: Theme;
  label: string;
  selected: boolean;
  onSelect: (theme: Theme) => void;
}) {
  const themeClass = THEME_CLASS[theme];
  return (
    <button
      type="button"
      onClick={() => onSelect(theme)}
      aria-pressed={selected}
      className={`group relative flex flex-col items-stretch gap-2 rounded-xl border p-1.5 text-left transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] ${
        selected
          ? "border-[var(--foreground)] bg-[var(--card)] shadow-sm"
          : "border-[var(--border)]/60 bg-transparent hover:border-[var(--border)] hover:bg-[var(--muted)]/25"
      }`}
    >
      {/* The theme class scopes every var(--…) inside to that theme, so this
          tile shows its own palette even while the document runs another. */}
      <div
        className={`relative overflow-hidden rounded-lg ring-1 ring-[var(--border)] ${themeClass}`}
        style={{ aspectRatio: "5 / 3" }}
      >
        <MiniPreview glass={theme === "glass"} />
        {selected && (
          <div className="absolute right-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-[var(--foreground)] text-[var(--background)]">
            <Check className="h-2.5 w-2.5" strokeWidth={3} />
          </div>
        )}
      </div>
      <div className="flex items-center justify-between px-1 pb-0.5">
        <span
          className={`text-[12.5px] tracking-tight ${
            selected
              ? "font-medium text-[var(--foreground)]"
              : "text-[var(--muted-foreground)] group-hover:text-[var(--foreground)]"
          }`}
        >
          {label}
        </span>
        {/* Swatch dots read the same scoped variables as the preview. */}
        <div className={`flex -space-x-1 ${themeClass}`}>
          {["var(--primary)", "var(--foreground)", "var(--muted)"].map((c) => (
            <span
              key={c}
              className="h-2.5 w-2.5 rounded-full ring-1 ring-[var(--background)]"
              style={{ background: c }}
            />
          ))}
        </div>
      </div>
    </button>
  );
}
