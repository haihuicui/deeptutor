import { redirect } from "next/navigation";

/** The workspace root lands on the platform dashboard; sessions live under `/chat`. */
export default function WorkspaceRootPage() {
  redirect("/dashboard");
}
