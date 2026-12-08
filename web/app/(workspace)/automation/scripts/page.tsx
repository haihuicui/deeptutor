import ScriptsPage from "@/components/webauto/ops/ScriptsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <ScriptsPage />
    </RouteSuspense>
  );
}
