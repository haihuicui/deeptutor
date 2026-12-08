"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useTranslation } from "react-i18next";
import {
  ArrowRight,
  BookText,
  CheckCircle2,
  CircleAlert,
  ClipboardCheck,
  Code2,
  FlaskConical,
  KeyRound,
  LifeBuoy,
  ListChecks,
  Loader2,
  MonitorSmartphone,
  PenLine,
  Rocket,
  Sparkles,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { HOME_NAV_ENTRY, PRIMARY_NAV } from "@/components/sidebar/nav-entries";
import {
  fetchSettingsReadiness,
  readinessRowHref,
  type SettingsReadinessSnapshot,
} from "@/lib/settings-readiness";

/**
 * `/help` — the beginner's guide, written for someone who has never touched
 * the platform. Three jobs: get the required configuration done (steps +
 * live readiness self-check), walk the first testing workflow end to end,
 * and explain what every sidebar entry is for (feature map + FAQ).
 *
 * New registrants land here via `/login?registered=1` → `/help?welcome=1`.
 */

interface StepItem {
  icon: LucideIcon;
  titleKey: string;
  titleDefault: string;
  descKey: string;
  descDefault: string;
  actions: { href: string; labelKey: string; labelDefault: string }[];
}

const SETUP_STEPS: StepItem[] = [
  {
    icon: KeyRound,
    titleKey: "help.step1.title",
    titleDefault: "Connect a model provider",
    descKey: "help.step1.desc",
    descDefault:
      "Open Settings → Providers, paste your API key (any OpenAI-compatible service works), and save.",
    actions: [
      { href: "/settings#connections", labelKey: "help.step1.action", labelDefault: "Open Providers" },
    ],
  },
  {
    icon: Wrench,
    titleKey: "help.step2.title",
    titleDefault: "Pick a default model",
    descKey: "help.step2.desc",
    descDefault:
      "Under Settings → Language models, choose the default chat model. Optional: set an embedding model if you plan to build knowledge bases.",
    actions: [
      { href: "/settings#llm", labelKey: "help.step2.action1", labelDefault: "Language models" },
      { href: "/settings#embedding", labelKey: "help.step2.action2", labelDefault: "Embedding models" },
    ],
  },
  {
    icon: FlaskConical,
    titleKey: "help.step3.title",
    titleDefault: "Run your first generation",
    descKey: "help.step3.desc",
    descDefault:
      "Go to Test Design, paste or upload a requirement, and start an analysis. The pipeline streams every stage live.",
    actions: [
      { href: "/test-design", labelKey: "help.step3.action", labelDefault: "Open Test Design" },
    ],
  },
];

interface FlowItem {
  icon: LucideIcon;
  href: string;
  titleKey: string;
  titleDefault: string;
  descKey: string;
  descDefault: string;
}

const WORKFLOW: FlowItem[] = [
  {
    icon: BookText,
    href: "/learning/reading",
    titleKey: "help.flow.study",
    titleDefault: "1 · Document Study",
    descKey: "help.flow.studyDesc",
    descDefault: "Upload requirement documents; parse and chat with them to align on scope.",
  },
  {
    icon: FlaskConical,
    href: "/test-design",
    titleKey: "help.flow.design",
    titleDefault: "2 · Test Design",
    descKey: "help.flow.designDesc",
    descDefault: "Start an analysis: the agent researches, models scenarios and extracts test points.",
  },
  {
    icon: ClipboardCheck,
    href: "/test-points",
    titleKey: "help.flow.review",
    titleDefault: "3 · Test Point Review",
    descKey: "help.flow.reviewDesc",
    descDefault: "Approve, edit or reject each test point — every one shows its source quote.",
  },
  {
    icon: ListChecks,
    href: "/cases",
    titleKey: "help.flow.cases",
    titleDefault: "4 · Case Library",
    descKey: "help.flow.casesDesc",
    descDefault: "Approved points become cases. Browse, edit, and export them from the library.",
  },
  {
    icon: PenLine,
    href: "/co-writer",
    titleKey: "help.flow.docs",
    titleDefault: "5 · Test Docs",
    descKey: "help.flow.docsDesc",
    descDefault: "Co-write the test plan and final report with AI, grounded in your cases.",
  },
];

const FAQ: { qKey: string; qDefault: string; aKey: string; aDefault: string }[] = [
  {
    qKey: "help.faq.q1",
    qDefault: "Which model providers are supported?",
    aKey: "help.faq.a1",
    aDefault:
      "Any OpenAI-compatible API — OpenAI, DeepSeek, Qwen, Kimi, and self-hosted gateways. Add the provider under Settings → Providers, then select its models.",
  },
  {
    qKey: "help.faq.q2",
    qDefault: "What is the difference between review mode and direct mode?",
    aKey: "help.faq.a2",
    aDefault:
      "Review mode pauses after test-point extraction so a human approves each point before case generation; direct mode runs straight through. Both keep the full traceability chain — you can switch per batch.",
  },
  {
    qKey: "help.faq.q3",
    qDefault: "Do I need an embedding model?",
    aKey: "help.faq.a3",
    aDefault:
      "Only for knowledge-base features (Document Study retrieval, Knowledge Wiki, Partner knowledge). Plain test design works with just a chat model.",
  },
  {
    qKey: "help.faq.q4",
    qDefault: "Where do exported test cases go?",
    aKey: "help.faq.a4",
    aDefault:
      "The Case Library exports standard formats for test-management tools, and Test Docs assembles plans/reports you can download.",
  },
  {
    qKey: "help.faq.q5",
    qDefault: "Is my API key and data safe?",
    aKey: "help.faq.a5",
    aDefault:
      "Keys are stored server-side per account and never exposed to other users; each account's data is isolated in its own workspace.",
  },
];

function HelpPageContent() {
  const { t } = useTranslation();
  const searchParams = useSearchParams();
  const welcome = searchParams.get("welcome") === "1";

  const [readiness, setReadiness] = useState<SettingsReadinessSnapshot | null>(null);
  const [readinessError, setReadinessError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchSettingsReadiness()
      .then((snapshot) => {
        if (!cancelled) setReadiness(snapshot);
      })
      .catch(() => {
        if (!cancelled) setReadinessError(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const attentionRows =
    readiness?.rows.filter(
      (row) =>
        row.required &&
        row.state !== "enabled_verified" &&
        row.state !== "available_disabled",
    ) ?? [];

  return (
    <div className="mx-auto flex h-full w-full max-w-4xl flex-col gap-8 overflow-y-auto p-4 lg:p-8">
      {/* Header */}
      <header>
        <span className="mb-3 inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1 text-xs text-muted-foreground">
          <LifeBuoy className="h-3.5 w-3.5 text-primary" aria-hidden />
          {t("help.badge", { defaultValue: "Beginner's guide" })}
        </span>
        <h1 className="font-serif text-2xl font-semibold tracking-tight text-foreground lg:text-3xl">
          {t("help.title", { defaultValue: "Your first ten minutes with 但问智能" })}
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          {t("help.subtitle", {
            defaultValue:
              "Three setup steps, one guided workflow, and you will have your first AI-generated test cases.",
          })}
        </p>
      </header>

      {/* Welcome banner for fresh registrants */}
      {welcome && (
        <p className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300">
          {t("help.welcome", {
            defaultValue:
              "🎉 Account created — welcome! Start with Step 1 below; it takes about two minutes.",
          })}
        </p>
      )}

      {/* Roadmap notice — new users should know case generation is mile one.
          `shrink-0` is load-bearing: the page column is `flex flex-col h-full`,
          and an `overflow-hidden` flex child gets min-height:0 (CSS flexbox
          rule), so without it the browser crushes this card to 42px instead
          of scrolling the page. */}
      <section
        aria-label={t("help.roadmap.title", { defaultValue: "Coming soon" })}
        className="relative shrink-0 overflow-hidden rounded-2xl border border-primary/30 bg-gradient-to-br from-primary/10 via-card to-card p-5"
      >
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/15 text-primary">
            <Rocket className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            {/* Badge sits in a flex row, not inline with align-middle — the
                taller pill inflated the line box and pushed the title text
                toward the bottom of the card. */}
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-foreground">
                {t("help.roadmap.title", { defaultValue: "Coming soon: automation agents" })}
              </h2>
              <span className="inline-flex items-center rounded-full border border-primary/40 bg-primary/10 px-2 py-0.5 text-[10px] font-medium leading-none text-primary">
                {t("help.roadmap.badge", { defaultValue: "Coming soon" })}
              </span>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              {t("help.roadmap.desc", {
                defaultValue:
                  "Case generation is only the beginning. Upcoming agents will turn your approved cases directly into runnable API automation scripts and Web/mobile UI automation — with execution replay.",
              })}
            </p>
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background/70 px-2.5 py-1 text-foreground">
                <Code2 className="h-3.5 w-3.5 text-primary" aria-hidden />
                {t("help.roadmap.api", { defaultValue: "API automation agent" })}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background/70 px-2.5 py-1 text-foreground">
                <MonitorSmartphone className="h-3.5 w-3.5 text-primary" aria-hidden />
                {t("help.roadmap.ui", { defaultValue: "UI automation agent" })}
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* Setup steps */}
      <section aria-labelledby="help-setup">
        <h2 id="help-setup" className="mb-3 text-base font-semibold text-foreground">
          {t("help.setup.title", { defaultValue: "Get configured" })}
        </h2>
        <ol className="grid gap-3 lg:grid-cols-3">
          {SETUP_STEPS.map((step, index) => (
            <li
              key={step.titleKey}
              className="flex flex-col rounded-2xl border border-border bg-card p-5"
            >
              <div className="mb-3 flex items-center gap-2.5">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-primary/10 text-primary">
                  <step.icon className="h-4 w-4" aria-hidden />
                </span>
                <span className="text-xs font-medium text-muted-foreground tabular-nums">
                  {t("help.stepLabel", { defaultValue: "Step {{n}}", n: index + 1 })}
                </span>
              </div>
              <h3 className="text-sm font-semibold text-foreground">
                {t(step.titleKey, { defaultValue: step.titleDefault })}
              </h3>
              <p className="mt-1.5 flex-1 text-xs leading-relaxed text-muted-foreground">
                {t(step.descKey, { defaultValue: step.descDefault })}
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                {step.actions.map((action) => (
                  <Link
                    key={action.href}
                    href={action.href}
                    className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
                  >
                    {t(action.labelKey, { defaultValue: action.labelDefault })}
                    <ArrowRight className="h-3 w-3" aria-hidden />
                  </Link>
                ))}
              </div>
            </li>
          ))}
        </ol>
      </section>

      {/* Live readiness self-check */}
      <section
        aria-labelledby="help-readiness"
        className="rounded-2xl border border-border bg-card p-5"
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 id="help-readiness" className="text-base font-semibold text-foreground">
            {t("help.readiness.title", { defaultValue: "Configuration self-check" })}
          </h2>
          <Link
            href="/settings"
            className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
          >
            {t("help.readiness.openSettings", { defaultValue: "Open full settings" })}
            <ArrowRight className="h-3 w-3" aria-hidden />
          </Link>
        </div>
        {readiness === null && !readinessError && (
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
            {t("help.readiness.loading", { defaultValue: "Checking your configuration…" })}
          </p>
        )}
        {readinessError && (
          <p className="text-xs text-muted-foreground">
            {t("help.readiness.error", {
              defaultValue: "Could not run the self-check — open Settings to review configuration.",
            })}
          </p>
        )}
        {readiness &&
          (attentionRows.length === 0 ? (
            <p className="flex items-center gap-2 text-sm text-emerald-600 dark:text-emerald-400">
              <CheckCircle2 className="h-4 w-4" aria-hidden />
              {t("help.readiness.ok", {
                defaultValue: "All required services are configured — you are ready to generate.",
              })}
            </p>
          ) : (
            <ul className="space-y-2">
              {attentionRows.slice(0, 5).map((row) => {
                const href = readinessRowHref(row.id);
                return (
                  <li key={row.id} className="flex items-center gap-2 text-sm">
                    <CircleAlert
                      className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400"
                      aria-hidden
                    />
                    <span className="min-w-0 flex-1 truncate text-foreground">{row.label}</span>
                    {href && (
                      <Link href={href} className="shrink-0 text-xs text-primary hover:underline">
                        {t("help.readiness.fix", { defaultValue: "Fix" })}
                      </Link>
                    )}
                  </li>
                );
              })}
            </ul>
          ))}
      </section>

      {/* First workflow */}
      <section aria-labelledby="help-flow">
        <h2 id="help-flow" className="mb-1 text-base font-semibold text-foreground">
          {t("help.flow.title", { defaultValue: "Your first testing workflow" })}
        </h2>
        <p className="mb-4 text-xs text-muted-foreground">
          {t("help.flow.subtitle", {
            defaultValue: "Five surfaces, one straight line from requirement to report.",
          })}
        </p>
        <ol className="space-y-2">
          {WORKFLOW.map((item) => (
            <li key={item.titleKey}>
              <Link
                href={item.href}
                className="group flex items-start gap-3 rounded-2xl border border-border bg-card p-4 transition-all hover:-translate-y-0.5 hover:shadow-md"
              >
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                  <item.icon className="h-4 w-4" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-foreground">
                    {t(item.titleKey, { defaultValue: item.titleDefault })}
                  </span>
                  <span className="mt-0.5 block text-xs leading-relaxed text-muted-foreground">
                    {t(item.descKey, { defaultValue: item.descDefault })}
                  </span>
                </span>
                <ArrowRight
                  className="mt-1.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5"
                  aria-hidden
                />
              </Link>
            </li>
          ))}
        </ol>
      </section>

      {/* Feature map */}
      <section aria-labelledby="help-map">
        <h2 id="help-map" className="mb-3 text-base font-semibold text-foreground">
          {t("help.map.title", { defaultValue: "What every menu entry does" })}
        </h2>
        <div className="grid gap-2 sm:grid-cols-2">
          {[HOME_NAV_ENTRY, ...PRIMARY_NAV].map((entry) => (
            <Link
              key={entry.href}
              href={entry.href}
              className="flex items-start gap-3 rounded-xl border border-border bg-card px-4 py-3 transition-colors hover:bg-muted"
            >
              <entry.icon className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden />
              <span className="min-w-0">
                <span className="block text-sm font-medium text-foreground">{t(entry.label)}</span>
                {entry.tooltipKey && (
                  <span className="mt-0.5 block text-xs text-muted-foreground">
                    {t(entry.tooltipKey)}
                  </span>
                )}
              </span>
            </Link>
          ))}
        </div>
      </section>

      {/* FAQ */}
      <section aria-labelledby="help-faq">
        <h2 id="help-faq" className="mb-3 text-base font-semibold text-foreground">
          {t("help.faq.title", { defaultValue: "Common questions" })}
        </h2>
        <div className="space-y-2">
          {FAQ.map((item) => (
            <details
              key={item.qKey}
              className="group rounded-xl border border-border bg-card px-4 py-3 open:bg-muted/40"
            >
              <summary className="cursor-pointer list-none text-sm font-medium text-foreground marker:hidden">
                {t(item.qKey, { defaultValue: item.qDefault })}
              </summary>
              <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
                {t(item.aKey, { defaultValue: item.aDefault })}
              </p>
            </details>
          ))}
        </div>
      </section>

      {/* Showcase cross-link */}
      <Link
        href="/showcase"
        className="group flex items-center gap-3 rounded-2xl border border-primary/30 bg-primary/5 p-4 transition-colors hover:bg-primary/10"
      >
        <Sparkles className="h-5 w-5 shrink-0 text-primary" aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium text-foreground">
            {t("help.showcase.title", { defaultValue: "See what else the platform can do" })}
          </span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            {t("help.showcase.desc", {
              defaultValue: "Core features, engineering highlights, and what the course teaches you to build.",
            })}
          </span>
        </span>
        <ArrowRight
          className="h-4 w-4 shrink-0 text-primary transition-transform group-hover:translate-x-0.5"
          aria-hidden
        />
      </Link>
    </div>
  );
}

export default function HelpPage() {
  return (
    <Suspense>
      <HelpPageContent />
    </Suspense>
  );
}
