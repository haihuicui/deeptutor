import OverviewPage from "@/components/apiauto/OverviewPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <OverviewPage />
    </RouteSuspense>
  );
}
