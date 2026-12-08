"use client";

import { Suspense } from "react";
import { Loader2 } from "lucide-react";
import TestPointsPage from "@/components/testcase/TestPointsPage";

export default function Page() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[50vh] items-center justify-center text-[13px] text-[var(--muted-foreground)]">
          <Loader2 className="h-5 w-5 animate-spin" />
        </div>
      }
    >
      <TestPointsPage />
    </Suspense>
  );
}
