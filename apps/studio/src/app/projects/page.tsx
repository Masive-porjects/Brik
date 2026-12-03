"use client";

import Link from "next/link";
import { useAuth } from "@/features/auth";
import { ProjectProvider } from "@/features/projects/ProjectContext";
import { ProjectsWorkspace } from "@/features/projects/ProjectsWorkspace";
import { useTranslation } from "@/i18n/useTranslation";

export default function ProjectsPage() {
  const { user, isLoading } = useAuth();
  const { t } = useTranslation();

  if (isLoading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[var(--bg-base)] text-sm text-[var(--text-secondary)]">
        {t("projects.authLoading", "Loading session...")}
      </main>
    );
  }

  if (!user) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[var(--bg-base)] px-4">
        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-8 text-center">
          <h1 className="text-xl font-semibold">
            {t("projects.signInTitle", "Sign in to see your projects")}
          </h1>
          <p className="mt-2 text-sm text-[var(--text-secondary)]">
            {t("projects.signInBody", "An active session is required to manage projects.")}
          </p>
          <Link
            href="/login"
            className="mt-5 inline-block rounded-xl bg-[var(--accent-primary)] px-5 py-2 text-sm font-semibold text-[var(--bg-base)]"
          >
            {t("auth.signIn", "Sign in")}
          </Link>
        </div>
      </main>
    );
  }

  // The provider is scoped to this route only. Its key is the authenticated
  // user id: changing identity remounts the whole Projects tree, so no document,
  // list or job state can survive from one user to another.
  return (
    <ProjectProvider key={user.id} authReady={!isLoading && !!user}>
      <ProjectsWorkspace userId={user.id} />
    </ProjectProvider>
  );
}
