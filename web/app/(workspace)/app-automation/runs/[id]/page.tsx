import RunDetailPage from "@/components/appauto/RunDetailPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/runs/<id>` — one execution. */
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <RouteSuspense>
      <RunDetailPage runId={id} />
    </RouteSuspense>
  );
}
