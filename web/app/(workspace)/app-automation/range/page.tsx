import RangePage from "@/components/appauto/RangePage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/range` */
export default function Page() {
  return (
    <RouteSuspense>
      <RangePage />
    </RouteSuspense>
  );
}
