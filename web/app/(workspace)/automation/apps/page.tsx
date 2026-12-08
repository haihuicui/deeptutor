import AppsPage from "@/components/webauto/ops/AppsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <AppsPage />
    </RouteSuspense>
  );
}
