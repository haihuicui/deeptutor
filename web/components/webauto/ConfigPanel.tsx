"use client";

/**
 * webauto/ConfigPanel.tsx — the left column of the automation workbench:
 * target URL, browser backend, script language/count, objective, and the
 * generation-source pickers (reused from the test-design config panel, so
 * the selection UX stays identical across surfaces).
 */
import { useState } from "react";
import { Globe, Loader2, Play, Search } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, FORM_INPUT_CLASS, Select } from "@/shared/ui";
import { buildSources } from "@/components/testcase/TestcaseConfigPanel";
import { TextSourcesGroup } from "@/components/testcase/config-panel/TextSourcesGroup";
import { KnowledgeSourcesGroup } from "@/components/testcase/config-panel/KnowledgeSourcesGroup";
import { ResourceRefsGroup } from "@/components/testcase/config-panel/ResourceRefsGroup";
import { ConfigPickers } from "@/components/testcase/config-panel/ConfigPickers";
import type { PickerKind, TestcaseFormConfig } from "@/components/testcase/config-panel/types";
import type { BrowserBackendKind, ScriptLanguage, WebautoEnvironment } from "@/lib/webauto-types";
import type { EnvWithApp } from "@/components/webauto/ops/shared";
import { useWaT } from "@/components/webauto/ops/i18n";
import Link from "next/link";
import type { GenerationSource } from "@/lib/testcase-types";

export interface WebautoFormState {
  /** "env": target = environment base URL + start path (with login);
   *  "url": a one-off custom URL (legacy, anonymous). */
  targetMode: "env" | "url";
  envId: number | null;
  credentialId: number | null;
  startPath: string;
  targetUrl: string;
  backend: BrowserBackendKind;
  scriptLanguage: ScriptLanguage;
  numScripts: number;
}

export const DEFAULT_WEBAUTO_FORM: WebautoFormState = {
  targetMode: "env",
  envId: null,
  credentialId: null,
  startPath: "",
  targetUrl: "",
  backend: "auto",
  scriptLanguage: "typescript",
  numScripts: 6,
};

const URL_PATTERN = /^https?:\/\/.+/i;

export function WebautoConfigPanel({
  form,
  onFormChange,
  sourceConfig,
  onSourceConfigChange,
  running,
  onExplore,
  onGenerate,
  browserEnv,
  onOpenConnection,
  envs = [],
}: {
  form: WebautoFormState;
  onFormChange: (next: WebautoFormState) => void;
  sourceConfig: TestcaseFormConfig;
  onSourceConfigChange: (next: TestcaseFormConfig) => void;
  running: boolean;
  onExplore: () => void;
  onGenerate: () => void;
  /** Live environment probe — drives the local-browser toggle's status dot. */
  browserEnv?: WebautoEnvironment | null;
  /** Opens the Browser Connection tab (pairing / mode settings). */
  onOpenConnection?: () => void;
  /** Registered environments (apps → envs) for env-mode targeting. */
  envs?: EnvWithApp[];
}) {
  const { t } = useTranslation();
  const [openPicker, setOpenPicker] = useState<PickerKind | null>(null);

  const patchForm = (partial: Partial<WebautoFormState>) =>
    onFormChange({ ...form, ...partial });
  const patchSources = (partial: Partial<TestcaseFormConfig>) =>
    onSourceConfigChange({ ...sourceConfig, ...partial });

  const { tt } = useWaT();
  const env = envs.find((e) => e.id === form.envId);
  const urlValid =
    form.targetMode === "env" ? Boolean(env) : URL_PATTERN.test(form.targetUrl.trim());

  return (
    <div className="space-y-5">
      {/* Target: environment (recommended) or a one-off URL */}
      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <label className="text-sm font-medium text-foreground">
            {tt("wa.wb.target", "Target", "探索目标")}
          </label>
          <div className="flex rounded-lg bg-muted p-0.5 text-xs">
            {(
              [
                ["env", tt("wa.wb.modeEnv", "Environment", "环境")],
                ["url", tt("wa.wb.modeUrl", "Custom URL", "自定义地址")],
              ] as Array<["env" | "url", string]>
            ).map(([mode, label]) => (
              <button
                key={mode}
                type="button"
                disabled={running}
                onClick={() => patchForm({ targetMode: mode })}
                className={cn(
                  "rounded-md px-2 py-0.5",
                  form.targetMode === mode ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {form.targetMode === "env" ? (
          envs.length === 0 ? (
            <p className="rounded-md border border-dashed border-border p-3 text-xs text-muted-foreground">
              {tt("wa.wb.noEnvs", "No environments yet. Register your app's environments (base URL, login, test accounts) so exploration can log in and scripts stay portable.", "还没有环境。先登记应用的环境（地址、登录方式、测试账号），探索才能自动登录，脚本也能跨环境复用。")}{" "}
              <Link href="/automation/apps" className="text-primary hover:underline">
                {tt("wa.wb.addEnv", "Add an environment →", "添加环境 →")}
              </Link>
            </p>
          ) : (
            <>
              <Select
                aria-label={tt("wa.run.env", "Environment", "执行环境")}
                className="w-full"
                value={form.envId ? String(form.envId) : ""}
                disabled={running}
                placeholder={tt("wa.wb.pickEnv", "Choose an environment", "选择环境")}
                onChange={(v) => patchForm({ envId: Number(v) || null, credentialId: null })}
                options={envs.map((e) => ({ value: String(e.id), label: `${e.appName} · ${e.name}` }))}
              />
              {env && (
                <div className="flex items-center gap-1 rounded-xl border border-input bg-background pl-3 text-xs">
                  <span className="max-w-[55%] truncate font-mono text-muted-foreground">{env.base_url}</span>
                  <input
                    className="min-w-0 flex-1 bg-transparent py-2 pr-3 font-mono focus:outline-none"
                    value={form.startPath}
                    disabled={running}
                    placeholder="/"
                    aria-label={tt("wa.wb.startPath", "Start path", "起始路径")}
                    onChange={(e) => patchForm({ startPath: e.target.value })}
                  />
                </div>
              )}
              {env && env.login.mode !== "none" && (
                env.credentials.length > 0 ? (
                  <Select
                    aria-label={tt("wa.run.account", "Test account", "测试账号")}
                    className="w-full"
                    value={form.credentialId ? String(form.credentialId) : ""}
                    disabled={running}
                    onChange={(v) => patchForm({ credentialId: Number(v) || null })}
                    options={[
                      { value: "", label: tt("wa.wb.defaultAccount", "Log in with the default account", "使用默认账号登录") },
                      ...env.credentials.map((c) => ({ value: String(c.id), label: `${c.label}${c.username ? ` (${c.username})` : ""}` })),
                    ]}
                  />
                ) : (
                  <p className="text-xs text-amber-600">
                    {tt("wa.wb.noAccount", "This environment needs login but has no test account — exploration will be anonymous.", "该环境需要登录但没有测试账号——探索将以未登录状态进行。")}
                  </p>
                )
              )}
            </>
          )
        ) : (
          <>
            <input
              className={cn(FORM_INPUT_CLASS, "font-mono text-xs")}
              placeholder={t("webauto.targetUrlPlaceholder", {
                defaultValue: "https://your-app.example.com/login",
              })}
              value={form.targetUrl}
              disabled={running}
              onChange={(e) => patchForm({ targetUrl: e.target.value })}
            />
            {form.targetUrl.trim() && !urlValid && (
              <p className="mt-1 text-xs text-destructive">
                {t("webauto.targetUrlInvalid", {
                  defaultValue: "Must start with http:// or https://",
                })}
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              {tt("wa.wb.urlHint", "One-off and anonymous (no login). Scripts still read BASE_URL and fall back to this address.", "一次性使用，不会登录。脚本仍读取 BASE_URL，未设置时回落到该地址。")}
            </p>
          </>
        )}
      </section>

      {/* Local-browser toggle (本机浏览器) + script preferences */}
      <section className="space-y-3">
        <div className="flex items-center justify-between rounded-md border border-border px-3 py-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              role="switch"
              aria-checked={form.backend !== "playwright"}
              disabled={running || (browserEnv != null && !browserEnv.bsk.installed)}
              onClick={() =>
                patchForm({
                  backend: form.backend !== "playwright" ? "playwright" : "bsk",
                })
              }
              className={cn(
                "relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-40",
                form.backend !== "playwright" ? "bg-primary" : "bg-muted",
              )}
            >
              <span
                className={cn(
                  "absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform",
                  form.backend !== "playwright" ? "translate-x-4" : "translate-x-0.5",
                )}
              />
            </button>
            <div>
              <p className="flex items-center gap-1.5 text-sm font-medium">
                {t("webauto.localBrowser", { defaultValue: "Local browser" })}
                <span
                  className={cn(
                    "inline-block h-1.5 w-1.5 rounded-full",
                    browserEnv?.bsk.browsers_connected
                      ? "bg-green-500"
                      : browserEnv?.bsk.installed
                        ? "bg-amber-500"
                        : "bg-muted-foreground/40",
                  )}
                  title={
                    browserEnv?.bsk.browsers_connected
                      ? t("webauto.browser.connected", { defaultValue: "Connected" })
                      : browserEnv?.bsk.installed
                        ? t("webauto.browser.offline", { defaultValue: "Offline" })
                        : t("webauto.browser.notPaired", { defaultValue: "Not paired" })
                  }
                />
              </p>
              <p className="text-xs text-muted-foreground">
                {form.backend !== "playwright"
                  ? form.backend === "auto"
                    ? t("webauto.localBrowserAuto", {
                        defaultValue: "Auto: your real browser when available, headless otherwise.",
                      })
                    : t("webauto.localBrowserOn", {
                        defaultValue: "Explore with your real, logged-in browser (BrowserSkill).",
                      })
                  : t("webauto.localBrowserOff", {
                      defaultValue: "Headless Playwright — anonymous, no login state.",
                    })}
              </p>
            </div>
          </div>
          {onOpenConnection && (
            <button
              type="button"
              className="shrink-0 text-xs text-primary hover:underline"
              onClick={onOpenConnection}
            >
              {t("webauto.browser.settingsLink", { defaultValue: "Connection settings" })}
            </button>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("webauto.scriptLanguage", { defaultValue: "Script language" })}
          </label>
          <Select
            aria-label={t("webauto.scriptLanguage", { defaultValue: "Script language" })}
            className="w-full"
            value={form.scriptLanguage}
            disabled={running}
            onChange={(v) => patchForm({ scriptLanguage: v as ScriptLanguage })}
            options={[
              { value: "typescript", label: "TypeScript" },
              { value: "python", label: "Python" },
            ]}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("webauto.numScripts", { defaultValue: "Max scripts" })}
          </label>
          <Select
            aria-label={t("webauto.numScripts", { defaultValue: "Max scripts" })}
            className="w-full"
            value={String(form.numScripts)}
            disabled={running}
            onChange={(v) => patchForm({ numScripts: Number(v) })}
            options={[2, 4, 6, 8, 10].map((n) => ({ value: String(n), label: String(n) }))}
          />
        </div>
        </div>
      </section>

      {/* Objective — natural-language source */}
      <section>
        <label className="mb-1 block text-sm font-medium text-foreground">
          {t("webauto.objective", { defaultValue: "Automation objective" })}
        </label>
        <textarea
          className={cn(FORM_INPUT_CLASS, "min-h-16 resize-y")}
          placeholder={t("webauto.objectivePlaceholder", {
            defaultValue:
              "e.g. Explore the login and password-reset flows and generate scripts covering the happy path and the error messages…",
          })}
          value={sourceConfig.objective}
          disabled={running}
          onChange={(e) => patchSources({ objective: e.target.value })}
        />
      </section>

      {/* Sources — same pickers as test design */}
      <section>
        <p className="mb-1.5 text-sm font-medium text-foreground">
          {t("testcase.sources", { defaultValue: "Generation Sources" })}
        </p>
        <div className="space-y-3">
          <TextSourcesGroup
            requirementText={sourceConfig.requirementText}
            openapiText={sourceConfig.openapiText}
            existingCasesText={sourceConfig.existingCasesText}
            disabled={running}
            onPatch={patchSources}
          />
          <KnowledgeSourcesGroup
            kbNames={sourceConfig.kbNames}
            wikiSpaceIds={sourceConfig.wikiSpaceIds}
            disabled={running}
            onPatch={patchSources}
          />
          <ResourceRefsGroup
            value={sourceConfig}
            disabled={running}
            onPatch={patchSources}
            onChange={onSourceConfigChange}
            onOpenPicker={setOpenPicker}
          />
        </div>
      </section>

      {/* Actions */}
      <section className="flex flex-col gap-2 pt-1">
        <Button
          className="w-full"
          disabled={!urlValid || running}
          icon={
            running ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Search className="h-4 w-4" />
            )
          }
          onClick={onExplore}
        >
          {t("webauto.startExplore", { defaultValue: "Start exploring" })}
        </Button>
        <Button
          className="w-full"
          variant="secondary"
          disabled={!urlValid || running}
          icon={
            running ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )
          }
          onClick={onGenerate}
        >
          {t("webauto.startGenerate", { defaultValue: "Explore & generate scripts" })}
        </Button>
        <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
          <Globe className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          {t("webauto.actionHint", {
            defaultValue:
              "Exploration records persist — generate scripts from any earlier run below without re-exploring.",
          })}
        </p>
      </section>

      <ConfigPickers
        openPicker={openPicker}
        value={sourceConfig}
        onPatch={patchSources}
        onClose={() => setOpenPicker(null)}
      />
    </div>
  );
}

export { buildSources };
