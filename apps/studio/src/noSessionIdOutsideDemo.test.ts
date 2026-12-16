/**
 * Guard (Bloque 3B F8): "El Studio usa proyectos e IDs de asset: nada de
 * session_id/trackId ni r2_key en el cliente."
 *
 * - No source file names a storage key (`r2_key` / `r2Key`).
 * - A DSP session id appears only in the files that serve a guest's demo
 *   (decision 4: a guest has no project) or that choose between demo and
 *   project. A new file that needs one belongs in this list with its reason.
 */
import { describe, it, expect } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";

const SRC = join(__dirname);

const DEMO_FILES: Record<string, string> = {
  "adapters/api/client.ts": "the demo session routes (/session/{id}/...)",
  "adapters/api/album.ts": "a guest's album by demo sessions",
  "features/mastering/studioBackend.ts": "chooses demo or project; the demo target holds the session id",
  "features/preview/previewApi.ts": "the demo target's preview routes (/session/{id}/preview/...)",
  "features/preview/PresetPreviewPanel.tsx": "rebuilds the demo target from its session id",
  "features/mastering/hooks/useMasteringWorkflow.ts": "a guest's demo session and its restore pointer",
  "features/mastering/hooks/useProcessingProgress.ts": "the demo session's progress (a project polls by project)",
  "features/mastering/components/AgentStemStack.tsx": "a demo stem downloads with the bearer by session",
  "features/mastering/components/AnalysisSidebar.tsx": "the demo share card",
  "features/mastering/components/MasteringCanvas.tsx": "SongStarter's generation session",
  "features/mastering/components/escalationJob.ts": "documents the demo agent route",
  "features/mastering/store/agentStudioStore.ts": "keyed by the studio's store key (a demo session id or project:<id>)",
  "presentation/components/AlbumMastering.tsx": "a guest's album by demo sessions",
  "presentation/components/ShareCard.tsx": "the demo share card's file name",
  "presentation/components/SongStarter.tsx": "beat generation runs on a scratch session (backlog: by user)",
};

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    if (!/\.(ts|tsx)$/.test(name)) return [];
    if (/\.test\.(ts|tsx)$/.test(name) || /\.gen\.ts$/.test(name)) return [];
    return [path];
  });
}

const files = sources(SRC).map((path) => ({
  rel: relative(SRC, path).split(sep).join("/"),
  text: readFileSync(path, "utf-8"),
}));

describe("the client names projects and assets, not sessions or storage keys", () => {
  it("no source file names a storage key", () => {
    const offenders = files.filter((f) => /\br2_?key\b/i.test(f.text)).map((f) => f.rel);
    expect(offenders).toEqual([]);
  });

  it("a session id appears only in the demo files", () => {
    const offenders = files
      .filter((f) => /session_id|sessionId/.test(f.text))
      .map((f) => f.rel)
      .filter((rel) => !(rel in DEMO_FILES));
    expect(offenders).toEqual([]);
  });

  it("every listed demo file still exists", () => {
    const present = new Set(files.map((f) => f.rel));
    expect(Object.keys(DEMO_FILES).filter((rel) => !present.has(rel))).toEqual([]);
  });
});
