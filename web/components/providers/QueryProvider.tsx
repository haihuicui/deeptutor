"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

/**
 * App-wide TanStack Query host. One client per browser session (useState so
 * Fast Refresh / SSR never share it across requests).
 *
 * Defaults: lists stay fresh for 30s and refetch on reconnect — the testing
 * surfaces poll their own WS/polling loops, so Query only owns the initial
 * fetch + cache here, not live updates.
 */
export function QueryProvider({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
