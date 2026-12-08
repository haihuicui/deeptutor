"use client";

import Link from "next/link";
import { useTranslation } from "react-i18next";
import {
  Activity,
  ArrowRight,
  BookMarked,
  BookText,
  Bot,
  CheckCircle2,
  ClipboardCheck,
  Code2,
  Crosshair,
  FlaskConical,
  GitBranch,
  GraduationCap,
  HeartHandshake,
  Keyboard,
  Languages,
  Layers,
  ListChecks,
  MonitorSmartphone,
  Network,
  PenLine,
  Quote,
  Rocket,
  Route,
  Search,
  ShieldCheck,
  Sparkles,
  Wand2,
  Workflow,
  XCircle,
  Zap,
  type LucideIcon,
} from "lucide-react";

/**
 * `/showcase` — the public product tour. Three jobs, top to bottom:
 * hook a first-time visitor (hero + stats), prove the platform is real
 * (features + engineering signals), and convert a prospective student
 * (course CTA). All copy ships as i18n keys with zh translations in
 * ``locales/zh/app.json`` — this page is Chinese-first by design.
 *
 * The page makes no API calls, so it renders for anonymous visitors and is
 * linked from the login/register screens.
 */

interface StatItem {
  value: string;
  labelKey: string;
  labelDefault: string;
}

const STATS: StatItem[] = [
  { value: "5", labelKey: "showcase.stat.pipeline", labelDefault: "AI pipeline stages" },
  { value: "20+", labelKey: "showcase.stat.channels", labelDefault: "IM channels" },
  { value: "8", labelKey: "showcase.stat.engines", labelDefault: "knowledge engines" },
  { value: "1000+", labelKey: "showcase.stat.tests", labelDefault: "automated tests" },
];

interface FeatureItem {
  icon: LucideIcon;
  titleKey: string;
  titleDefault: string;
  descKey: string;
  descDefault: string;
}

const FEATURES: FeatureItem[] = [
  {
    icon: FlaskConical,
    titleKey: "showcase.feature.testDesign",
    titleDefault: "AI Test Design",
    descKey: "showcase.feature.testDesignDesc",
    descDefault:
      "Feed it a requirement document; agents research, model scenarios and generate cases end to end.",
  },
  {
    icon: ClipboardCheck,
    titleKey: "showcase.feature.pointReview",
    titleDefault: "Test Point Review",
    descKey: "showcase.feature.pointReviewDesc",
    descDefault:
      "Test points are first-class entities: two-level structure, verifiable source quotes, human gate before generation.",
  },
  {
    icon: ListChecks,
    titleKey: "showcase.feature.caseLibrary",
    titleDefault: "Case Library",
    descKey: "showcase.feature.caseLibraryDesc",
    descDefault:
      "Every case categorized, prioritized, searchable, editable and exportable — coverage at a glance.",
  },
  {
    icon: PenLine,
    titleKey: "showcase.feature.testDocs",
    titleDefault: "AI Test Docs",
    descKey: "showcase.feature.testDocsDesc",
    descDefault:
      "Test plans and reports co-written with AI, grounded in your actual cases and knowledge base.",
  },
  {
    icon: BookText,
    titleKey: "showcase.feature.docStudy",
    titleDefault: "Document Study",
    descKey: "showcase.feature.docStudyDesc",
    descDefault:
      "Parse, read and chat with requirement documents, then hand them to test design in one click.",
  },
  {
    icon: BookMarked,
    titleKey: "showcase.feature.wiki",
    titleDefault: "Knowledge Wiki",
    descKey: "showcase.feature.wikiDesc",
    descDefault:
      "Repositories and documents compile into a structured, queryable knowledge wiki automatically.",
  },
  {
    icon: HeartHandshake,
    titleKey: "showcase.feature.partners",
    titleDefault: "Partner Experts",
    descKey: "showcase.feature.partnersDesc",
    descDefault:
      "AI experts with their own persona and knowledge base, reachable through 20+ IM channels.",
  },
  {
    icon: Bot,
    titleKey: "showcase.feature.subagents",
    titleDefault: "Subagents",
    descKey: "showcase.feature.subagentsDesc",
    descDefault:
      "Purpose-built agents package repeatable testing workflows into one-click runs.",
  },
];

interface TechItem {
  icon: LucideIcon;
  titleKey: string;
  titleDefault: string;
  descKey: string;
  descDefault: string;
}

const TECH: TechItem[] = [
  {
    icon: Workflow,
    titleKey: "showcase.tech.pipeline",
    titleDefault: "Five-stage agent pipeline",
    descKey: "showcase.tech.pipelineDesc",
    descDefault:
      "Explore → Model → Extract → Validate → Generate, streamed live so you watch the reasoning happen.",
  },
  {
    icon: Quote,
    titleKey: "showcase.tech.traceability",
    titleDefault: "Verifiable traceability",
    descKey: "showcase.tech.traceabilityDesc",
    descDefault:
      "Every test point carries a source quote the server can verify — hallucinated coverage has nowhere to hide.",
  },
  {
    icon: Route,
    titleKey: "showcase.tech.dualMode",
    titleDefault: "Review or direct mode",
    descKey: "showcase.tech.dualModeDesc",
    descDefault:
      "Gate generation behind human review, or run fully automatic — switch per batch without losing lineage.",
  },
  {
    icon: Layers,
    titleKey: "showcase.tech.multiModel",
    titleDefault: "Multi-model, multi-user",
    descKey: "showcase.tech.multiModelDesc",
    descDefault:
      "OpenAI-compatible provider layer with per-user model isolation and capability detection.",
  },
  {
    icon: GitBranch,
    titleKey: "showcase.tech.rag",
    titleDefault: "Eight knowledge engines",
    descKey: "showcase.tech.ragDesc",
    descDefault:
      "AnythingChatRAG, GraphRAG, LlamaIndex and more — pick the retrieval engine that fits each knowledge base.",
  },
  {
    icon: Languages,
    titleKey: "showcase.tech.prompts",
    titleDefault: "Bilingual prompt engineering",
    descKey: "showcase.tech.promptsDesc",
    descDefault:
      "Chinese and English prompt templates tuned independently, so domestic and overseas models both perform at their best.",
  },
  {
    icon: Activity,
    titleKey: "showcase.tech.realtime",
    titleDefault: "Real-time task stream",
    descKey: "showcase.tech.realtimeDesc",
    descDefault:
      "A WebSocket task center with live progress, logs and interruption recovery for long-running generations.",
  },
  {
    icon: Keyboard,
    titleKey: "showcase.tech.keyboard",
    titleDefault: "Keyboard-driven review",
    descKey: "showcase.tech.keyboardDesc",
    descDefault:
      "The review queue is fully keyboard-operable — hundreds of test points cleared in minutes, not hours.",
  },
  {
    icon: ShieldCheck,
    titleKey: "showcase.tech.engineering",
    titleDefault: "Enterprise engineering",
    descKey: "showcase.tech.engineeringDesc",
    descDefault:
      "Type-safe contracts, WebSocket task streams, 1000+ automated tests across backend and frontend.",
  },
];

/** The five-stage pipeline strip — the platform's signature visual. */
const PIPELINE: { icon: LucideIcon; key: string; title: string; desc: string }[] = [
  {
    icon: Search,
    key: "explore",
    title: "Explore",
    desc: "Reads your requirement material and compiles research notes.",
  },
  {
    icon: Network,
    key: "model",
    title: "Model",
    desc: "Builds a business-scenario tree before writing anything.",
  },
  {
    icon: Crosshair,
    key: "extract",
    title: "Extract",
    desc: "Scenario × test type → test points, each with a source quote.",
  },
  {
    icon: ShieldCheck,
    key: "validate",
    title: "Validate",
    desc: "Quote verifiability, dedup and coverage balance — by rule, not vibes.",
  },
  {
    icon: Wand2,
    key: "generate",
    title: "Generate",
    desc: "Approved points expand into full, exportable test cases.",
  },
];

/** Pain-point comparison: rows pair the old way with the DeepTutor way. */
const COMPARE_ROWS: { badKey: string; bad: string; goodKey: string; good: string }[] = [
  {
    badKey: "showcase.compare.bad1",
    bad: "Reading requirements and writing cases by hand takes days",
    goodKey: "showcase.compare.good1",
    good: "A full case set in minutes, reviewed by a human before use",
  },
  {
    badKey: "showcase.compare.bad2",
    bad: "Coverage depends on individual experience — misses are common",
    goodKey: "showcase.compare.good2",
    good: "Scenario tree × test-type matrix gives systematic coverage",
  },
  {
    badKey: "showcase.compare.bad3",
    bad: "AI-generated cases come with no evidence — nobody dares ship them",
    goodKey: "showcase.compare.good3",
    good: "Every test point carries a server-verifiable source quote",
  },
  {
    badKey: "showcase.compare.bad4",
    bad: "Cases scattered across spreadsheets, impossible to trace",
    goodKey: "showcase.compare.good4",
    good: "One case library: review, edit, export, full audit trail",
  },
];

/** Announced-but-not-shipped capability — the automation agents on the way. */
const ROADMAP: { icon: LucideIcon; key: string; title: string; desc: string }[] = [
  {
    icon: Code2,
    key: "api",
    title: "API automation agent",
    desc: "Turns approved cases directly into runnable API test scripts.",
  },
  {
    icon: MonitorSmartphone,
    key: "ui",
    title: "UI automation agent",
    desc: "Drives Web and mobile UI automation from cases, with execution replay.",
  },
];

export default function ShowcasePage() {
  const { t } = useTranslation();

  return (
    <div className="flex min-h-screen flex-col">
      {/* Top bar */}
      <header className="sticky top-0 z-10 border-b border-[var(--border)] bg-[var(--background)]/80 backdrop-blur">
        <div className="mx-auto flex h-14 w-full max-w-6xl items-center gap-3 px-4 lg:px-6">
          <Link href="/showcase" className="flex items-center gap-2">
            <img src="/logo.svg" alt="但问智能" className="h-7 w-7 select-none" draggable={false} />
            <span className="font-serif text-base font-semibold tracking-tight">但问智能</span>
          </Link>
          <nav className="ml-auto flex items-center gap-2">
            <Link
              href="/login"
              className="rounded-lg px-3 py-1.5 text-sm text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
            >
              {t("Sign in")}
            </Link>
            <Link
              href="/register"
              className="rounded-lg bg-[var(--primary)] px-3.5 py-1.5 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
            >
              {t("showcase.nav.cta", { defaultValue: "Try it free" })}
            </Link>
          </nav>
        </div>
      </header>

      <main className="flex-1">
        {/* Hero */}
        <section className="relative overflow-hidden">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 bg-[radial-gradient(60%_50%_at_50%_0%,var(--primary)_0%,transparent_70%)] opacity-[0.08]"
          />
          <div className="relative mx-auto flex w-full max-w-6xl flex-col items-center px-4 pb-16 pt-20 text-center lg:px-6 lg:pt-28">
            <span className="mb-5 inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--muted-foreground)]">
              <Sparkles className="h-3.5 w-3.5 text-[var(--primary)]" aria-hidden />
              {t("showcase.hero.badge", { defaultValue: "Enterprise agent testing platform" })}
            </span>
            <h1 className="max-w-3xl font-serif text-4xl font-semibold leading-tight tracking-tight lg:text-5xl">
              {t("showcase.hero.title", { defaultValue: "Requirements in, test cases out." })}
            </h1>
            <p className="mt-5 max-w-2xl text-base leading-relaxed text-[var(--muted-foreground)] lg:text-lg">
              {t("showcase.hero.subtitle", {
                defaultValue:
                  "DeepTutor hands the whole journey — requirement → test points → cases → docs — to an agent pipeline. Humans keep the two jobs that matter: review and decide.",
              })}
            </p>
            <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
              <Link
                href="/register"
                className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-[var(--primary-foreground)] shadow-sm transition-all hover:opacity-90 hover:shadow-md"
              >
                {t("showcase.hero.primaryCta", { defaultValue: "Start free" })}
                <ArrowRight className="h-4 w-4" aria-hidden />
              </Link>
              <Link
                href="/login"
                className="inline-flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--card)] px-6 py-3 text-sm font-medium transition-colors hover:bg-[var(--muted)]"
              >
                {t("Sign in")}
              </Link>
            </div>
            <p className="mt-6 text-xs text-[var(--muted-foreground)]">
              {t("showcase.hero.courseNote", {
                defaultValue:
                  "This platform is the course capstone — finish the course and you can build a system like this yourself.",
              })}
            </p>
          </div>

          {/* Stats band */}
          <div className="relative border-y border-[var(--border)] bg-[var(--card)]/60">
            <dl className="mx-auto grid w-full max-w-6xl grid-cols-2 gap-6 px-4 py-8 lg:grid-cols-4 lg:px-6">
              {STATS.map((stat) => (
                <div key={stat.labelKey} className="text-center">
                  <dd className="font-serif text-3xl font-semibold text-[var(--primary)] lg:text-4xl">
                    {stat.value}
                  </dd>
                  <dt className="mt-1 text-xs text-[var(--muted-foreground)] lg:text-sm">
                    {t(stat.labelKey, { defaultValue: stat.labelDefault })}
                  </dt>
                </div>
              ))}
            </dl>
          </div>
        </section>

        {/* Pipeline strip */}
        <section className="mx-auto w-full max-w-6xl px-4 pt-16 lg:px-6 lg:pt-24">
          <div className="mb-8 max-w-2xl">
            <h2 className="font-serif text-2xl font-semibold tracking-tight lg:text-3xl">
              {t("showcase.pipeline.title", { defaultValue: "How one requirement becomes a case set" })}
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-[var(--muted-foreground)] lg:text-base">
              {t("showcase.pipeline.subtitle", {
                defaultValue:
                  "A five-stage pipeline with an optional human gate — every stage streams live to your screen.",
              })}
            </p>
          </div>
          <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {PIPELINE.map((stage, index) => (
              <li key={stage.key} className="relative">
                <div className="flex h-full flex-col rounded-2xl border border-[var(--border)] bg-[var(--card)] p-4 transition-all hover:-translate-y-0.5 hover:border-[var(--primary)]/40 hover:shadow-md">
                  <div className="mb-3 flex items-center justify-between">
                    <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--primary)]/10 text-[var(--primary)]">
                      <stage.icon className="h-4 w-4" aria-hidden />
                    </span>
                    <span className="font-serif text-xs font-semibold text-[var(--muted-foreground)] tabular-nums">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                  </div>
                  <h3 className="text-sm font-semibold">
                    {t(`showcase.pipeline.${stage.key}`, { defaultValue: stage.title })}
                  </h3>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--muted-foreground)]">
                    {t(`showcase.pipeline.${stage.key}Desc`, { defaultValue: stage.desc })}
                  </p>
                </div>
                {index < PIPELINE.length - 1 && (
                  <ArrowRight
                    aria-hidden
                    className="absolute -right-2.5 top-1/2 z-10 hidden h-4 w-4 -translate-y-1/2 text-[var(--primary)] lg:block"
                  />
                )}
              </li>
            ))}
          </ol>
        </section>

        {/* Core features */}
        <section className="mx-auto w-full max-w-6xl px-4 py-16 lg:px-6 lg:py-24">
          <div className="mb-10 max-w-2xl">
            <h2 className="font-serif text-2xl font-semibold tracking-tight lg:text-3xl">
              {t("showcase.features.title", { defaultValue: "One platform, the whole testing loop" })}
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-[var(--muted-foreground)] lg:text-base">
              {t("showcase.features.subtitle", {
                defaultValue:
                  "From reading the requirement to exporting the report — every step is a surface you already saw in the sidebar.",
              })}
            </p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {FEATURES.map((feature) => (
              <article
                key={feature.titleKey}
                className="group rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 transition-all hover:-translate-y-0.5 hover:shadow-md"
              >
                <span className="mb-3 inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--primary)]/10 text-[var(--primary)]">
                  <feature.icon className="h-5 w-5" aria-hidden />
                </span>
                <h3 className="text-sm font-semibold">
                  {t(feature.titleKey, { defaultValue: feature.titleDefault })}
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--muted-foreground)]">
                  {t(feature.descKey, { defaultValue: feature.descDefault })}
                </p>
              </article>
            ))}
          </div>
        </section>

        {/* Old way vs DeepTutor */}
        <section className="mx-auto w-full max-w-6xl px-4 pb-16 lg:px-6 lg:pb-24">
          <div className="overflow-hidden rounded-3xl border border-[var(--border)]">
            <div className="grid md:grid-cols-2">
              <div className="bg-[var(--muted)]/50 p-6 lg:p-8">
                <h3 className="text-sm font-semibold text-[var(--muted-foreground)]">
                  {t("showcase.compare.oldTitle", { defaultValue: "The old way" })}
                </h3>
                <ul className="mt-4 space-y-3.5">
                  {COMPARE_ROWS.map((row) => (
                    <li key={row.badKey} className="flex items-start gap-2.5 text-sm text-[var(--muted-foreground)]">
                      <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--destructive)]/70" aria-hidden />
                      <span className="leading-relaxed">{t(row.badKey, { defaultValue: row.bad })}</span>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="border-t border-[var(--border)] bg-[var(--card)] p-6 md:border-l md:border-t-0 lg:p-8">
                <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--foreground)]">
                  <img src="/logo.svg" alt="" className="h-4 w-4 select-none" draggable={false} />
                  {t("showcase.compare.newTitle", { defaultValue: "With 但问智能" })}
                </h3>
                <ul className="mt-4 space-y-3.5">
                  {COMPARE_ROWS.map((row) => (
                    <li key={row.goodKey} className="flex items-start gap-2.5 text-sm text-[var(--foreground)]">
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" aria-hidden />
                      <span className="leading-relaxed">{t(row.goodKey, { defaultValue: row.good })}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        </section>

        {/* Technical edge */}
        <section className="border-y border-[var(--border)] bg-[var(--card)]/60">
          <div className="mx-auto w-full max-w-6xl px-4 py-16 lg:px-6 lg:py-24">
            <div className="mb-10 max-w-2xl">
              <h2 className="font-serif text-2xl font-semibold tracking-tight lg:text-3xl">
                {t("showcase.tech.title", { defaultValue: "Why it holds up in production" })}
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-[var(--muted-foreground)] lg:text-base">
                {t("showcase.tech.subtitle", {
                  defaultValue:
                    "Not a demo toy — the engineering underneath is what an enterprise deployment actually needs.",
                })}
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {TECH.map((item) => (
                <article
                  key={item.titleKey}
                  className="rounded-2xl border border-[var(--border)] bg-[var(--background)] p-5"
                >
                  <span className="mb-3 inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--primary)]/10 text-[var(--primary)]">
                    <item.icon className="h-5 w-5" aria-hidden />
                  </span>
                  <h3 className="text-sm font-semibold">
                    {t(item.titleKey, { defaultValue: item.titleDefault })}
                  </h3>
                  <p className="mt-1.5 text-xs leading-relaxed text-[var(--muted-foreground)]">
                    {t(item.descKey, { defaultValue: item.descDefault })}
                  </p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* Roadmap — automation agents coming next */}
        <section className="mx-auto w-full max-w-6xl px-4 pb-16 lg:px-6 lg:pb-24">
          <div className="relative overflow-hidden rounded-3xl border border-[var(--primary)]/30 bg-gradient-to-br from-[var(--primary)]/10 via-[var(--card)] to-[var(--card)] p-6 lg:p-10">
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--primary)]/15 text-[var(--primary)]">
                <Rocket className="h-5 w-5" aria-hidden />
              </span>
              <div>
                <h2 className="font-serif text-xl font-semibold tracking-tight lg:text-2xl">
                  {t("showcase.roadmap.title", { defaultValue: "Coming next: from cases to automation" })}
                </h2>
                <p className="mt-1 text-xs text-[var(--muted-foreground)] lg:text-sm">
                  {t("showcase.roadmap.subtitle", {
                    defaultValue:
                      "Case generation is only the first mile — approved cases become executable automation next.",
                  })}
                </p>
              </div>
            </div>
            <div className="mt-6 grid gap-4 sm:grid-cols-2">
              {ROADMAP.map((item) => (
                <article
                  key={item.key}
                  className="rounded-2xl border border-[var(--border)] bg-[var(--background)]/80 p-5 backdrop-blur"
                >
                  <div className="mb-3 flex items-center justify-between">
                    <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--primary)]/10 text-[var(--primary)]">
                      <item.icon className="h-4 w-4" aria-hidden />
                    </span>
                    <span className="rounded-full border border-[var(--primary)]/40 bg-[var(--primary)]/10 px-2.5 py-0.5 text-[10px] font-medium text-[var(--primary)]">
                      {t("showcase.roadmap.badge", { defaultValue: "Coming soon" })}
                    </span>
                  </div>
                  <h3 className="text-sm font-semibold">
                    {t(`showcase.roadmap.${item.key}`, { defaultValue: item.title })}
                  </h3>
                  <p className="mt-1.5 text-xs leading-relaxed text-[var(--muted-foreground)]">
                    {t(`showcase.roadmap.${item.key}Desc`, { defaultValue: item.desc })}
                  </p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* Course CTA */}
        <section className="mx-auto w-full max-w-6xl px-4 py-16 lg:px-6 lg:py-24">
          <div className="relative overflow-hidden rounded-3xl border border-[var(--border)] bg-[var(--card)] px-6 py-12 text-center lg:px-12 lg:py-16">
            <div
              aria-hidden
              className="pointer-events-none absolute inset-0 bg-[radial-gradient(50%_60%_at_50%_100%,var(--primary)_0%,transparent_70%)] opacity-[0.07]"
            />
            <div className="relative">
              <span className="mb-4 inline-flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--primary)]/10 text-[var(--primary)]">
                <GraduationCap className="h-5 w-5" aria-hidden />
              </span>
              <h2 className="mx-auto max-w-2xl font-serif text-2xl font-semibold tracking-tight lg:text-3xl">
                {t("showcase.course.title", {
                  defaultValue: "Don't just use it — learn to build it.",
                })}
              </h2>
              <p className="mx-auto mt-4 max-w-2xl text-sm leading-relaxed text-[var(--muted-foreground)] lg:text-base">
                {t("showcase.course.subtitle", {
                  defaultValue:
                    "Every screen on this platform is a lesson: agent pipeline orchestration, RAG knowledge engines, 20+ channel integrations, streaming front-end architecture, enterprise multi-tenancy. The course walks you through building each one.",
                })}
              </p>
              <ul className="mx-auto mt-6 flex max-w-3xl flex-wrap items-center justify-center gap-x-6 gap-y-2 text-xs text-[var(--muted-foreground)]">
                {(
                  [
                    ["showcase.course.point1", "Agent pipeline design"],
                    ["showcase.course.point2", "RAG & knowledge graphs"],
                    ["showcase.course.point3", "Multi-channel IM bots"],
                    ["showcase.course.point4", "Production-grade front end"],
                  ] as const
                ).map(([key, fallback]) => (
                  <li key={key} className="inline-flex items-center gap-1.5">
                    <Zap className="h-3.5 w-3.5 text-[var(--primary)]" aria-hidden />
                    {t(key, { defaultValue: fallback })}
                  </li>
                ))}
              </ul>
              <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                <Link
                  href="/register"
                  className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-6 py-3 text-sm font-medium text-[var(--primary-foreground)] shadow-sm transition-all hover:opacity-90 hover:shadow-md"
                >
                  {t("showcase.course.cta", { defaultValue: "Try the platform, then build it" })}
                  <ArrowRight className="h-4 w-4" aria-hidden />
                </Link>
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-[var(--border)]">
        <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-xs text-[var(--muted-foreground)] lg:px-6">
          <span className="inline-flex items-center gap-2">
            <img src="/logo.svg" alt="" className="h-4 w-4 select-none" draggable={false} />
            {t("brand.tagline", { defaultValue: "但问智能 · 智能测试平台" })}
          </span>
          <span className="inline-flex items-center gap-4">
            <Link href="/login" className="hover:text-[var(--foreground)] hover:underline">
              {t("Sign in")}
            </Link>
            <Link href="/register" className="hover:text-[var(--foreground)] hover:underline">
              {t("Create account")}
            </Link>
          </span>
        </div>
      </footer>
    </div>
  );
}
