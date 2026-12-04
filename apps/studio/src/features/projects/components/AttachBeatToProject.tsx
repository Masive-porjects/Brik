"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { FolderPlus, Loader2 } from "lucide-react";
import { createProject, listProjects, type ProjectOut } from "@/lib/api";
import { attachBeatToProject } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";

const NEW_PROJECT = "";

interface AttachBeatToProjectProps {
  beat: { id: string; name?: string };
  /** The beat is now the project's original: open it. */
  onAttached: (projectId: string, assetId: string) => void;
}

/**
 * "Mis beats" → a project (Bloque 3B S6). The beat is copied into a new
 * project named after it, or into one the user picks, as the project's
 * original; the beat itself stays in "Mis beats".
 */
export default function AttachBeatToProject({ beat, onAttached }: AttachBeatToProjectProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<ProjectOut[]>([]);
  const [target, setTarget] = useState(NEW_PROJECT);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const beatName = beat.name ?? `Beat ${beat.id.slice(0, 8)}`;

  const start = () => {
    setOpen(true);
    setFailed(false);
    setTarget(NEW_PROJECT);
    // The picker works without the list: a new project is the default.
    listProjects()
      .then(setProjects)
      .catch(() => setProjects([]));
  };

  const attach = async () => {
    setBusy(true);
    setFailed(false);
    try {
      const projectId = target || (await createProject(beatName)).id;
      const asset = await attachBeatToProject(projectId, beat.id);
      setOpen(false);
      onAttached(projectId, asset.id);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="w-full">
      <button
        type="button"
        onClick={start}
        className="flex w-full items-center justify-center gap-1.5 rounded-lg py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-all hover:bg-[var(--surface-active)] hover:text-[var(--text-primary)]"
      >
        <FolderPlus size={13} />
        {t("songstarter.attachToProject", "Adjuntar a proyecto")}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="mt-2 space-y-2 overflow-hidden"
          >
            <label className="block text-[10px] text-[var(--text-muted)]">
              {t("songstarter.attachTarget", "Proyecto")}
              <select
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                className="mt-1 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
              >
                <option value={NEW_PROJECT}>
                  {t("songstarter.attachNewProject", "Proyecto nuevo")}
                </option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </label>
            {failed && (
              <p role="alert" className="text-[10px] text-[var(--accent-warning)]">
                {t("songstarter.attachError", "No se pudo adjuntar el beat. Prueba de nuevo.")}
              </p>
            )}
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setOpen(false)}
                disabled={busy}
                className="flex-1 rounded-lg border border-[var(--border-subtle)] py-1.5 text-xs text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-active)]"
              >
                {t("common.cancel", "Cancelar")}
              </button>
              <button
                type="button"
                onClick={() => void attach()}
                disabled={busy}
                className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-[var(--accent-primary)] py-1.5 text-xs font-semibold text-[var(--text-on-accent,white)] transition-all hover:brightness-110"
              >
                {busy && <Loader2 size={12} className="animate-spin" />}
                {t("songstarter.attachConfirm", "Adjuntar y abrir")}
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
