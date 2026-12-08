import RunsPage from "@/components/appauto/RunsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/runs` */
export default function Page() {
  return (
    <RouteSuspense>
      <RunsPage />
    </RouteSuspense>
  );
}
