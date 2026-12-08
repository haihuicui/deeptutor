import SessionPage from "@/components/appauto/SessionPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/session[?device=<id>]` */
export default function Page() {
  return (
    <RouteSuspense>
      <SessionPage />
    </RouteSuspense>
  );
}
