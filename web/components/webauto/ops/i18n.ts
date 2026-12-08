/**
 * Translation helper for the automation surfaces.
 *
 * ``tt("wa.key", "English", "中文")`` resolves through react-i18next exactly
 * like ``t(key, { defaultValue })``. The third argument is NOT used at runtime:
 * ``scripts/wa_locales.py`` extracts (key, en, zh) triples from the source and
 * writes them into ``locales/{en,zh}/app.json`` so the approved Chinese copy
 * lives right next to the English it translates and can never drift.
 */
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

export type WaT = (key: string, en: string, zh: string, vars?: Record<string, unknown>) => string;

export function useWaT(): { tt: WaT; lang: string } {
  const { t, i18n } = useTranslation();
  const tt = useCallback<WaT>(
    (key, en, _zh, vars) => String(t(key, { defaultValue: en, ...(vars ?? {}) })),
    [t],
  );
  return { tt, lang: i18n.language || "en" };
}
