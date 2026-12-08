import RunsPage from "@/components/webauto/ops/RunsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <RunsPage />
    </RouteSuspense>
  );
}
