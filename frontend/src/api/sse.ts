/**
 * frontend/src/api/sse.ts
 * -----------------------
 * Live Server-Sent Events (SSE) telemetry connection with automatic polling fallback.
 */

import { CycleItem } from "./types";
import { api } from "./client";

export interface StreamSubscription {
  close: () => void;
}

export function subscribeRunTelemetry(
  runId: string,
  onStep: (step: CycleItem) => void,
  onEnd?: () => void,
  onError?: (err: unknown) => void
): StreamSubscription {
  let isClosed = false;
  let pollInterval: ReturnType<typeof setInterval> | null = null;
  let eventSource: EventSource | null = null;

  function startPolling() {
    if (isClosed || pollInterval) return;
    let lastStepId = -1;
    pollInterval = setInterval(async () => {
      try {
        const data = await api.getRunCycles(runId, 5, 0);
        if (data && Array.isArray(data.cycles) && data.cycles.length > 0) {
          const latest = data.cycles[data.cycles.length - 1] as CycleItem;
          if (latest && latest.step_id !== lastStepId) {
            lastStepId = latest.step_id;
            onStep(latest);
          }
        }
      } catch (err) {
        if (onError) onError(err);
      }
    }, 1000);
  }

  try {
    eventSource = new EventSource(`/runs/${runId}/stream`, { withCredentials: true });

    eventSource.addEventListener("step", (e: MessageEvent) => {
      if (isClosed) return;
      try {
        const step = JSON.parse(e.data) as CycleItem;
        onStep(step);
      } catch (err) {
        if (onError) onError(err);
      }
    });

    eventSource.addEventListener("end", () => {
      if (isClosed) return;
      if (eventSource) eventSource.close();
      if (onEnd) onEnd();
    });

    eventSource.onerror = (e) => {
      if (isClosed) return;
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      if (onError) onError(e);
      // Initiate resilient polling fallback
      startPolling();
    };
  } catch {
    startPolling();
  }

  return {
    close: () => {
      isClosed = true;
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = null;
      }
    },
  };
}
