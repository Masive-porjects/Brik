/**
 * "Mis beats" in SongStarter (Bloque 3B S6).
 *
 * A signed-in user sees their saved beats and can attach one to a project.
 * A guest has no project and no "Mis beats": they are asked to sign in.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";

const mocks = vi.hoisted(() => ({ createSession: vi.fn(), listBeats: vi.fn() }));

vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/audio/GrooveSequencer", () => ({ default: () => null }));
vi.mock("@/features/projects/components/AttachBeatToProject", () => ({
  default: ({ beat }: { beat: { id: string } }) => <div data-testid={`attach-${beat.id}`} />,
}));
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

const SAVED = {
  id: "b-1",
  name: "Groove 90",
  bpm: 90,
  scale: "minor",
  root_note: "A",
  swing_amount: 0,
  duration: 8,
  created_at: "2026-12-01T10:00:00Z",
};

describe("SongStarter: Mis beats", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.createSession.mockResolvedValue({ session_id: "s-1" });
    mocks.listBeats.mockResolvedValue([SAVED]);
  });
  afterEach(cleanup);

  it("a signed-in user sees their beats and can attach one to a project", async () => {
    render(<SongStarter sessionId={null} onOpenProject={vi.fn()} />);

    expect(screen.getByText("songstarter.myBeats")).toBeTruthy();
    expect(await screen.findByTestId("attach-b-1")).toBeTruthy();
  });

  it("a guest is asked to sign in and no beat library is read", async () => {
    render(<SongStarter sessionId={null} />);

    expect(screen.getByText("songstarter.myBeatsSignIn")).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(mocks.listBeats).not.toHaveBeenCalled();
    expect(screen.queryByTestId("attach-b-1")).toBeNull();
  });

  // Bloque 4A: beats are a per-user collection; nobody sees another's.
  it("signing out drops the previous user's beats from the screen", async () => {
    const { rerender } = render(<SongStarter sessionId={null} onOpenProject={vi.fn()} />);
    await screen.findByTestId("attach-b-1");

    rerender(<SongStarter sessionId={null} />);

    expect(screen.queryByText("Groove 90")).toBeNull();
  });

  it("the next user never sees the previous user's beats when their list fails", async () => {
    const { rerender } = render(<SongStarter sessionId={null} onOpenProject={vi.fn()} />);
    await screen.findByTestId("attach-b-1");

    mocks.listBeats.mockRejectedValue(new Error("Failed to list beats"));
    rerender(<SongStarter sessionId={null} />);
    rerender(<SongStarter sessionId={null} onOpenProject={vi.fn()} />);
    await waitFor(() => expect(mocks.listBeats).toHaveBeenCalledTimes(2));

    expect(screen.queryByText("Groove 90")).toBeNull();
  });
});
