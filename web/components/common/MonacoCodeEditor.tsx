"use client";

/**
 * MonacoCodeEditor — the platform's professional code editor wrapper.
 *
 * Bundles monaco-editor locally (no CDN): ``loader.config({ monaco })``.
 * Theme follows the app theme (vs / vs-dark); languages default to the two
 * script languages of web automation (typescript / python).
 */
import { useEffect, useState } from "react";
import Editor, { DiffEditor, loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor";
import { useTranslation } from "react-i18next";

import { getStoredTheme, subscribeToThemeChanges } from "@/lib/theme";

loader.config({ monaco });

function useMonacoTheme(): string {
  const [theme, setTheme] = useState<string>("vs");
  useEffect(() => {
    const resolve = () => {
      const stored = getStoredTheme();
      setTheme(stored === "dark" || stored === "glass" ? "vs-dark" : "vs");
    };
    resolve();
    return subscribeToThemeChanges(resolve);
  }, []);
  return theme;
}

export interface MonacoCodeEditorProps {
  value: string;
  onChange?: (value: string) => void;
  language?: string;
  readOnly?: boolean;
  height?: number | string;
}

export function MonacoCodeEditor({
  value,
  onChange,
  language = "typescript",
  readOnly = false,
  height = 420,
}: MonacoCodeEditorProps) {
  const theme = useMonacoTheme();
  const { t } = useTranslation();
  return (
    <Editor
      height={height}
      language={language}
      value={value}
      theme={theme}
      onChange={(next) => onChange?.(next ?? "")}
      options={{
        readOnly,
        minimap: { enabled: false },
        fontSize: 12,
        lineNumbers: "on",
        scrollBeyondLastLine: false,
        wordWrap: "on",
        automaticLayout: true,
        tabSize: 2,
        renderWhitespace: "none",
        padding: { top: 8, bottom: 8 },
      }}
      loading={
        <div className="p-4 text-xs text-muted-foreground">
          {t("editor.loading", { defaultValue: "Loading editor…" })}
        </div>
      }
    />
  );
}

export interface MonacoDiffViewerProps {
  original: string;
  modified: string;
  language?: string;
  height?: number | string;
}

export function MonacoDiffViewer({
  original,
  modified,
  language = "typescript",
  height = 420,
}: MonacoDiffViewerProps) {
  const theme = useMonacoTheme();
  const { t } = useTranslation();
  return (
    <DiffEditor
      height={height}
      language={language}
      original={original}
      modified={modified}
      theme={theme}
      options={{
        readOnly: true,
        renderSideBySide: true,
        minimap: { enabled: false },
        fontSize: 12,
        scrollBeyondLastLine: false,
        wordWrap: "on",
        automaticLayout: true,
      }}
      loading={
        <div className="p-4 text-xs text-muted-foreground">
          {t("editor.loadingDiff", { defaultValue: "Loading diff…" })}
        </div>
      }
    />
  );
}
