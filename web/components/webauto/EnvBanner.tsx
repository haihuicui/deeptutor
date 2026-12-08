"use client";

/**
 * webauto/EnvBanner.tsx — environment status banner: which browser backend
 * is active, whether the validation toolchain is ready, and the one-click
 * setup action (background task, polled to completion).
 */
import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, Wrench, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, InlineAlert } from "@/shared/ui";
import {
  getWebautoEnvironment,
  listWebautoTasks,
  setupWebautoEnvironment,
} from "@/lib/webauto-api";
import type { WebautoEnvironment } from "@/lib/webauto-types";

export function EnvBanner({
  environment,
  onEnvironmentChange,
}: {
  environment: WebautoEnvironment | null;
  onEnvironmentChange: (env: WebautoEnvironment) => void;
}) {
  const { t } = useTranslation();
  const [dismissed, setDismissed] = useState(false);
  const [settingUp, setSettingUp] = useState(false);
  const [setupMessage, setSetupMessage] = useState("");
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(
    () => () => {
      if (pollRef.current) clearInterval(pollRef.current);
    },
    [],
  );

  if (!environment || dismissed) return null;

  const noBackend = !environment.active_backend;
  const noValidation =
    !environment.validation.typescript_ready && !environment.validation.python_ready;
  const bskDisconnected =
    environment.bsk.installed && environment.bsk.browsers_connected === 0;
  if (!noBackend && !noValidation && !bskDisconnected) return null;

  const startSetup = async () => {
    setSettingUp(true);
    setSetupMessage("");
    try {
      const { task_id } = await setupWebautoEnvironment();
      // Setup runs as a registry task (npm install + Chromium download can
      // take minutes); poll the task list until it finishes, then re-probe.
      pollRef.current = setInterval(async () => {
        try {
          const { tasks } = await listWebautoTasks(10);
          const task = tasks.find((item) => item.id === task_id);
          if (!task || task.status === "running" || task.status === "queued") return;
          if (pollRef.current) clearInterval(pollRef.current);
          pollRef.current = null;
          const env = await getWebautoEnvironment();
          onEnvironmentChange(env);
          setSettingUp(false);
          setSetupMessage(
            task.status === "completed"
              ? t("webauto.env.setupDone", { defaultValue: "Validation environment is ready." })
              : t("webauto.env.setupFailed", {
                  defaultValue: "Setup finished with errors — check the task log.",
                }),
          );
        } catch {
          /* keep polling */
        }
      }, 3000);
    } catch (err) {
      setSettingUp(false);
      setSetupMessage(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="relative">
      <InlineAlert tone={noBackend ? "danger" : "warning"}>
        <div className="flex flex-wrap items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span className="text-sm">
            {noBackend
              ? t("webauto.env.noBackend", {
                  defaultValue:
                    "No browser backend: install BrowserSkill (bsk CLI + extension) for logged-in exploration, or `pip install playwright && playwright install chromium` for headless exploration.",
                })
              : bskDisconnected && !noValidation
                ? t("webauto.env.bskDisconnected", {
                    defaultValue:
                      "BrowserSkill CLI is installed but no browser is connected — open your browser and wait for the extension popup to show \"connected\" before exploring with login state.",
                  })
                : t("webauto.env.noValidation", {
                    defaultValue:
                      "Script validation is not set up (TypeScript needs node/npm + the runner workspace + Chromium; Python needs the playwright package). Generated scripts can still be exported.",
                  })}
          </span>
          {!noBackend && noValidation && (
            <Button
              size="sm"
              variant="secondary"
              disabled={settingUp}
              icon={
                settingUp ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Wrench className="h-3.5 w-3.5" />
                )
              }
              onClick={startSetup}
            >
              {settingUp
                ? t("webauto.env.settingUp", { defaultValue: "Setting up…" })
                : t("webauto.env.setup", { defaultValue: "Initialize validation environment" })}
            </Button>
          )}
          {bskDisconnected && noValidation && (
            <span className="text-xs text-muted-foreground">
              {t("webauto.env.bskDisconnected", {
                defaultValue:
                  "BrowserSkill CLI is installed but no browser is connected — open your browser and wait for the extension popup to show \"connected\" before exploring with login state.",
              })}
            </span>
          )}
          {environment.active_backend === "playwright" && !environment.bsk.installed && (
            <span className="text-xs text-muted-foreground">
              {t("webauto.env.headlessNote", {
                defaultValue:
                  "Headless mode: no login state. For flows behind authentication, run locally with BrowserSkill.",
              })}
            </span>
          )}
        </div>
      </InlineAlert>
      {setupMessage && (
        <p className="mt-1 flex items-center gap-1 text-xs text-muted-foreground">
          <CheckCircle2 className="h-3.5 w-3.5" />
          {setupMessage}
        </p>
      )}
      <button
        type="button"
        aria-label={t("Dismiss", { defaultValue: "Dismiss" })}
        className="absolute right-2 top-2 text-muted-foreground hover:text-foreground"
        onClick={() => setDismissed(true)}
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
