import ScriptDetailPage from "@/components/webauto/ops/ScriptDetailPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <RouteSuspense>
      <ScriptDetailPage scriptId={Number(id)} />
    </RouteSuspense>
  );
}
