import SuitesPage from "@/components/webauto/ops/SuitesPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <SuitesPage />
    </RouteSuspense>
  );
}
