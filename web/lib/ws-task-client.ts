"use client";

import { wsUrl } from "@/shared/api/client";

/**
 * Shared skeleton for the platform's task WebSockets (testcase generation /
 * analysis, wiki builds, …). Owns the boring-but-easy-to-get-wrong parts:
 * idle-timeout arming, JSON parsing, single-fire finalize, and a close()
 * handle that aborts client-side without emitting another error.
 *
 * Callers supply only what differs: the path, the request payload, and an
 * ``onEvent`` dispatcher for their event union.
 */

export type TaskSocketFinalize = (kind: "complete" | "error", message?: string) => void;

export interface TaskSocketOptions<E> {
  /** WebSocket path, e.g. ``/ws/testcase/generate``. */
  path: string;
  /** Payload sent once the socket opens. */
  request: unknown;
  /** Idle timeout — any message resets it. Default 5 minutes. */
  idleTimeoutMs?: number;
  timeoutMessage: string;
  /** Fallback when a finalizing error carries no message of its own. */
  defaultErrorMessage?: string;
  /** Parse a raw frame; return null to drop it silently. */
  parse?: (raw: string) => E | null;
  /** Dispatch a parsed event; call ``finalize`` to end the task. */
  onEvent: (event: E, finalize: TaskSocketFinalize) => void;
  onComplete?: () => void;
  onError?: (message: string) => void;
}

export interface TaskSocketHandle {
  close: () => void;
}

const DEFAULT_IDLE_TIMEOUT_MS = 5 * 60_000;

export function startTaskSocket<E>(options: TaskSocketOptions<E>): TaskSocketHandle {
  const {
    path,
    request,
    idleTimeoutMs = DEFAULT_IDLE_TIMEOUT_MS,
    timeoutMessage,
    defaultErrorMessage = "Task failed.",
    parse,
    onEvent,
    onComplete,
    onError,
  } = options;

  const ws = new WebSocket(wsUrl(path));
  let finished = false;
  let idleTimer: ReturnType<typeof setTimeout> | undefined;

  const clearIdleTimer = () => {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = undefined;
  };
  const armIdleTimer = () => {
    clearIdleTimer();
    idleTimer = setTimeout(() => finalize("error", timeoutMessage), idleTimeoutMs);
  };

  const finalize: TaskSocketFinalize = (kind, message) => {
    if (finished) return;
    finished = true;
    clearIdleTimer();
    if (kind === "complete") onComplete?.();
    else onError?.(message ?? defaultErrorMessage);
    try {
      ws.close();
    } catch {
      /* already closed */
    }
  };

  ws.onopen = () => {
    armIdleTimer();
    try {
      ws.send(JSON.stringify(request));
    } catch (err) {
      finalize("error", err instanceof Error ? err.message : String(err));
    }
  };

  ws.onmessage = (msg) => {
    armIdleTimer();
    let event: E | null;
    try {
      event = parse ? parse(String(msg.data)) : (JSON.parse(String(msg.data)) as E);
    } catch {
      return;
    }
    if (event == null) return;
    onEvent(event, finalize);
  };

  ws.onerror = () => finalize("error", "Connection error.");
  ws.onclose = () => {
    if (!finished) finalize("error", "Connection closed before completion.");
  };

  return {
    close: () => {
      if (finished) return;
      finished = true;
      clearIdleTimer();
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    },
  };
}
