import WorkspaceSidebar from "@/components/sidebar/WorkspaceSidebar";
import AppShell from "@/components/layout/AppShell";
import { CapabilityAccessProvider } from "@/components/access/CapabilityAccessContext";
import CapabilityGate from "@/components/access/CapabilityGate";
import { ChatRuntimeProvider } from "@/features/chat";
import { ReadingProvider } from "@/context/ReadingContext";
import { WatchingProvider } from "@/context/WatchingContext";
import { Suspense } from "react";
import { WorkspaceRuntimeBoundary } from "@/components/workspaces/WorkspaceRuntimeBoundary";
import TestcaseTaskIndicator from "@/components/testcase/TestcaseTaskIndicator";
import LazyCommandPalette from "@/components/common/LazyCommandPalette";
import { QueryProvider } from "@/components/providers/QueryProvider";

export default function WorkspaceLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <CapabilityAccessProvider>
      <Suspense>
      <WorkspaceRuntimeBoundary>
      <ChatRuntimeProvider>
        {/* Above the page on purpose: sending the first message navigates
            /chat → /chat/<id>, which remounts the page. The open document
            must not die with it. */}
        <ReadingProvider>
          <WatchingProvider>
            <AppShell sidebar={<WorkspaceSidebar />}>
              <QueryProvider>
                <CapabilityGate>{children}</CapabilityGate>
              </QueryProvider>
              <TestcaseTaskIndicator />
              <LazyCommandPalette />
            </AppShell>
          </WatchingProvider>
        </ReadingProvider>
      </ChatRuntimeProvider>
      </WorkspaceRuntimeBoundary>
      </Suspense>
    </CapabilityAccessProvider>
  );
}
