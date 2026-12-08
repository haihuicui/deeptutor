import GeneratePage from "@/components/apiauto/GeneratePage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

export default function Page() {
  return (
    <RouteSuspense>
      <GeneratePage />
    </RouteSuspense>
  );
}
