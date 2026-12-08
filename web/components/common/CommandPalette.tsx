"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { ClipboardCheck, ListChecks, Search } from "lucide-react";

import { cn } from "@/shared/ui";
import { listCases } from "@/lib/testcase-api";
import type { TestCase } from "@/lib/testcase-types";
import { PRIMARY_NAV, NAV_SECTION_LABELS, type NavSection } from "@/components/sidebar/nav-entries";

/**
 * Global command palette (⌘K / Ctrl+K) — enterprise-grade navigation:
 * jump to any surface, or search the case library in place and land on a
 * filtered view. Mounted once in the workspace layout.
 */

interface PaletteItem {
  id: string;
  label: string;
  hint?: string;
  section: string;
  run: () => void;
}

export default function CommandPalette() {
  const { t } = useTranslation();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<TestCase[]>([]);
  const [searching, setSearching] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // Global hotkey: ⌘K on macOS, Ctrl+K elsewhere. `/` and printable keys
  // stay untouched — inputs keep their focus.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen((v) => {
          if (!v) {
            // Reset while opening so no stale query/list survives a session.
            setQuery("");
            setMatches([]);
            setActiveIndex(0);
          }
          return !v;
        });
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (!open) return;
    // Focus after mount paint.
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [open]);

  // Debounced case search.
  useEffect(() => {
    if (!open || !query.trim()) {
      return;
    }
    const timer = setTimeout(() => {
      setSearching(true);
      listCases({ q: query.trim(), limit: 6 })
        .then((res) => setMatches(res.cases))
        .catch(() => setMatches([]))
        .finally(() => setSearching(false));
    }, 250);
    return () => clearTimeout(timer);
  }, [open, query]);

  const close = useCallback(() => setOpen(false), []);
  const go = useCallback(
    (href: string) => {
      close();
      router.push(href);
    },
    [close, router],
  );

  const items = useMemo<PaletteItem[]>(() => {
    const navItems: PaletteItem[] = PRIMARY_NAV.map((entry) => ({
      id: `nav:${entry.href}`,
      label: t(entry.label),
      hint: entry.tooltipKey ? t(entry.tooltipKey) : undefined,
      section: t(NAV_SECTION_LABELS[entry.section as NavSection]),
      run: () => go(entry.href),
    }));
    const filtered = query.trim()
      ? navItems.filter((item) =>
          item.label.toLowerCase().includes(query.trim().toLowerCase()),
        )
      : navItems;
    const caseItems: PaletteItem[] = matches
      .filter((c) => typeof c.id === "number")
      .map((c) => ({
        id: `case:${c.id}`,
        label: c.title,
        hint: c.module || undefined,
        section: t("palette.caseMatches", { defaultValue: "Matching cases" }),
        run: () => go(`/cases?q=${encodeURIComponent(query.trim())}`),
      }));
    return [...filtered, ...caseItems];
  }, [t, query, matches, go]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        close();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        setActiveIndex((i) => Math.min(i + 1, items.length - 1));
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActiveIndex((i) => Math.max(i - 1, 0));
      } else if (event.key === "Enter") {
        event.preventDefault();
        items[activeIndex]?.run();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, items, activeIndex, close]);

  if (!open) return null;

  let lastSection = "";
  return (
    // Modal overlay — pointer affordance on top of full keyboard control.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions, jsx-a11y/click-events-have-key-events
    <div
      className="fixed inset-0 z-[150] flex items-start justify-center bg-[var(--overlay)] px-4 pt-[15vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t("palette.title", { defaultValue: "Quick navigation" })}
        className="w-full max-w-lg overflow-hidden rounded-2xl border border-border bg-card shadow-2xl"
      >
        <div className="flex items-center gap-2 border-b border-border px-4">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => {
              const value = e.target.value;
              setQuery(value);
              setActiveIndex(0);
              // Clearing the box clears the derived list immediately.
              if (!value.trim()) setMatches([]);
            }}
            placeholder={t("palette.placeholder", {
              defaultValue: "Jump to a page or search cases…",
            })}
            className="h-11 w-full bg-transparent text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          <kbd className="shrink-0 rounded-md border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground">
            Esc
          </kbd>
        </div>
        <ul role="listbox" className="max-h-80 overflow-y-auto p-1.5" aria-label={t("palette.results", { defaultValue: "Results" })}>
          {items.length === 0 && !searching ? (
            <li className="px-3 py-6 text-center text-xs text-muted-foreground">
              {t("palette.noResults", { defaultValue: "No matches." })}
            </li>
          ) : (
            items.map((item, index) => {
              const header =
                item.section !== lastSection ? (
                  <li
                    key={`h-${item.section}`}
                    aria-hidden
                    className="px-2.5 pb-1 pt-2 text-[10.5px] font-medium uppercase tracking-wider text-muted-foreground/60"
                  >
                    {(lastSection = item.section)}
                  </li>
                ) : null;
              return (
                <FragmentRow
                  key={item.id}
                  header={header}
                  item={item}
                  active={index === activeIndex}
                  onHover={() => setActiveIndex(index)}
                />
              );
            })
          )}
        </ul>
      </div>
    </div>
  );
}

function FragmentRow({
  header,
  item,
  active,
  onHover,
}: {
  header: React.ReactNode;
  item: PaletteItem;
  active: boolean;
  onHover: () => void;
}) {
  return (
    <>
      {header}
      <li role="option" aria-selected={active}>
        <button
          type="button"
          onClick={item.run}
          onMouseEnter={onHover}
          className={cn(
            "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm transition-colors",
            active ? "bg-accent text-foreground" : "text-foreground/85",
          )}
        >
          {item.id.startsWith("case:") ? (
            <ListChecks className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          ) : (
            <ClipboardCheck className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          )}
          <span className="min-w-0 flex-1 truncate">{item.label}</span>
          {item.hint ? (
            <span className="shrink-0 truncate text-[10px] text-muted-foreground">
              {item.hint}
            </span>
          ) : null}
        </button>
      </li>
    </>
  );
}
