import FindingsPage from "@/components/appauto/FindingsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/findings[?id=<fid>]` */
export default function Page() {
  return (
    <RouteSuspense>
      <FindingsPage />
    </RouteSuspense>
  );
}
