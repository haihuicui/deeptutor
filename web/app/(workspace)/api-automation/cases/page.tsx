import CasesPage from "@/components/apiauto/CasesPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <CasesPage />
    </RouteSuspense>
  );
}
