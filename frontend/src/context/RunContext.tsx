/**
 * frontend/src/context/RunContext.tsx
 * -----------------------------------
 * Global context for active run selection, telemetry source, and hardware link state.
 */

import React, { createContext, useContext, useEffect, useState } from "react";
import { DataSource, LinkState } from "../api/types";
import { api } from "../api/client";

interface RunContextType {
  runId: string | null;
  source: DataSource;
  linkState: LinkState;
  setRunId: (id: string) => void;
  setSource: (s: DataSource) => void;
  setLinkState: (st: LinkState) => void;
  refreshRuns: () => Promise<void>;
}

const RunContext = createContext<RunContextType | undefined>(undefined);

export const RunProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [runId, setRunId] = useState<string | null>(null);
  const [source, setSource] = useState<DataSource>("SIMULATOR");
  const [linkState, setLinkState] = useState<LinkState>("CONNECTED");

  async function refreshRuns() {
    try {
      const runs = await api.getRuns();
      if (runs && runs.length > 0) {
        setRunId(runs[0].run_id);
        setSource(runs[0].source);
      }
    } catch {
      // Ignored if unauthenticated or no data
    }
  }

  useEffect(() => {
    refreshRuns();
  }, []);

  return (
    <RunContext.Provider
      value={{
        runId,
        source,
        linkState,
        setRunId,
        setSource,
        setLinkState,
        refreshRuns,
      }}
    >
      {children}
    </RunContext.Provider>
  );
};

export function useRun() {
  const ctx = useContext(RunContext);
  if (!ctx) throw new Error("useRun must be used within a RunProvider");
  return ctx;
}
