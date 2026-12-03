/**
 * A signed-in user whose session cannot be read must see that, instead of
 * SongStarter silently working in an anonymous session.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";

const mocks = vi.hoisted(() => ({ createSession: vi.fn(), listBeats: vi.fn() }));

vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/audio/GrooveSequencer", () => ({ default: () => null }));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/adapters/api/client")>(
    "@/adapters/api/client",
  );
  return {
    ApiError: actual.ApiError,
    createSession: mocks.createSession,
    listBeats: mocks.listBeats,
    deleteBeat: vi.fn(),
    fetchBeatAudioBlob: vi.fn(),
    fetchSavedBeatAudioBlob: vi.fn(),
    generateBeat: vi.fn(),
    saveBeat: vi.fn(),
  };
});

import SongStarter from "./SongStarter";
import { ApiError } from "@/adapters/api/client";

describe("SongStarter identity failure", () => {
  afterEach(cleanup);

  it("shows a visible error when the session cannot be verified", async () => {
    mocks.createSession.mockRejectedValue(new ApiError("Session could not be verified", 401));
    mocks.listBeats.mockResolvedValue([]);

    render(<SongStarter sessionId={null} />);

    expect((await screen.findByRole("alert")).textContent).toContain("songstarter.identityError");
  });

  it("shows no identity error when a session is created", async () => {
    mocks.createSession.mockResolvedValue({ session_id: "s1" });
    mocks.listBeats.mockResolvedValue([]);

    render(<SongStarter sessionId={null} />);

    await vi.waitFor(() => expect(mocks.createSession).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
