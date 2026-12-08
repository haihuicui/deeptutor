"use client";

import dynamic from "next/dynamic";

/**
 * ⌘K is an enhancement, not first paint — its chunk (case search client,
 * nav metadata) loads after hydration instead of inflating every workspace
 * route's initial bundle. Server layouts can't hold `ssr: false` dynamics,
 * hence this thin client wrapper.
 */
const CommandPalette = dynamic(() => import("@/components/common/CommandPalette"), {
  ssr: false,
});

export default function LazyCommandPalette() {
  return <CommandPalette />;
}
