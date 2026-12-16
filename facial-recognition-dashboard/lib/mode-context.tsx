'use client';

import React, { createContext, useContext, useState, useEffect } from 'react';

export type DashboardMode = 'live' | 'archive';
export type WorkspaceType = 'sentry' | 'attendance' | 'asset' | 'audit';

interface DashboardModeContextType {
  mode: DashboardMode;
  setMode: (m: DashboardMode) => void;
  workspace: WorkspaceType;
  setWorkspace: (w: WorkspaceType) => void;
  selectedBatchId: string | null;
  setSelectedBatchId: (id: string | null) => void;
}

const DashboardModeContext = createContext<DashboardModeContextType>({
  mode: 'live',
  setMode: () => {},
  workspace: 'sentry',
  setWorkspace: () => {},
  selectedBatchId: null,
  setSelectedBatchId: () => {},
});

export function DashboardModeProvider({ children }: { children: React.ReactNode }) {
  const [mode, setModeState] = useState<DashboardMode>('live');
  const [workspace, setWorkspaceState] = useState<WorkspaceType>('sentry');
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(null);

  // Sync mode & workspace preference from localStorage
  useEffect(() => {
    try {
      const savedMode = localStorage.getItem('sentinel_vms_mode') as DashboardMode;
      if (savedMode === 'live' || savedMode === 'archive') {
        setModeState(savedMode);
      }
      const savedWs = localStorage.getItem('sentinel_vms_workspace') as WorkspaceType;
      if (savedWs === 'sentry' || savedWs === 'attendance' || savedWs === 'asset' || savedWs === 'audit') {
        setWorkspaceState(savedWs);
      }
    } catch {
      // ignore SSR/storage errors
    }
  }, []);

  const setMode = (newMode: DashboardMode) => {
    setModeState(newMode);
    try {
      localStorage.setItem('sentinel_vms_mode', newMode);
    } catch {
      // ignore
    }
  };

  const setWorkspace = (newWs: WorkspaceType) => {
    setWorkspaceState(newWs);
    if (newWs === 'audit') {
      setMode('archive');
    } else if (newWs === 'sentry') {
      // The live wall only exists in live mode: without this, choosing it from the audit screens bounced straight back.
      setMode('live');
    }
    try {
      localStorage.setItem('sentinel_vms_workspace', newWs);
    } catch {
      // ignore
    }
  };

  return (
    <DashboardModeContext.Provider value={{ mode, setMode, workspace, setWorkspace, selectedBatchId, setSelectedBatchId }}>
      {children}
    </DashboardModeContext.Provider>
  );
}

export function useDashboardMode() {
  return useContext(DashboardModeContext);
}
