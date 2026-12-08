import EnvsPage from "@/components/apiauto/EnvsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <EnvsPage />
    </RouteSuspense>
  );
}
