import AssetsPage from "@/components/apiauto/AssetsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <AssetsPage />
    </RouteSuspense>
  );
}
