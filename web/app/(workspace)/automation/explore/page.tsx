import AutomationPage from "@/components/webauto/AutomationPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <AutomationPage />
    </RouteSuspense>
  );
}
