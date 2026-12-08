"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  AudioLines,
  Brain,
  Database,
  Image as ImageIcon,
  KeyRound,
  ListChecks,
  Loader2,
  RefreshCw,
  Search,
  UserRoundCog,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { invalidateLLMOptionsCache } from "@/lib/llm-options";
import {
  fetchPersonalCatalog,
  reseedPersonalCatalog,
} from "@/lib/personal-settings-api";

type CatalogModel = { id?: string; model?: string };
type CatalogProfile = { models?: CatalogModel[] };
type CatalogService = {
  profiles?: CatalogProfile[];
  active_profile_id?: string | null;
};
type PersonalCatalog = {
  services?: Record<string, CatalogService | undefined>;
};

const SERVICE_TILES: {
  service: string;
  href: string;
  labelKey: string;
  icon: typeof Brain;
}[] = [
  { service: "llm", href: "/settings/llm", labelKey: "Language models", icon: Brain },
  {
    service: "task",
    href: "/settings/task-models",
    labelKey: "Task models",
    icon: ListChecks,
  },
  {
    service: "embedding",
    href: "/settings/embedding",
    labelKey: "Embedding models",
    icon: Database,
  },
  { service: "search", href: "/settings/search", labelKey: "Search", icon: Search },
  { service: "voice", href: "/settings/voice", labelKey: "Voice", icon: AudioLines },
  {
    service: "multimodal",
    href: "/settings/multimodal",
    labelKey: "Multimodal generation",
    icon: ImageIcon,
  },
];

function serviceConfigured(
  catalog: PersonalCatalog | null,
  service: string,
): boolean {
  const profiles =
    service === "voice"
      ? [
          ...(catalog?.services?.tts?.profiles ?? []),
          ...(catalog?.services?.stt?.profiles ?? []),
        ]
      : service === "multimodal"
        ? [
            ...(catalog?.services?.imagegen?.profiles ?? []),
            ...(catalog?.services?.videogen?.profiles ?? []),
          ]
        : (catalog?.services?.[service]?.profiles ?? []);
  return profiles.some(
    (profile) =>
      service === "search" || (profile.models ?? []).some((m) => m.model),
  );
}

export default function PersonalSettingsSection() {
  const { t } = useTranslation();
  const { reloadSettings, setToast } = useSettings();
  const [catalog, setCatalog] = useState<PersonalCatalog | null>(null);
  const [busy, setBusy] = useState<"loading" | "reseed" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmReseed, setConfirmReseed] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const payload = await fetchPersonalCatalog();
      setCatalog(payload.catalog as PersonalCatalog);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, []);

  useEffect(() => {
    setBusy("loading");
    void load().finally(() => setBusy(null));
  }, [load]);

  const reseed = async () => {
    setBusy("reseed");
    setError(null);
    try {
      await reseedPersonalCatalog();
      invalidateLLMOptionsCache();
      await reloadSettings();
      await load();
      setToast(t("Platform configuration imported — enter your own API keys."));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
      setConfirmReseed(false);
    }
  };

  const configuredCount = useMemo(
    () =>
      catalog
        ? SERVICE_TILES.filter((tile) => serviceConfigured(catalog, tile.service))
            .length
        : 0,
    [catalog],
  );

  if (busy === "loading" && catalog === null) {
    return (
      <div className="flex min-h-48 items-center justify-center gap-2 text-sm text-[var(--muted-foreground)]">
        <Loader2 size={16} className="animate-spin" />
        {t("Loading...")}
      </div>
    );
  }

  return (
    <div className="space-y-6" data-tour="tour-personal-settings">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold">
          <UserRoundCog size={20} className="text-amber-600" />
          {t("Temporary Settings")}
        </h1>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          {t(
            "Your account runs on your own model configuration and API keys.",
          )}
        </p>
      </div>

      {error && (
        <p className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-600">
          {error}
        </p>
      )}

      {/* The standing rule, stated where nobody can miss it: every model
          request this account makes resolves here, and a service without a
          key errors rather than falling back to the platform. */}
      <section className="rounded-xl border-2 border-amber-500/50 bg-amber-500/5 p-5">
        <div className="space-y-2">
          <h2 className="text-base font-semibold">
            {t("Your models, your keys")}
          </h2>
          <p className="max-w-2xl text-sm text-[var(--muted-foreground)]">
            {t(
              "Every model request (chat, embeddings, voice, generation, search) uses the API keys you enter here — the platform's shared configuration never applies to your account. The platform's providers and models were pre-filled for you (without any keys); enter your own key for each provider you want to use.",
            )}
          </p>
          <p className="text-xs text-amber-700 dark:text-amber-400">
            {t(
              "A model without a key reports an error when used — there is no platform fallback.",
            )}
          </p>
        </div>
      </section>

      <section className="space-y-3">
        <div className="flex items-baseline justify-between gap-4">
          <h2 className="text-sm font-semibold">{t("Configure your models")}</h2>
          <p className="text-xs text-[var(--muted-foreground)]">
            {t("{{configured}} of {{total}} services configured", {
              configured: configuredCount,
              total: SERVICE_TILES.length,
            })}
          </p>
        </div>
        <p className="text-sm text-[var(--muted-foreground)]">
          {t(
            "Open each model page to review the pre-filled providers and models — the same editors the administrator uses, writing to your own configuration.",
          )}
        </p>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          <Link
            href="/settings/connections"
            className="group rounded-lg border border-[var(--border)] p-3 transition hover:border-[var(--primary)] hover:bg-[var(--muted)]"
          >
            <span className="flex items-center gap-2 text-sm font-medium">
              <KeyRound size={15} className="text-sky-600" />
              {t("Providers")}
            </span>
            <span className="mt-1 block text-xs text-[var(--muted-foreground)]">
              {t("Names, addresses, and API keys")}
            </span>
          </Link>
          {SERVICE_TILES.map((tile) => {
            const configured = serviceConfigured(catalog, tile.service);
            const Icon = tile.icon;
            return (
              <Link
                key={tile.service}
                href={tile.href}
                className="group rounded-lg border border-[var(--border)] p-3 transition hover:border-[var(--primary)] hover:bg-[var(--muted)]"
              >
                <span className="flex items-center gap-2 text-sm font-medium">
                  <Icon size={15} className="text-[var(--primary)]" />
                  {t(tile.labelKey)}
                </span>
                <span
                  className={`mt-1 inline-flex items-center gap-1 text-xs ${
                    configured
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-[var(--muted-foreground)]"
                  }`}
                >
                  <span
                    className={`inline-block h-1.5 w-1.5 rounded-full ${
                      configured ? "bg-emerald-500" : "bg-[var(--border)]"
                    }`}
                  />
                  {configured ? t("Configured") : t("Not configured")}
                </span>
              </Link>
            );
          })}
        </div>
      </section>

      <section className="border-t border-[var(--border)] pt-4">
        <button
          type="button"
          onClick={() => setConfirmReseed(true)}
          disabled={busy !== null}
          className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] disabled:opacity-50"
        >
          <RefreshCw size={13} className={busy === "reseed" ? "animate-spin" : ""} />
          {t("Re-import platform configuration")}
        </button>
      </section>

      <ConfirmDialog
        open={confirmReseed}
        title={t("Re-import platform configuration")}
        confirmLabel={t("Re-import")}
        tone="danger"
        busy={busy === "reseed"}
        onCancel={() => setConfirmReseed(false)}
        onConfirm={() => void reseed()}
      >
        {t(
          "This replaces your Temporary Settings with the platform's current providers and models, and removes every API key you entered. This cannot be undone.",
        )}
      </ConfirmDialog>
    </div>
  );
}
