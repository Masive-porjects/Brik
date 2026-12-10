/**
 * The splitter's per-stem WAV links are downloads: admins only (role gating
 * S3). A common user still hears and mixes the stems.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";
import type { StudioBackend } from "@/features/mastering/studioBackend";

vi.mock("@/i18n", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: unknown) => (typeof fallback === "string" ? fallback : key),
  }),
}));
vi.mock("@/adapters/api/useMediaSrc", () => ({
  useMediaSrc: (locator: unknown) => ({
    src: locator ? "blob:stem" : null,
    loading: false,
    error: null,
    onError: () => undefined,
  }),
}));
vi.mock("wavesurfer.js", () => ({
  default: {
    create: () => ({
      load: () => Promise.resolve(),
      on: vi.fn(),
      unAll: vi.fn(),
      pause: vi.fn(),
      destroy: vi.fn(),
      playPause: vi.fn(),
      setVolume: vi.fn(),
      getDuration: () => 0,
    }),
  },
}));

import StemSplitter, { createDefaultStemState } from "./StemSplitter";

afterEach(cleanup);

const studio = { stemMedia: (stem: string) => ({ kind: "stem", stem }) } as unknown as StudioBackend;

function splitterAs(role: "user" | "admin") {
  const state = { ...createDefaultStemState(), splitDone: true };
  return render(
    <AuthRoleProvider role={role}>
      <StemSplitter state={state} onChange={vi.fn()} onSplit={vi.fn()} studio={studio} />
    </AuthRoleProvider>,
  );
}

describe("StemSplitter stem downloads by role", () => {
  it("a common user gets no WAV download link", () => {
    const { container } = splitterAs("user");
    expect(container.querySelectorAll("a[download]")).toHaveLength(0);
    expect(screen.queryAllByTitle("Descargar WAV")).toHaveLength(0);
  });

  it("an admin gets a WAV download link per stem", () => {
    const { container } = splitterAs("admin");
    expect(container.querySelectorAll("a[download]").length).toBeGreaterThan(0);
  });
});
