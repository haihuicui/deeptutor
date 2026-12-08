"use client";

import { useTranslation } from "react-i18next";
import { MessageCircle } from "lucide-react";

import { Dialog } from "@/shared/ui";

/**
 * Registration-closed contact dialog: WeChat IDs + the consultant QR code.
 * Shared by the register page's closed state so the wording lives in one
 * place.
 *
 * `isRegistrationClosed` maps the backend's English detail string — the API
 * message stays English for API consumers while the UI presents Chinese.
 */
export function isRegistrationClosed(error: string | null | undefined): boolean {
  return Boolean(error && error.includes("Self-registration is closed"));
}

export function ContactDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("auth.contactTitle", { defaultValue: "免费体验咨询" })}
      size="sm"
      closeLabel={t("Close")}
    >
      <div className="flex flex-col items-center gap-4 text-center">
        <img
          src="/contact-wechat-qr.png"
          alt={t("auth.contactQrAlt", { defaultValue: "微信咨询二维码" })}
          className="h-56 w-56 rounded-xl border border-[var(--border)] object-cover"
          draggable={false}
        />
        <p className="text-sm leading-relaxed text-[var(--foreground)]">
          {t("auth.contactDesc", {
            defaultValue: "请联系微信:huice666 或者 danwen668",
          })}
        </p>
        <p className="text-xs text-[var(--muted-foreground)]">
          {t("auth.contactHint", {
            defaultValue: "备注「但问智能体验」,顾问会为你开通体验账号。",
          })}
        </p>
      </div>
    </Dialog>
  );
}

/** The inline notice + CTA shown when a registration attempt hits the closed gate. */
export function RegistrationClosedNotice({ onContact }: { onContact: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3">
      <p className="text-sm text-amber-700 dark:text-amber-300">
        {t("auth.registerClosed", {
          defaultValue: "平台暂未开放自助注册,体验账号由顾问一对一开通。",
        })}
      </p>
      <button
        type="button"
        onClick={onContact}
        className="mt-2.5 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
      >
        <MessageCircle className="h-4 w-4" aria-hidden />
        {t("auth.contactCta", { defaultValue: "免费体验 · 联系顾问" })}
      </button>
    </div>
  );
}
