import { redirect } from "next/navigation";

import OverviewPage from "@/components/webauto/ops/OverviewPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/**
 * `/automation` — overview. Links from before the workspace split
 * (`/automation?task=…`, `?points=…`, `?url=…`) pointed at the single-page
 * workbench; forward them to `/automation/explore` with the same query.
 */
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  if (params.task || params.points || params.url) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (typeof value === "string") query.set(key, value);
    }
    redirect(`/automation/explore?${query}`);
  }
  return (
    <RouteSuspense>
      <OverviewPage />
    </RouteSuspense>
  );
}
