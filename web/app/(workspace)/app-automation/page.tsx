import OverviewPage from "@/components/appauto/OverviewPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation` */
export default function Page() {
  return (
    <RouteSuspense>
      <OverviewPage />
    </RouteSuspense>
  );
}
