"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, Dialog, FORM_INPUT_CLASS, InlineAlert } from "@/shared/ui";
import { createWikiSpace } from "@/lib/wiki-api";

export function CreateSpaceDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (id: string) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const space = await createWikiSpace({ name: name.trim(), description: description.trim() });
      await onCreated(space.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={t("wiki.createTitle", { defaultValue: "New Wiki space" })}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("Cancel", { defaultValue: "Cancel" })}
          </Button>
          <Button disabled={busy || !name.trim()} onClick={() => void save()}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : t("Save", { defaultValue: "Save" })}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("wiki.field.name", { defaultValue: "Name" })}
          </label>
          <input className={FORM_INPUT_CLASS} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("wiki.field.description", { defaultValue: "Description (optional)" })}
          </label>
          <textarea
            className={cn(FORM_INPUT_CLASS, "min-h-16 resize-y")}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}
