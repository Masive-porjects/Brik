/**
 * The splitter's per-stem WAV links are downloads: admins only (role gating
 * S3). A common user sees them locked with a premium note on click
 * (album-mix-master-steps S5), and still hears and mixes the stems.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";
import type { StudioBackend } from "@/features/mastering/studioBackend";

vi.mock("@/i18n", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: unknown) => (typeof fallback === "string" ? fallback : key),
  }),
}));
const { getMediaUrlMock } = vi.hoisted(() => ({ getMediaUrlMock: vi.fn() }));
vi.mock("@/adapters/api/projects", () => ({ getMediaUrl: getMediaUrlMock }));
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

const studio = {
  stemMedia: (stem: string) => ({ projectId: "p-1", kind: "stem", stem }),
} as unknown as StudioBackend;

function splitterAs(role: "user" | "admin") {
  const state = { ...createDefaultStemState(), splitDone: true };
  return render(
    <AuthRoleProvider role={role}>
      <StemSplitter state={state} onChange={vi.fn()} onSplit={vi.fn()} studio={studio} />
    </AuthRoleProvider>,
  );
}

describe("StemSplitter stem downloads by role", () => {
  it("a common user sees each WAV download locked, with no file link, and a click shows the premium note", () => {
    const { container } = splitterAs("user");
    expect(container.querySelectorAll("a[download], a[href]")).toHaveLength(0);
    const locked = screen.getAllByTitle("Descargar WAV");
    expect(locked.length).toBeGreaterThan(0);
    expect(locked.every((el) => el.getAttribute("aria-disabled") === "true")).toBe(true);
    fireEvent.click(locked[0]);
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
  });

  it("an admin gets a WAV download link per stem", () => {
    const { container } = splitterAs("admin");
    expect(container.querySelectorAll("a[download]").length).toBeGreaterThan(0);
  });

  it("an admin's click saves the stem from an attachment URL, not the cross-origin playback URL", async () => {
    getMediaUrlMock.mockResolvedValue({ url: "https://r2.test/vocals?att", expires_in: 900 });
    const saved: { href: string; download: string }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push({ href: this.href, download: this.download });
    });
    splitterAs("admin");
    const link = screen.getAllByTitle("Descargar WAV")[0];

    // A real click on the link: the browser would otherwise follow the signed
    // URL and play the WAV, because `download` is ignored cross-origin.
    const notPrevented = fireEvent.click(link);

    expect(notPrevented).toBe(false);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(getMediaUrlMock).toHaveBeenCalledWith("p-1", expect.objectContaining({ kind: "stem", download: true }));
    expect(saved[0].href).toBe("https://r2.test/vocals?att");
    expect(saved[0].download).toMatch(/\.wav$/);
    vi.restoreAllMocks();
  });
});
