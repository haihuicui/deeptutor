"use client";

/** Suspense wrapper shared by the automation routes (they read search params). */
import { Suspense, type ReactNode } from "react";
import { Loader2 } from "lucide-react";

export function RouteSuspense({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[50vh] items-center justify-center text-[13px] text-[var(--muted-foreground)]">
          <Loader2 className="h-5 w-5 animate-spin" />
        </div>
      }
    >
      {children}
    </Suspense>
  );
}
