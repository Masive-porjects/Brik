"use client";

import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { FolderOpen, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { listLibrary, type LibraryEntry, type ProjectOut } from "@/lib/api";
import { PRESET_INFO } from "@/core/presets";
import { deleteProject } from "@/adapters/api/projects";
import { useTranslation } from "@/i18n/useTranslation";

interface ProjectListProps {
  /** Open a project in the Studio. */
  onOpen: (projectId: string) => void;
  /** The project open right now, highlighted. */
  currentProjectId?: string | null;
}

function formatDate(value: string | null): string {
  if (!value) return "";
  try {
    return new Date(value).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return value;
  }
}

type LibraryStatus = "original" | "mix" | "master";

/** The furthest step a project reached: a chosen master, a mix, or only its original. */
function libraryStatus(entry: LibraryEntry): LibraryStatus {
  if (entry.versions.some((v) => v.role === "master")) return "master";
  if (entry.versions.some((v) => v.role === "mix")) return "mix";
  return "original";
}

const STATUS_STYLE: Record<LibraryStatus, string> = {
  original: "border-[var(--border-subtle)] text-[var(--text-secondary)]",
  mix: "border-[var(--accent-secondary)]/40 text-[var(--accent-secondary)]",
  master: "border-[var(--accent-primary)]/40 text-[var(--accent-primary)]",
};

function presetTitle(presetId: string | null): string {
  if (!presetId) return "";
  return PRESET_INFO[presetId]?.title ?? presetId;
}

/**
 * The library by projects (Bloque 3B S4): a signed-in user's songs are
 * projects. Each row shows its date, its status, its versions (originals,
 * mixes, chosen masters) and its autosaved draft (Bloque 4B U1). Opening one
 * loads it in the Studio; deleting asks first, because
 * the project leaves the list at once and is erased after a 30-day grace.
 */
/** i18n key of each Brik IA decision in the library. */
const BRIK_DECISION_KEY = {
  pending: "library.brikDecisionPending",
  approved: "library.brikDecisionApproved",
  adjusted: "library.brikDecisionAdjusted",
  discarded: "library.brikDecisionDiscarded",
} as const;

export default function ProjectList({ onOpen, currentProjectId }: ProjectListProps) {
  const { t } = useTranslation();
  const [projects, setProjects] = useState<LibraryEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [toDelete, setToDelete] = useState<ProjectOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteFailed, setDeleteFailed] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setProjects(await listLibrary());
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    // Loading starts after mount; the state updates arrive asynchronously.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const confirmDelete = async () => {
    if (!toDelete) return;
    setDeleting(true);
    setDeleteFailed(false);
    try {
      await deleteProject(toDelete.id);
      const gone = toDelete.id;
      setProjects((current) => (current ?? []).filter((e) => e.project.id !== gone));
      setToDelete(null);
    } catch {
      setDeleteFailed(true);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <section aria-labelledby="library-projects-title" className="space-y-2">
      <h3
        id="library-projects-title"
        className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]"
      >
        {t("library.projectsTitle", "Tus proyectos")}
      </h3>

      {projects === null && !failed ? (
        <div className="h-14 rounded-2xl animate-pulse bg-[var(--surface-hover)] border border-[var(--border-subtle)]" />
      ) : failed ? (
        <div className="flex items-center justify-between gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-4 py-3">
          <p className="text-xs text-[var(--text-secondary)]">
            {t("library.projectsLoadError", "No se pudieron cargar tus proyectos.")}
          </p>
          <button
            type="button"
            onClick={() => void load()}
            className="flex items-center gap-1.5 rounded-xl bg-[var(--surface-hover)] px-3 py-1.5 text-xs text-[var(--text-primary)] transition-all hover:bg-[var(--surface-active)]"
          >
            <RefreshCw size={13} />
            <span>{t("common.retry", "Reintentar")}</span>
          </button>
        </div>
      ) : projects && projects.length === 0 ? (
        <p className="rounded-2xl border border-dashed border-[var(--border-subtle)] px-4 py-3 text-xs text-[var(--text-muted)]">
          {t("library.noProjects", "Todavía no tienes proyectos. Sube un audio para crear el primero.")}
        </p>
      ) : (
        <ul className="space-y-2">
          {(projects ?? []).map((entry) => {
            const { project, versions } = entry;
            const status = libraryStatus(entry);
            const isCurrent = project.id === currentProjectId;
            return (
              <motion.li
                key={project.id}
                layout
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                className={`flex items-start gap-3 rounded-2xl border px-4 py-3 transition-colors ${
                  isCurrent
                    ? "border-[var(--accent-primary)]/40 bg-[var(--accent-primary)]/10"
                    : "border-[var(--border-subtle)] bg-[var(--surface-elevated)] hover:bg-[var(--surface-hover)]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => onOpen(project.id)}
                  data-project-id={project.id}
                  aria-label={`${t("library.openProject", "Abrir proyecto")}: ${project.name}`}
                  className="flex min-w-0 flex-1 items-start gap-3 text-left cursor-pointer"
                >
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]">
                    <FolderOpen size={15} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="truncate text-sm font-semibold text-[var(--text-primary)]">
                        {project.name}
                      </span>
                      <span
                        className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${STATUS_STYLE[status]}`}
                      >
                        {status === "master"
                          ? t("library.statusMaster", "Master elegido")
                          : status === "mix"
                            ? t("library.statusMix", "Con mezcla")
                            : t("library.statusOriginal", "Original")}
                      </span>
                    </span>
                    <span className="block text-[11px] text-[var(--text-muted)]">
                      {formatDate(project.updatedAt ?? project.createdAt)}
                    </span>
                    {(versions.length > 0 || entry.draft || entry.brik) && (
                      <span className="mt-1.5 flex flex-wrap gap-1.5">
                        {versions.map((version) => (
                          <span
                            key={version.id}
                            className="rounded-lg bg-[var(--surface-hover)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]"
                          >
                            {version.role === "master"
                              ? `${
                                  version.source === "mix"
                                    ? t("library.versionMasterFromMix", "Master de la mezcla")
                                    : t("library.versionMasterFromOriginal", "Master del original")
                                } · ${presetTitle(version.presetId)}`
                              : version.role === "mix"
                                ? t("library.versionMix", "Mezcla")
                                : t("library.versionOriginal", "Original")}
                            {version.createdAt ? ` · ${formatDate(version.createdAt)}` : ""}
                          </span>
                        ))}
                        {entry.draft && (
                          <span className="rounded-lg border border-dashed border-[var(--border-subtle)] px-2 py-0.5 text-[10px] text-[var(--text-muted)]">
                            {t("library.draftSaved", "Borrador guardado")}
                            {entry.draft.presetId ? ` · ${presetTitle(entry.draft.presetId)}` : ""}
                            {entry.draft.updatedAt ? ` · ${formatDate(entry.draft.updatedAt)}` : ""}
                          </span>
                        )}
                        {entry.brik && (
                          <span
                            data-testid="library-brik"
                            className="rounded-lg border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/10 px-2 py-0.5 text-[10px] text-[var(--text-secondary)]"
                          >
                            {t("library.brikProposal", {
                              preset: entry.brik.presetName,
                              decision: t(BRIK_DECISION_KEY[entry.brik.decision]),
                            })}
                          </span>
                        )}
                      </span>
                    )}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setDeleteFailed(false);
                    setToDelete(project);
                  }}
                  aria-label={t("library.deleteProject", "Eliminar proyecto")}
                  title={t("library.deleteProject", "Eliminar proyecto")}
                  className="flex size-8 shrink-0 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-active)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <Trash2 size={14} />
                </button>
              </motion.li>
            );
          })}
        </ul>
      )}

      <AnimatePresence>
        {toDelete && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-project-title"
            className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
          >
            <motion.div
              initial={{ scale: 0.96, y: 8 }}
              animate={{ scale: 1, y: 0 }}
              exit={{ scale: 0.96, y: 8 }}
              className="w-full max-w-sm rounded-3xl border border-[var(--border-strong)] p-5 shadow-2xl backdrop-blur-2xl"
              style={{ background: "var(--bg-glass-elevated)" }}
            >
              <h4 id="delete-project-title" className="text-base font-bold text-[var(--text-primary)]">
                {t("library.deleteProjectTitle", "¿Eliminar este proyecto?")}
              </h4>
              <p className="mt-1 text-xs font-semibold text-[var(--text-primary)]">{toDelete.name}</p>
              <p className="mt-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                {t(
                  "library.deleteProjectBody",
                  "El proyecto desaparecerá de tu biblioteca. Si lo borraste por error, escríbenos dentro de los 30 días siguientes y lo recuperamos.",
                )}
              </p>
              {deleteFailed && (
                <p role="alert" className="mt-2 text-xs text-[var(--accent-warning)]">
                  {t("library.deleteProjectError", "No se pudo eliminar el proyecto. Prueba de nuevo.")}
                </p>
              )}
              <div className="mt-4 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setToDelete(null)}
                  disabled={deleting}
                  className="rounded-xl border border-[var(--border-subtle)] px-3 py-1.5 text-xs text-[var(--text-primary)] transition-colors hover:bg-[var(--surface-hover)] cursor-pointer"
                >
                  {t("common.cancel", "Cancelar")}
                </button>
                <button
                  type="button"
                  onClick={() => void confirmDelete()}
                  disabled={deleting}
                  className="flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-semibold text-[var(--text-on-accent,white)] transition-all hover:brightness-110 cursor-pointer"
                >
                  {deleting && <Loader2 size={13} className="animate-spin" />}
                  {t("library.deleteProjectConfirm", "Eliminar")}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
