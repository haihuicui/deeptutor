"use client";

import { useTranslation } from "react-i18next";
import { ArrowUpRight } from "lucide-react";

import {
  SettingRow,
  SettingSection,
  SettingsPageHeader,
} from "@/components/settings/shared";
import { normalizeVersionTag } from "@/lib/version";

export default function AboutSettingsPage() {
  const { t } = useTranslation();

  const currentVersion =
    normalizeVersionTag(process.env.NEXT_PUBLIC_APP_VERSION) ?? "—";

  return (
    <div data-tour="tour-about" className="pb-8">
      <SettingsPageHeader
        title={t("About")}
        description={t("但问智能 · Intelligent testing platform")}
      />

      <section className="relative mb-10 overflow-hidden border-y border-[var(--border)]/60 py-7">
        <div
          aria-hidden
          className="pointer-events-none absolute -right-12 -top-16 h-40 w-40 rounded-full border-[28px] border-[var(--foreground)]/[0.025]"
        />
        <div className="relative flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <div className="mb-2 flex items-center gap-2 text-[11px] font-medium uppercase tracking-[0.16em] text-[var(--muted-foreground)]">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              {t("Running version")}
            </div>
            <div className="font-serif text-[38px] font-semibold leading-none tracking-[-0.035em] text-[var(--foreground)]">
              {currentVersion}
            </div>
          </div>
        </div>
      </section>

      <SettingSection title={t("Software")}>
        <SettingRow
          title={t("Current version")}
          control={<CodeValue value={currentVersion} />}
        />
      </SettingSection>

      <SettingSection title={t("Product")}>
        <SettingRow
          title={t("但问智能")}
          description={t(
            "Enterprise-grade intelligent testing: use AI to test, and test AI itself.",
          )}
          control={<span className="text-[12.5px] text-[var(--muted-foreground)]">{t("北京慧测")}</span>}
        />
        <ResourceRow
          title={t("Official website")}
          description="www.huicewang.com"
          href="https://www.huicewang.com"
          icon={<ArrowUpRight className="h-4 w-4" />}
        />
      </SettingSection>
    </div>
  );
}

function CodeValue({ value }: { value: string }) {
  return (
    <code className="rounded-md bg-[var(--accent)]/60 px-2 py-1 text-[11.5px] tabular-nums text-[var(--foreground)]">
      {value}
    </code>
  );
}

function ResourceRow({
  title,
  description,
  href,
  icon,
}: {
  title: string;
  description: string;
  href: string;
  icon: React.ReactNode;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className="group flex items-center justify-between gap-5 border-t border-[var(--border)]/50 py-3.5 first:border-t-0"
    >
      <div>
        <div className="text-[13.5px] font-medium text-[var(--foreground)]">
          {title}
        </div>
        <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
          {description}
        </p>
      </div>
      <span className="text-[var(--muted-foreground)] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-[var(--foreground)]">
        {icon}
      </span>
    </a>
  );
}
