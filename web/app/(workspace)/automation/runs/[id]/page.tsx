import RunDetailPage from "@/components/webauto/ops/RunDetailPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <RouteSuspense>
      <RunDetailPage runId={decodeURIComponent(id)} />
    </RouteSuspense>
  );
}
