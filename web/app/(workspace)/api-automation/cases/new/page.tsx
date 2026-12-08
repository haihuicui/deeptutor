import CaseDetailPage from "@/components/apiauto/CaseDetailPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/api-automation/cases/new?def=<interface id>` — prefilled from an interface when given. */
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const def = typeof params.def === "string" ? Number(params.def) : NaN;
  return (
    <RouteSuspense>
      <CaseDetailPage caseId={null} defId={Number.isInteger(def) && def > 0 ? def : null} />
    </RouteSuspense>
  );
}
