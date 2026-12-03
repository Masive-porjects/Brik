"use client";

import { createContext, useCallback, useContext, useState } from "react";
import {
  getProjectDocument,
  putProjectDocument,
  deleteProjectDocument,
  approveProposal as approveProposalApi,
  rejectProposal as rejectProposalApi,
  updateMasterIntent as updateMasterIntentApi,
  updateMixCharacter as updateMixCharacterApi,
  updateStemNode as updateStemNodeApi,
  type ProjectDocumentResponse,
  type ProjectDocumentV1,
  type MasterIntent,
  type StemName,
  type StemNode,
} from "@/features/projects/store/projectDocumentStore";
import { ApiError } from "@/adapters/api/client";
import { useTranslation } from "@/i18n/useTranslation";

/** A rejected OCC write. Both sides are kept so the UI can offer an explicit,
 *  recoverable choice instead of silently overwriting either one. */
export interface OccConflict {
  remoteVersion: number;
  remoteDocument: ProjectDocumentV1;
}

interface ProjectContextValue {
  projectId: string | null;
  document: ProjectDocumentV1 | null;
  version: number;
  loading: boolean;
  error: string | null;
  /** Set when a write lost an OCC race; never cleared by a silent retry. */
  occConflict: OccConflict | null;
  localDraft: ProjectDocumentV1 | null;
  loadProject: (projectId: string) => Promise<void>;
  /** Returns true on a successful write, false on a visible OCC conflict. */
  saveDocument: (document: ProjectDocumentV1) => Promise<boolean>;
  keepRemote: () => void;
  retrySave: () => Promise<void>;
  clearProject: () => void;
  updateMasterIntent: (intent: Partial<MasterIntent>) => Promise<void>;
  updateMixCharacter: (character: string | null) => Promise<void>;
  approveProposal: (proposalId: string) => Promise<void>;
  rejectProposal: (proposalId: string) => Promise<void>;
  updateStemNode: (
    stem: StemName,
    patch: Partial<StemNode>
  ) => Promise<void>;
  deleteDocument: () => Promise<void>;
  refreshDocument: () => Promise<void>;
  canSave: boolean;
}

const ProjectContext = createContext<ProjectContextValue | null>(null);

interface ProjectProviderProps {
  children: React.ReactNode;
  initialProjectId?: string;
  /** False while the auth session is still resolving: no request is sent. */
  authReady?: boolean;
}

export function ProjectProvider({
  children,
  initialProjectId,
  authReady,
}: ProjectProviderProps) {
  const { t } = useTranslation();
  const ready = authReady ?? true;
  const [projectId, setProjectId] = useState<string | null>(initialProjectId ?? null);
  const [document, setDocument] = useState<ProjectDocumentV1 | null>(null);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [occConflict, setOccConflict] = useState<OccConflict | null>(null);
  const [localDraft, setLocalDraft] = useState<ProjectDocumentV1 | null>(null);

  // Identity isolation is enforced by the route: /projects mounts this provider
  // with `key={user.id}`. A different authenticated identity gets a fresh state
  // tree, so no document can survive from one user to another.

  const applyResponse = useCallback((res: ProjectDocumentResponse) => {
    setDocument(res.document);
    setVersion(res.version);
    setOccConflict(null);
    setLocalDraft(null);
    setError(null);
  }, []);

  const readConflict = useCallback(async (id: string) => {
    try {
      const remote = await getProjectDocument(id);
      setOccConflict({
        remoteVersion: remote.version,
        remoteDocument: remote.document,
      });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("projects.errorConflictRefresh", "Conflict state could not be refreshed"),
      );
    }
  }, [t]);

  const loadProject = useCallback(async (id: string) => {
    if (!ready) {
      setError(t("projects.errorSessionPending", "Wait for the session to load"));
      return;
    }
    setLoading(true);
    setError(null);
    setOccConflict(null);
    setLocalDraft(null);
    try {
      const res = await getProjectDocument(id);
      applyResponse(res);
      setProjectId(id);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("projects.errorLoad", "Failed to load project"),
      );
    } finally {
      setLoading(false);
    }
  }, [applyResponse, ready, t]);

  const refreshDocument = useCallback(async () => {
    if (!projectId || !ready) return;
    try {
      const res = await getProjectDocument(projectId);
      applyResponse(res);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("projects.errorRefresh", "Failed to refresh document"),
      );
    }
  }, [applyResponse, projectId, ready, t]);

  /** OCC-aware write used by the Projects UI. A 409 is recorded, not hidden:
   *  the local draft stays in state for an explicit retry or discard. */
  const saveDocument = useCallback(
    async (next: ProjectDocumentV1) => {
      if (!projectId) throw new Error("No project loaded");
      setError(null);
      try {
        const res = await putProjectDocument(projectId, {
          document: next,
          expected_version: version,
        });
        applyResponse(res);
        return true;
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          setLocalDraft(next);
          await readConflict(projectId);
          return false;
        }
        setError(err instanceof Error ? err.message : "Failed to save document");
        throw err;
      }
    },
    [applyResponse, projectId, readConflict, version],
  );

  const keepRemote = useCallback(() => {
    if (!occConflict) return;
    setDocument(occConflict.remoteDocument);
    setVersion(occConflict.remoteVersion);
    setOccConflict(null);
    setLocalDraft(null);
    setError(null);
  }, [occConflict]);

  const retrySave = useCallback(async () => {
    if (!projectId || !localDraft || !occConflict) {
      throw new Error("No conflict to resolve");
    }
    setError(null);
    try {
      const res = await putProjectDocument(projectId, {
        document: localDraft,
        expected_version: occConflict.remoteVersion,
      });
      applyResponse(res);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setLocalDraft(localDraft);
        await readConflict(projectId);
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to save document");
      throw err;
    }
  }, [applyResponse, localDraft, occConflict, projectId, readConflict]);

  const clearProject = useCallback(() => {
    setProjectId(null);
    setDocument(null);
    setVersion(0);
    setError(null);
    setLoading(false);
    setOccConflict(null);
    setLocalDraft(null);
  }, []);

  const requireProject = useCallback(() => {
    if (!projectId || !document) throw new Error("No project loaded");
    return { id: projectId, doc: document, v: version };
  }, [document, projectId, version]);

  const updateMasterIntent = useCallback(
    async (intent: Partial<MasterIntent>) => {
      const { id, doc, v } = requireProject();
      const res = await updateMasterIntentApi(id, intent, doc, v);
      applyResponse(res);
    },
    [applyResponse, requireProject],
  );

  const updateMixCharacter = useCallback(
    async (character: string | null) => {
      const { id, doc, v } = requireProject();
      const res = await updateMixCharacterApi(id, character, doc, v);
      applyResponse(res);
    },
    [applyResponse, requireProject],
  );

  const approveProposal = useCallback(
    async (proposalId: string) => {
      const { id, doc, v } = requireProject();
      const res = await approveProposalApi(id, proposalId, doc, v);
      applyResponse(res);
    },
    [applyResponse, requireProject],
  );

  const rejectProposal = useCallback(
    async (proposalId: string) => {
      const { id, doc, v } = requireProject();
      const res = await rejectProposalApi(id, proposalId, doc, v);
      applyResponse(res);
    },
    [applyResponse, requireProject],
  );

  const updateStemNode = useCallback(
    async (stem: StemName, patch: Partial<StemNode>) => {
      const { id, doc, v } = requireProject();
      const res = await updateStemNodeApi(id, stem, patch, doc, v);
      applyResponse(res);
    },
    [applyResponse, requireProject],
  );

  const deleteDocument = useCallback(async () => {
    if (!projectId) throw new Error("No project loaded");
    await deleteProjectDocument(projectId);
    clearProject();
  }, [clearProject, projectId]);

  const canSave = document !== null && !loading && occConflict === null;

  return (
    <ProjectContext.Provider
      value={{
        projectId,
        document,
        version,
        loading,
        error,
        occConflict,
        localDraft,
        loadProject,
        saveDocument,
        keepRemote,
        retrySave,
        clearProject,
        updateMasterIntent,
        updateMixCharacter,
        approveProposal,
        rejectProposal,
        updateStemNode,
        deleteDocument,
        refreshDocument,
        canSave,
      }}
    >
      {children}
    </ProjectContext.Provider>
  );
}

export function useProject() {
  const context = useContext(ProjectContext);
  if (!context) {
    throw new Error("useProject must be used within a ProjectProvider");
  }
  return context;
}

// Re-export types
export type { ProjectDocumentV1, MasterIntent, StemName, StemNode };
