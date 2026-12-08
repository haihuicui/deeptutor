import GovernancePage from "@/components/apiauto/GovernancePage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <GovernancePage />
    </RouteSuspense>
  );
}
