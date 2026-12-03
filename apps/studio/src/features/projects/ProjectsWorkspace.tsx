"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import { useTranslation } from "@/i18n/useTranslation";
import { listAssets, type ProjectAsset } from "@/adapters/api/client";
import { useProject, type ProjectDocumentV1 } from "./ProjectContext";
import { useProjectLibrary } from "./useProjectLibrary";
import { useProjectJob } from "./useProjectJob";

interface ProjectsWorkspaceProps {
  userId: string;
}

/** Authenticated Projects view. It consumes the existing API helpers and the
 *  existing ProjectProvider; no new global state and no direct R2 access. */
export function ProjectsWorkspace({ userId }: ProjectsWorkspaceProps) {
  const { t } = useTranslation();
  const project = useProject();
  const library = useProjectLibrary(userId, true);
  const job = useProjectJob(project.projectId, !!project.projectId);

  const [newName, setNewName] = useState("");
  const [masterName, setMasterName] = useState("");
  const [assets, setAssets] = useState<ProjectAsset[]>([]);
  const [assetsError, setAssetsError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) {
        setMasterName(project.document?.master_intent.master_name ?? "");
      }
    });
    return () => { cancelled = true; };
  }, [project.document]);

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setAssets([]);
      setAssetsError(null);
      if (!project.projectId) return;
      listAssets(project.projectId)
        .then((rows) => { if (!cancelled) setAssets(rows); })
        .catch((err: unknown) => {
          if (!cancelled) {
            setAssetsError(err instanceof Error ? err.message : "Could not load assets");
          }
        });
    });
    return () => { cancelled = true; };
  }, [project.projectId]);

  const onCreate = useCallback(async (event: React.FormEvent) => {
    event.preventDefault();
    const name = newName.trim();
    if (!name) return;
    const created = await library.create(name);
    if (created) {
      setNewName("");
      job.reset();
      await project.loadProject(created.id);
    }
  }, [job, library, newName, project]);

  const onOpen = useCallback(async (projectId: string) => {
    job.reset();
    await project.loadProject(projectId);
  }, [job, project]);

  const onSave = useCallback(async () => {
    if (!project.document) return;
    const draft: ProjectDocumentV1 = {
      ...project.document,
      master_intent: {
        ...project.document.master_intent,
        master_name: masterName.trim() || null,
      },
      updated_by: "user",
    };
    setSavedNotice(false);
    const saved = await project.saveDocument(draft);
    if (saved) setSavedNotice(true);
  }, [masterName, project]);

  return (
    <main className="min-h-screen bg-[var(--bg-base)] text-[var(--text-primary)] px-4 py-10 sm:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="font-serif text-3xl sm:text-4xl">{t("projects.title", "My projects")}</h1>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">
              {t("projects.subtitle", "Create, open and manage your projects in the Studio")}
            </p>
          </div>
          <Link
            href="/upload"
            className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-4 py-2 text-sm text-[var(--accent-primary)] transition-colors hover:brightness-110"
          >
            {t("projects.backToStudio", "Back to Studio")}
          </Link>
        </header>

        <motion.form
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35 }}
          onSubmit={onCreate}
          className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-4 backdrop-blur-2xl"
        >
          <label className="sr-only" htmlFor="project-name">
            {t("projects.namePlaceholder", "Project name")}
          </label>
          <input
            id="project-name"
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder={t("projects.namePlaceholder", "Project name")}
            className="min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-3 py-2 text-sm text-[var(--text-primary)] outline-none focus:border-[var(--accent-primary)]"
          />
          <button
            type="submit"
            disabled={library.creating || !newName.trim()}
            className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--bg-base)] transition-opacity disabled:opacity-40"
          >
            {library.creating
              ? t("projects.creating", "Creating...")
              : t("projects.create", "Create project")}
          </button>
        </motion.form>

        {library.error && (
          <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300">
            <span>{library.error}</span>
            <button type="button" onClick={() => void library.refresh()} className="underline">
              {t("projects.retry", "Retry")}
            </button>
          </div>
        )}

        <div className="grid gap-6 lg:grid-cols-[minmax(0,18rem)_minmax(0,1fr)]">
          <section aria-label={t("projects.title", "My projects")} className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-4">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
              {t("projects.title", "My projects")}
            </h2>
            {library.loading ? (
              <p className="text-sm text-[var(--text-secondary)]">
                {t("projects.loading", "Loading projects...")}
              </p>
            ) : library.projects.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[var(--border-subtle)] p-5 text-center">
                <p className="text-sm">{t("projects.empty", "You have no projects yet.")}</p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  {t("projects.emptyHint", "Create the first one to get started.")}
                </p>
              </div>
            ) : (
              <ul className="space-y-2">
                {library.projects.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => void onOpen(item.id)}
                      aria-current={project.projectId === item.id ? "true" : undefined}
                      className={`w-full rounded-xl border px-3 py-2 text-left text-sm transition-colors ${
                        project.projectId === item.id
                          ? "border-[var(--accent-primary)] bg-[var(--accent-primary)]/10"
                          : "border-[var(--border-subtle)] hover:bg-[var(--surface-hover)]"
                      }`}
                    >
                      <span className="block truncate font-medium">{item.name}</span>
                      <span className="block text-xs text-[var(--text-secondary)]">
                        {item.bpm ? `${item.bpm} BPM` : item.musicalKey || item.id}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-5">
            {!project.document ? (
              <div className="py-10 text-center">
                <p className="font-medium">{t("projects.selectProject", "Choose a project")}</p>
                <p className="mt-1 text-sm text-[var(--text-secondary)]">
                  {t("projects.selectHint", "Select a project to see its document and run jobs.")}
                </p>
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-lg font-semibold">{t("projects.document", "V1 document")}</h2>
                  <span className="rounded-full border border-[var(--border-subtle)] px-3 py-1 text-xs text-[var(--text-secondary)]">
                    {t("projects.version", "Version")} {project.version}
                  </span>
                </div>

                {project.error && <p role="alert" className="text-sm text-red-300">{project.error}</p>}
                {savedNotice && (
                  <p role="status" className="text-sm text-emerald-400">
                    {t("projects.saved", "Document saved")}
                  </p>
                )}

                {project.occConflict && (
                  <div role="alert" className="space-y-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4">
                    <p className="text-sm font-semibold text-amber-300">
                      {t("projects.conflictTitle", "The document changed elsewhere")}
                    </p>
                    <p className="text-xs text-amber-200/80">
                      {t("projects.conflictBody", {
                        local: project.version,
                        remote: project.occConflict.remoteVersion,
                      })}
                    </p>
                    <div className="flex flex-wrap gap-2">
                      <button type="button" onClick={project.keepRemote} className="rounded-lg border border-amber-400/40 px-3 py-1.5 text-xs text-amber-200">
                        {t("projects.keepRemote", "Keep remote version")}
                      </button>
                      <button type="button" onClick={() => void project.retrySave()} className="rounded-lg border border-amber-400/40 px-3 py-1.5 text-xs text-amber-200">
                        {t("projects.retrySave", "Retry with remote version")}
                      </button>
                    </div>
                  </div>
                )}

                <div className="space-y-2">
                  <label htmlFor="master-name" className="block text-xs text-[var(--text-secondary)]">
                    {t("projects.masterName", "Master name")}
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <input
                      id="master-name"
                      value={masterName}
                      onChange={(event) => {
                        setMasterName(event.target.value);
                        setSavedNotice(false);
                      }}
                      placeholder={t("projects.masterNamePlaceholder", "Optional")}
                      className="min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 text-sm outline-none focus:border-[var(--accent-primary)]"
                    />
                    <button
                      type="button"
                      onClick={() => void onSave()}
                      disabled={!project.canSave}
                      className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--bg-base)] disabled:opacity-40"
                    >
                      {project.loading
                        ? t("projects.saving", "Saving...")
                        : t("projects.save", "Save document")}
                    </button>
                  </div>
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-4">
                  <h2 className="mb-2 text-sm font-semibold">
                    {t("projects.assets", "Project files")}
                  </h2>
                  {assetsError ? (
                    <p className="text-xs text-red-300">{assetsError}</p>
                  ) : assets.length === 0 ? (
                    <p className="text-xs text-[var(--text-secondary)]">
                      {t("projects.noAssets", "No files yet.")}
                    </p>
                  ) : (
                    <ul className="space-y-1 text-xs text-[var(--text-secondary)]">
                      {assets.map((asset) => (
                        <li key={asset.id} className="flex justify-between gap-3">
                          <span className="truncate">{asset.originalFilename || asset.kind}</span>
                          <span>{asset.kind}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-4">
                  <h2 className="mb-2 text-sm font-semibold">{t("projects.jobs", "Project jobs")}</h2>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => void job.submit("mix")}
                      disabled={job.submitting || !!job.jobId}
                      className="rounded-xl border border-[var(--border-subtle)] px-4 py-2 text-sm hover:border-[var(--accent-primary)] disabled:opacity-40"
                    >
                      {t("projects.runMix", "Run mix")}
                    </button>
                    <button
                      type="button"
                      onClick={() => void job.submit("master")}
                      disabled={job.submitting || !!job.jobId}
                      className="rounded-xl border border-[var(--border-subtle)] px-4 py-2 text-sm hover:border-[var(--accent-primary)] disabled:opacity-40"
                    >
                      {t("projects.runMaster", "Run master")}
                    </button>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center gap-3 text-xs text-[var(--text-secondary)]">
                    <span>
                      {t("projects.jobStatus", "Job status")}: {job.jobId
                        ? t(`projects.status${job.status.charAt(0).toUpperCase()}${job.status.slice(1)}`, job.status)
                        : t("projects.jobIdle", "No active job")}
                    </span>
                    {job.jobId && <span>{job.progress}%</span>}
                    {job.jobId && (
                      <button type="button" onClick={() => void job.pollOnce()} className="underline">
                        {t("projects.poll", "Refresh status")}
                      </button>
                    )}
                    {job.jobId && (
                      <button type="button" onClick={job.reset} className="underline">
                        {t("projects.reset", "Clear")}
                      </button>
                    )}
                  </div>
                  {job.progress > 0 && (
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-hover)]">
                      <div className="h-full bg-[var(--accent-primary)]" style={{ width: `${job.progress}%` }} />
                    </div>
                  )}
                  {job.error && <p role="alert" className="mt-2 text-xs text-red-300">{job.error}</p>}
                </div>
              </>
            )}
          </section>
        </div>
      </div>
    </main>
  );
}
