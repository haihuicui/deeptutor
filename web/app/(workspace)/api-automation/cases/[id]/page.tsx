import { notFound } from "next/navigation";

import CaseDetailPage from "@/components/apiauto/CaseDetailPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const caseId = Number(id);
  if (!Number.isInteger(caseId) || caseId <= 0) notFound();
  return (
    <RouteSuspense>
      <CaseDetailPage key={caseId} caseId={caseId} />
    </RouteSuspense>
  );
}
