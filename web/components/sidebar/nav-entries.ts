import { LEARNING_HUB, READING_HOME } from '@/lib/learning-routes'
import {
  BookMarked,
  BookText,
  Bot,
  ClipboardCheck,
  FlaskConical,
  Globe,
  GraduationCap,
  HeartHandshake,
  House,
  LayoutDashboard,
  LayoutGrid,
  LifeBuoy,
  ListChecks,
  Network,
  PenLine,
  Settings,
  Smartphone,
  Sparkles,
  type LucideIcon,
} from 'lucide-react'

import type { Capability } from '@/lib/capability-routes'

/**
 * Top-level navigation section. Sections are presentation-only: they render a
 * small heading whenever the group of the row below differs from the row
 * above, so a learner's own arrangement (``lib/sidebar-layout.ts``) simply
 * re-labels where it reorders — sections never block dragging.
 */
export type NavSection = 'testing' | 'knowledge' | 'agents' | 'learning'

export interface NavEntry {
  href: string
  /**
   * Canonical product name, doubling as the i18n key (English source = key).
   * The locales files map it to the *same* name in English and to its one
   * approved translation — see docs/design/terminology.md. Never rename a
   * label without updating both locale files in the same commit.
   */
  label: string
  icon: LucideIcon
  tooltipKey?: string
  section: NavSection
  defaultCollapsed?: boolean
  /**
   * Match the pathname exactly instead of by prefix. Set this on a hub entry
   * when one of its children also has a top-level entry (Document Study lives
   * under the Study Center's route prefix), so the two never highlight at once.
   */
  exact?: boolean
  /** Model capability this feature needs; locked when the user lacks it. */
  requires?: Capability
}

/** Section headings, keyed for i18n; rendered in nav order. */
export const NAV_SECTION_LABELS: Record<NavSection, string> = {
  testing: 'Testing',
  knowledge: 'Knowledge Assets',
  agents: 'Agents',
  learning: 'Learning',
}

/**
 * The workspace features, in the order they ship in.
 *
 * This is the *default* arrangement, not the rendered one — a learner can
 * reorder these and fold the ones they don't use into "More"
 * (``lib/sidebar-layout.ts``). Adding an entry here places it for everyone,
 * including people who have already arranged their sidebar: it arrives next to
 * the neighbour it follows below rather than at the bottom of their list.
 *
 * Order is the information architecture: the testing platform leads, shared
 * knowledge assets follow, agents come next, and the legacy learning surfaces
 * trail last, folded into "More" by default.
 */
export const PRIMARY_NAV: NavEntry[] = [
  {
    href: '/dashboard',
    label: 'Dashboard',
    icon: LayoutDashboard,
    tooltipKey: 'Testing assets, review queue and running tasks.',
    section: 'testing',
  },
  {
    href: '/test-design',
    label: 'Test Design',
    icon: FlaskConical,
    tooltipKey: 'Generate test cases from requirements with AI.',
    section: 'testing',
    requires: 'llm',
  },
  {
    href: '/test-points',
    label: 'Test Point Review',
    icon: ClipboardCheck,
    tooltipKey: 'Review extracted test points before case generation.',
    section: 'testing',
  },
  {
    href: '/cases',
    label: 'Case Library',
    icon: ListChecks,
    tooltipKey: 'Browse, edit and export every generated test case.',
    section: 'testing',
  },
  {
    href: '/automation',
    label: 'Web Automation',
    icon: Globe,
    tooltipKey: 'Manage apps, environments and scripts; run suites and review reports. AI explores and repairs.',
    section: 'testing',
    // No `requires: 'llm'`: managing and running scripts needs no model; the
    // Explore page tells users without one that AI generation is unavailable.
  },
  {
    href: '/api-automation',
    label: 'API Automation',
    icon: Network,
    tooltipKey: 'Import API docs, generate and validate cases with rules + AI, run them and keep the suite healthy.',
    section: 'testing',
    // No `requires: 'llm'`: assets, cases and executions work without a model;
    // only generation / analysis need one and say so on their pages.
  },
  {
    href: '/app-automation',
    label: 'App Automation',
    icon: Smartphone,
    tooltipKey: 'Connect your computer and phones, run Maestro flows on real devices, review evidence and findings, and drive the phone from the web.',
    section: 'testing',
    // No `requires: 'llm'`: devices, projects, runs and device sessions work without
    // a model; only the chat expert needs one.
  },
  {
    href: '/co-writer',
    label: 'Test Docs',
    icon: PenLine,
    tooltipKey: 'Write test plans and reports with an AI co-writer.',
    section: 'testing',
  },
  {
    href: READING_HOME,
    label: 'Document Study',
    icon: BookText,
    tooltipKey: 'Read, parse and chat with source documents; feed them to test design.',
    section: 'knowledge',
    requires: 'llm',
  },
  {
    href: '/wiki',
    label: 'Knowledge Wiki',
    icon: BookMarked,
    tooltipKey: 'Structured knowledge compiled from your sources.',
    section: 'knowledge',
  },
  {
    href: '/space',
    label: 'Resource Center',
    icon: LayoutGrid,
    tooltipKey: 'Files, history and datasets in one place.',
    section: 'knowledge',
  },
  {
    href: '/agents',
    label: 'Subagents',
    icon: Bot,
    tooltipKey: 'Purpose-built agents for repeatable tasks.',
    section: 'agents',
  },
  {
    href: '/partners',
    label: 'Partners',
    icon: HeartHandshake,
    tooltipKey: 'Partners with their own persona and knowledge base.',
    section: 'agents',
    requires: 'llm',
  },
  {
    href: LEARNING_HUB,
    label: 'Study Center',
    icon: GraduationCap,
    tooltipKey: 'Books, practice and guided learning.',
    section: 'learning',
    defaultCollapsed: true,
    exact: true,
  },
]

export const SECONDARY_NAV: NavEntry[] = [
  {
    href: '/help',
    label: 'Help Center',
    icon: LifeBuoy,
    tooltipKey: 'Beginner guide: setup steps, first workflow and FAQ.',
    section: 'knowledge',
  },
  {
    href: '/showcase',
    label: 'Platform Highlights',
    icon: Sparkles,
    tooltipKey: 'Core features and engineering highlights of the platform.',
    section: 'knowledge',
  },
  { href: '/settings', label: 'Settings', icon: Settings, section: 'knowledge' },
]

/**
 * Home is rendered by ``SidebarHome`` above the feature list, not inside it —
 * clicking it resets to a fresh chat session rather than simply navigating.
 */
export const HOME_NAV_ENTRY: NavEntry = {
  href: '/chat',
  label: 'Home',
  icon: House,
  tooltipKey: 'Start a fresh conversation.',
  section: 'agents',
  requires: 'llm',
}

export const DEFAULT_COLLAPSED_NAV = PRIMARY_NAV.filter(entry => entry.defaultCollapsed).map(
  entry => entry.href
)

export const PRIMARY_NAV_HREFS = PRIMARY_NAV.map(entry => entry.href)

export const NAV_BY_HREF = new Map(
  [HOME_NAV_ENTRY, ...PRIMARY_NAV, ...SECONDARY_NAV].map(entry => [entry.href, entry])
)

export function isNavActive(pathname: string, href: string) {
  if (NAV_BY_HREF.get(href)?.exact) return pathname === href
  return pathname === href || pathname.startsWith(`${href}/`)
}
