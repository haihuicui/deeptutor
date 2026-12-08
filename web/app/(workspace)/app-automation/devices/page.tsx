import DevicesPage from "@/components/appauto/DevicesPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/devices[?assist=1|node=<id>]` */
export default function Page() {
  return (
    <RouteSuspense>
      <DevicesPage />
    </RouteSuspense>
  );
}
