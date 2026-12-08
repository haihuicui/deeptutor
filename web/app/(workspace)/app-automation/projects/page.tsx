import ProjectsPage from "@/components/appauto/ProjectsPage";
import { RouteSuspense } from "@/components/webauto/ops/RouteSuspense";

/** `/app-automation/projects[?id=<pid>|upload=1]` */
export default function Page() {
  return (
    <RouteSuspense>
      <ProjectsPage />
    </RouteSuspense>
  );
}
