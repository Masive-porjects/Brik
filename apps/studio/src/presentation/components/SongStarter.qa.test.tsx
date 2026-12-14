/**
 * QA-03: the scale options go through i18n (they stayed in Spanish in
 * English). QA-06: a failed "Generar Beat" must tell the user instead of
 * silently going back to the initial state.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, within } from "@testing-library/react";

const mocks = vi.hoisted(() => ({
  createSession: vi.fn(),
  listBeats: vi.fn(),
  generateBeat: vi.fn(),
}));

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
    generateBeat: mocks.generateBeat,
    saveBeat: vi.fn(),
  };
});

import SongStarter from "./SongStarter";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const SCALE_KEYS = [
  "major",
  "naturalMinor",
  "dorian",
  "phrygian",
  "lydian",
  "mixolydian",
  "aeolian",
  "locrian",
  "pentatonicMajor",
  "pentatonicMinor",
  "harmonicMinor",
  "diminished",
];

describe("SongStarter scale options (QA-03)", () => {
  it("labels every scale through i18n, one key per option", () => {
    mocks.createSession.mockResolvedValue({ session_id: "s1" });
    mocks.listBeats.mockResolvedValue([]);
    render(<SongStarter sessionId="s1" />);

    const scaleSelect = screen
      .getAllByRole("combobox")
      .find((s) => within(s).queryByText("songstarter.scales.major")) as HTMLSelectElement;
    expect(scaleSelect).toBeTruthy();
    const labels = within(scaleSelect).getAllByRole("option").map((o) => o.textContent);
    expect(labels).toEqual(SCALE_KEYS.map((k) => `songstarter.scales.${k}`));
  });

  it("keeps the same scale values sent to the backend", () => {
    mocks.listBeats.mockResolvedValue([]);
    render(<SongStarter sessionId="s1" />);
    const scaleSelect = screen
      .getAllByRole("combobox")
      .find((s) => within(s).queryByText("songstarter.scales.major")) as HTMLSelectElement;
    const values = within(scaleSelect).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
    expect(values).toEqual([
      "major",
      "natural_minor",
      "dorian",
      "phrygian",
      "lydian",
      "mixolydian",
      "natural_minor",
      "locrian",
      "pentatonic_major",
      "pentatonic_minor",
      "harmonic_minor",
      "locrian",
    ]);
  });
});

describe("SongStarter generate failure (QA-06)", () => {
  it("shows a visible error when the beat cannot be generated", async () => {
    mocks.listBeats.mockResolvedValue([]);
    mocks.generateBeat.mockRejectedValue(new Error("boom"));
    render(<SongStarter sessionId="s1" />);

    fireEvent.click(await screen.findByRole("button", { name: /songstarter.generateBeat/ }));

    expect((await screen.findByRole("alert")).textContent).toContain("songstarter.generateError");
    expect(mocks.generateBeat).toHaveBeenCalledOnce();
  });

  it("clears the error on a later successful generation", async () => {
    mocks.listBeats.mockResolvedValue([]);
    mocks.generateBeat.mockRejectedValueOnce(new Error("boom")).mockReturnValueOnce(new Promise(() => {}));
    render(<SongStarter sessionId="s1" />);

    const button = await screen.findByRole("button", { name: /songstarter.generateBeat/ });
    fireEvent.click(button);
    await screen.findByRole("alert");
    fireEvent.click(await screen.findByRole("button", { name: /songstarter.generateBeat/ }));

    await vi.waitFor(() => expect(mocks.generateBeat).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
