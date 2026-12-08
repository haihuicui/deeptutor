"use client";

import { useTranslation } from "react-i18next";

/**
 * The one-line pitch on the auth pages — gradient ink with a shimmer sweep
 * (see `.brand-slogan` in globals.css). Kept as a component so login and
 * register never drift on wording or styling.
 */
export function BrandSlogan() {
  const { t } = useTranslation();
  return (
    <p className="brand-slogan mt-3 font-serif text-lg font-semibold tracking-wide">
      {t("brand.slogan", {
        defaultValue: "真正可以落地企业应用的智能测试平台",
      })}
    </p>
  );
}
