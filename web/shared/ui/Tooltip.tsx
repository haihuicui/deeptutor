"use client";

import {
  cloneElement,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactElement,
} from "react";
import { cn } from "./styles";

export interface TooltipProps {
  label: string;
  /** Optional second line — feature explanations, lock reasons. When present
   *  the bubble wraps instead of truncating. */
  description?: string;
  children: ReactElement<{ "aria-describedby"?: string }>;
  side?: "top" | "right" | "bottom" | "left";
  delay?: number;
  disabled?: boolean;
}

const positions = {
  top: "bottom-full left-1/2 mb-2 -translate-x-1/2",
  right: "left-full top-1/2 ml-2 -translate-y-1/2",
  bottom: "left-1/2 top-full mt-2 -translate-x-1/2",
  left: "right-full top-1/2 mr-2 -translate-y-1/2",
};

export function Tooltip({
  label,
  description,
  children,
  side = "bottom",
  delay = 180,
  disabled = false,
}: TooltipProps) {
  const id = useId();
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [visible, setVisible] = useState(false);

  const clear = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  }, []);
  const show = useCallback(
    (immediate = false) => {
      clear();
      if (disabled) return;
      if (immediate) setVisible(true);
      else timer.current = setTimeout(() => setVisible(true), delay);
    },
    [clear, delay, disabled],
  );
  const hide = useCallback(() => {
    clear();
    setVisible(false);
  }, [clear]);

  useEffect(() => clear, [clear]);

  // Escape dismisses a visible tooltip. Listening on the document keeps the
  // wrapper span non-interactive (a11y) while focus sits on the child.
  useEffect(() => {
    if (!visible) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") hide();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [visible, hide]);

  if (!isValidElement(children)) return children;

  return (
    // The wrapper only observes hover/focus to time the tooltip bubble — the
    // interactive element is the cloned child, which keeps its own semantics.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <span
      className="relative inline-flex"
      onMouseEnter={() => show(false)}
      onMouseLeave={hide}
      onFocusCapture={() => show(true)}
      onBlurCapture={hide}
    >
      {cloneElement(children, {
        "aria-describedby": visible ? id : children.props["aria-describedby"],
      })}
      {visible ? (
        <span
          id={id}
          role="tooltip"
          className={cn(
            "pointer-events-none absolute z-[90] rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background shadow-lg",
            description ? "max-w-56 whitespace-normal" : "max-w-64 truncate whitespace-nowrap",
            positions[side],
          )}
        >
          <span className="block">{label}</span>
          {description ? (
            <span className="mt-0.5 block text-[11px] font-normal opacity-75">
              {description}
            </span>
          ) : null}
        </span>
      ) : null}
    </span>
  );
}

export default Tooltip;
