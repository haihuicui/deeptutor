/**
 * Per-user ("Temporary Settings") model configuration API.
 *
 * Every endpoint acts on the caller's OWN catalog file — the backend
 * refuses admins and partners, so these functions are only meaningful for
 * ordinary authenticated users. Ordinary accounts always resolve their own
 * catalog; the first read seeds it from the shared configuration with every
 * secret stripped. Secrets always cross the boundary masked.
 */

import { apiFetch, apiUrl } from "@/lib/api";

export interface PersonalCatalogPayload {
  catalog: Record<string, unknown>;
  enabled: boolean;
}

export async function fetchPersonalCatalog(): Promise<PersonalCatalogPayload> {
  const response = await apiFetch(apiUrl("/api/settings/personal/catalog"));
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await response.json()) as PersonalCatalogPayload;
}

export async function savePersonalCatalog(
  catalog: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const response = await apiFetch(apiUrl("/api/settings/personal/catalog"), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ catalog }),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const payload = (await response.json()) as {
    catalog: Record<string, unknown>;
  };
  return payload.catalog;
}

/** Replace the personal catalog with a fresh secret-free copy of the shared one. */
export async function reseedPersonalCatalog(): Promise<
  Record<string, unknown>
> {
  const response = await apiFetch(apiUrl("/api/settings/personal/reseed"), {
    method: "POST",
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const payload = (await response.json()) as {
    catalog: Record<string, unknown>;
  };
  return payload.catalog;
}
