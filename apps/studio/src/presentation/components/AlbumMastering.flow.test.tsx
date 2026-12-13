/**
 * The album flow (album-flow-and-download-gating S1, S2, S4, S6): each track
 * shows its own analysis matched by asset id, one genre applies to the whole
 * album, everyone previews the masters in the app and only an admin gets the
 * ZIP download.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

const api = vi.hoisted(() => ({
  createProject: vi.fn(),
  addOriginalToProject: vi.fn(),
  negotiateProjectAlbum: vi.fn(),
  processProjectAlbum: vi.fn(),
  downloadProjectAlbumTrack: vi.fn(),
  setProjectGenre: vi.fn(),
  getAlbumTrackMediaUrl: vi.fn(),
  uploadAudio: vi.fn(),
  downloadMastered: vi.fn(),
  getAudioUrl: vi.fn(),
  negotiateAlbum: vi.fn(),
  processAlbum: vi.fn(),
  submitProjectSessionMix: vi.fn(),
  getProjectJob: vi.fn(),
}));

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, a?: unknown) =>
      a && typeof a === "object" ? `${key}:${Object.values(a as Record<string, unknown>).join(",")}` : key,
  }),
}));
vi.mock("@/lib/api", () => ({ createProject: api.createProject }));
vi.mock("@/adapters/api/projects", () => ({
  addOriginalToProject: api.addOriginalToProject,
  negotiateProjectAlbum: api.negotiateProjectAlbum,
  processProjectAlbum: api.processProjectAlbum,
  downloadProjectAlbumTrack: api.downloadProjectAlbumTrack,
  setProjectGenre: api.setProjectGenre,
  getAlbumTrackMediaUrl: api.getAlbumTrackMediaUrl,
  submitProjectSessionMix: api.submitProjectSessionMix,
  getProjectJob: api.getProjectJob,
}));
vi.mock("@/adapters/api/client", () => ({
  uploadAudio: api.uploadAudio,
  downloadMastered: api.downloadMastered,
  getAudioUrl: api.getAudioUrl,
}));
vi.mock("@/adapters/api/album", () => ({
  negotiateAlbum: api.negotiateAlbum,
  processAlbum: api.processAlbum,
}));

import AlbumMastering from "./AlbumMastering";

const files = () => [
  new File([new Uint8Array([1])], "uno.wav", { type: "audio/wav" }),
  new File([new Uint8Array([2])], "dos.wav", { type: "audio/wav" }),
];

const drop = (container: HTMLElement) => {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: files() } });
};

const analysis = (over: Record<string, unknown>) => ({
  integrated_lufs: -12,
  true_peak_dbtp: -1,
  genre: "pop",
  genre_source: "detected",
  auto_genre: "pop",
  is_already_mastered: false,
  needs_mix: false,
  recommended_path: "master_only",
  ...over,
});

/** The backend answers in its own order: a-2 first, then a-1. */
const negotiated = (genreSource: "detected" | "user" = "detected") => ({
  target_base_lufs_db: -14,
  lra_median_lu: 6,
  tracks: [
    {
      asset_id: "a-2",
      track_number: 2,
      input_lufs_db: -8.2,
      input_lra_lu: 4.1,
      negotiated_target_lufs_db: -13.5,
      offset_db: 0.5,
      // Negotiate measures no true peak: it comes from the track's own analysis.
      analysis: analysis({
        true_peak_dbtp: -0.3,
        genre: genreSource === "user" ? "rock" : "electronic",
        genre_source: genreSource,
        auto_genre: "electronic",
        is_already_mastered: true,
      }),
    },
    {
      asset_id: "a-1",
      track_number: 1,
      input_lufs_db: -20.4,
      input_lra_lu: 9.7,
      negotiated_target_lufs_db: -14.5,
      offset_db: -0.5,
      analysis: analysis({
        true_peak_dbtp: -3.2,
        genre: genreSource === "user" ? "rock" : "reggaeton",
        genre_source: genreSource,
        auto_genre: "reggaeton",
        needs_mix: true,
        recommended_path: "mix_then_master",
      }),
    },
  ],
});

const mastered = (ids: string[] = ["a-2", "a-1"]) => ({
  target_base_lufs_db: -14,
  lra_median_lu: 6,
  tracks: ids.map((id) => ({
    asset_id: id,
    original_filename: null,
    negotiated_target_lufs_db: -14,
    output_lufs_db: -14.1,
    output_lra_lu: 6,
    output_crest_db: 9,
    output_true_peak_dbtp: -1,
    lufs_deviation_db: -0.1,
    within_tolerance: true,
    warnings: [],
  })),
});

const rowOf = (name: string) => screen.getByText(name).closest("tr") as HTMLElement;

function signedInAlbum() {
  api.createProject.mockResolvedValue({ id: "p-album" });
  api.addOriginalToProject.mockImplementation(async (_pid: string, file: File) => ({
    projectId: "p-album",
    assetId: file.name === "uno.wav" ? "a-1" : "a-2",
  }));
  api.negotiateProjectAlbum.mockResolvedValue(negotiated());
  api.processProjectAlbum.mockResolvedValue(mastered());
  // uno.wav needs a mix by its verdict: the Mix step handles it (album-mix-master-steps S1).
  api.submitProjectSessionMix.mockResolvedValue({ job_id: "job-1", status: "processing", poll_url: "" });
  api.getProjectJob.mockResolvedValue({ job_id: "job-1", status: "completed", progress: 100 });
}

async function masterSignedIn(role: "user" | "admin") {
  signedInAlbum();
  const { container } = render(
    <AuthRoleProvider role={role}>
      <AlbumMastering signedIn />
    </AuthRoleProvider>,
  );
  drop(container);
  await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(1));
  fireEvent.click(await screen.findByRole("button", { name: "album.mixGroup:1" }));
  fireEvent.click(await screen.findByRole("button", { name: "album.masterGroup:2" }));
  await screen.findByText("album.doneTitle");
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AlbumMastering per-track analysis (S4)", () => {
  it("matches each track's analysis by asset id, whatever order the backend answers in", async () => {
    signedInAlbum();
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);

    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("-20.4")).toBeTruthy());
    const uno = within(rowOf("uno.wav"));
    expect(uno.getByText("-3.2")).toBeTruthy();
    expect(uno.getByText("9.7")).toBeTruthy();
    expect(uno.getByText("-14.5")).toBeTruthy();
    expect(uno.getByText("brik.genres.reggaeton")).toBeTruthy();
    expect(uno.getByText("album.status.needsMix")).toBeTruthy();

    const dos = within(rowOf("dos.wav"));
    expect(dos.getByText("-8.2")).toBeTruthy();
    expect(dos.getByText("brik.genres.electronic")).toBeTruthy();
    expect(dos.getByText("album.status.alreadyMastered")).toBeTruthy();
    expect(dos.queryByText("album.status.readyForMaster")).toBeNull();
  });

  it("a guest sees the loudness of each track but no genre or mix verdict", async () => {
    api.uploadAudio.mockImplementation(async (file: File) => ({
      session_id: file.name === "uno.wav" ? "s-1" : "s-2",
    }));
    api.negotiateAlbum.mockResolvedValue({
      target_base_lufs_db: -14,
      lra_median_lu: 6,
      tracks: [
        { session_id: "s-2", track_number: 2, input_lufs_db: -8.2, input_true_peak_dbtp: -0.3, input_lra_lu: 4.1, negotiated_target_lufs_db: -13.5, offset_db: 0.5 },
        { session_id: "s-1", track_number: 1, input_lufs_db: -20.4, input_true_peak_dbtp: -3.2, input_lra_lu: 9.7, negotiated_target_lufs_db: -14.5, offset_db: -0.5 },
      ],
    });
    const { container } = render(<AlbumMastering />);
    drop(container);

    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("-20.4")).toBeTruthy());
    expect(within(rowOf("dos.wav")).getByText("-8.2")).toBeTruthy();
    expect(screen.queryByText(/album\.status\./)).toBeNull();
    expect(screen.queryByLabelText("analysis.genreEdit")).toBeNull();
  });
});

describe("AlbumMastering album genre (S1)", () => {
  it("one picker for the album: keeps the genre on the project and measures the album again", async () => {
    signedInAlbum();
    api.negotiateProjectAlbum
      .mockResolvedValueOnce(negotiated())
      .mockResolvedValueOnce(negotiated("user"));
    api.setProjectGenre.mockResolvedValue({});
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);

    const picker = (await screen.findByLabelText("analysis.genreEdit")) as HTMLSelectElement;
    expect(screen.getAllByLabelText("analysis.genreEdit")).toHaveLength(1);
    expect(picker.value).toBe("auto");

    fireEvent.change(picker, { target: { value: "rock" } });

    await waitFor(() => expect(api.setProjectGenre).toHaveBeenCalledWith("p-album", "rock"));
    await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("brik.genres.rock")).toBeTruthy());
    expect((screen.getByLabelText("analysis.genreEdit") as HTMLSelectElement).value).toBe("rock");
  });
});

describe("AlbumMastering mastering progress", () => {
  it("shows no spinner before mastering and an indeterminate progress while it runs", async () => {
    signedInAlbum();
    let finish: (value: unknown) => void = () => undefined;
    api.processProjectAlbum.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);

    const process = await screen.findByRole("button", { name: "album.masterGroup:1" });
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(container.querySelector(".animate-spin")).toBeNull();

    fireEvent.click(process);
    expect(await screen.findByRole("progressbar")).toBeTruthy();
    expect(screen.queryByText(/%/)).toBeNull();

    finish(mastered());
    await screen.findByText("album.doneTitle");
    // The bar fades out (exit animation) once the master answers.
    await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
  });
});

describe("AlbumMastering preview and download by role (S2, S6)", () => {
  it("a common user can play every master in the app and sees the ZIP download locked, with a premium note", async () => {
    await masterSignedIn("user");
    expect(within(rowOf("uno.wav")).getByRole("button", { name: "album.playTrack:uno.wav" })).toBeTruthy();
    expect(within(rowOf("dos.wav")).getByRole("button", { name: "album.playTrack:dos.wav" })).toBeTruthy();
    const zip = screen.getByRole("button", { name: "album.downloadZip" });
    expect(zip.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(zip);
    expect(api.downloadProjectAlbumTrack).not.toHaveBeenCalled();
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
  });

  it("an admin gets the ZIP download", async () => {
    await masterSignedIn("admin");
    expect(screen.getByRole("button", { name: "album.downloadZip" }).getAttribute("aria-disabled")).toBeNull();
  });

  it("play asks the album's playback URL of that track by asset id", async () => {
    api.getAlbumTrackMediaUrl.mockResolvedValue({ url: "https://r2.example/a-1", expires_in: 600 });
    await masterSignedIn("user");

    fireEvent.click(within(rowOf("uno.wav")).getByRole("button", { name: "album.playTrack:uno.wav" }));

    await waitFor(() => expect(api.getAlbumTrackMediaUrl).toHaveBeenCalledWith("p-album", "a-1"));
    expect(
      await within(rowOf("uno.wav")).findByRole("button", { name: "album.pauseTrack:uno.wav" }),
    ).toBeTruthy();
    expect(api.downloadProjectAlbumTrack).not.toHaveBeenCalled();
  });

  it("a guest plays the session's mastered audio, never the download route", async () => {
    api.uploadAudio.mockImplementation(async (file: File) => ({
      session_id: file.name === "uno.wav" ? "s-1" : "s-2",
    }));
    api.negotiateAlbum.mockResolvedValue({
      target_base_lufs_db: -14,
      lra_median_lu: 6,
      tracks: ["s-1", "s-2"].map((id, i) => ({ session_id: id, track_number: i + 1, input_lufs_db: -20, input_true_peak_dbtp: -1, input_lra_lu: 5, negotiated_target_lufs_db: -14, offset_db: 0 })),
    });
    api.processAlbum.mockResolvedValue({
      ...mastered(),
      tracks: mastered().tracks.map(({ asset_id, ...t }) => ({ ...t, session_id: asset_id === "a-1" ? "s-1" : "s-2" })),
    });
    api.getAudioUrl.mockReturnValue("http://localhost:8000/api/session/s-1/audio/mastered");
    const { container } = render(<AlbumMastering />);
    drop(container);
    await waitFor(() => expect(api.negotiateAlbum).toHaveBeenCalledTimes(1));
    // A guest has no mix step: the whole album is mastered.
    fireEvent.click(await screen.findByRole("button", { name: "album.masterGroup:2" }));
    expect(screen.queryByRole("button", { name: /album\.mixGroup/ })).toBeNull();
    await screen.findByText("album.doneTitle");

    fireEvent.click(within(rowOf("uno.wav")).getByRole("button", { name: "album.playTrack:uno.wav" }));

    await waitFor(() => expect(api.getAudioUrl).toHaveBeenCalledWith("s-1", "mastered"));
    expect(api.downloadMastered).not.toHaveBeenCalled();
  });
});

describe("AlbumMastering mix and master steps (album-mix-master-steps S1, S2)", () => {
  async function measuredAlbum() {
    signedInAlbum();
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);
    await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(1));
    await screen.findByRole("button", { name: "album.mixGroup:1" });
  }
  const masterButton = (count: number) =>
    screen.getByRole("button", { name: `album.masterGroup:${count}` }) as HTMLButtonElement;

  it("offers no manual mix switch: the analysis alone decides each track's group", async () => {
    await measuredAlbum();

    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(within(rowOf("uno.wav")).getByText("album.status.needsMix")).toBeTruthy();
    expect(within(rowOf("dos.wav")).getByText("album.status.alreadyMastered")).toBeTruthy();
    // One step per group: mix the track that needs it, master the one that is ready.
    expect(masterButton(1)).toBeTruthy();
  });

  it("Mix mixes only the tracks that need it and masters nothing", async () => {
    await measuredAlbum();

    fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));

    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy());
    expect(api.submitProjectSessionMix).toHaveBeenCalledTimes(1);
    expect(api.submitProjectSessionMix).toHaveBeenCalledWith("p-album", {}, undefined, "a-1");
    expect(api.processProjectAlbum).not.toHaveBeenCalled();
    // Nothing left to mix; the mixed track joins the master group.
    expect(screen.queryByRole("button", { name: /album\.mixGroup/ })).toBeNull();
    expect(masterButton(2)).toBeTruthy();
  });

  it("while a track mixes, every other step is locked and the real DSP stage is shown", async () => {
    await measuredAlbum();
    let finish: (() => void) | null = null;
    api.getProjectJob
      .mockResolvedValueOnce({ job_id: "job-1", status: "processing", progress: 40, stage: "eq" })
      .mockImplementation(
        () =>
          new Promise((resolve) => {
            finish = () => resolve({ job_id: "job-1", status: "completed", progress: 100 });
          }),
      );

    fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));

    await screen.findByText("mezcla.stages.eq");
    expect(within(rowOf("uno.wav")).getByText("40%")).toBeTruthy();
    expect(masterButton(1).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "album.analyze" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByLabelText("analysis.genreEdit")).toBeNull();

    await waitFor(() => expect(finish).not.toBeNull(), { timeout: 5000 });
    (finish as unknown as () => void)();
    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy());
  }, 10000);

  it("Master first masters only the ready tracks and leaves the ones that need a mix alone", async () => {
    await measuredAlbum();
    api.processProjectAlbum.mockResolvedValue(mastered(["a-2"]));

    fireEvent.click(masterButton(1));
    await screen.findByText("album.doneTitle");

    // A partial master is offset against the whole album's LRA median (L8).
    expect(api.processProjectAlbum).toHaveBeenCalledWith("p-album", {
      assetIds: ["a-2"],
      targetLufsDb: -14,
      lraMedianLu: 6,
    });
    expect(api.submitProjectSessionMix).not.toHaveBeenCalled();
    expect(within(rowOf("uno.wav")).getByText("album.status.needsMix")).toBeTruthy();
    // The track that needs a mix is still waiting for its own step.
    expect(screen.getByRole("button", { name: "album.mixGroup:1" })).toBeTruthy();
  });

  it("a failed mix says so and masters nothing", async () => {
    await measuredAlbum();
    api.getProjectJob.mockResolvedValue({ job_id: "job-1", status: "error", progress: 0 });

    fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));

    await screen.findByText("album.errors.mix:uno.wav");
    expect(api.processProjectAlbum).not.toHaveBeenCalled();
    expect(within(rowOf("uno.wav")).getByText("album.status.mixFailed")).toBeTruthy();
  });

  it("a mixed track stays mixed after the album is measured again", async () => {
    await measuredAlbum();
    fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));
    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "album.analyze" }));
    await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(2));

    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy());
  });
});

describe("AlbumMastering analysis details (S6)", () => {
  it("each track's info icon shows what its analysis found", async () => {
    signedInAlbum();
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);
    await waitFor(() => expect(api.negotiateProjectAlbum).toHaveBeenCalledTimes(1));

    fireEvent.click(within(rowOf("uno.wav")).getByRole("button", { name: "album.analysisInfo:uno.wav" }));

    const details = await screen.findByRole("tooltip");
    expect(within(details).getByText("album.verdict.needsMix")).toBeTruthy();
    expect(within(details).getByText("-12.0 LUFS")).toBeTruthy();
    expect(within(details).getByText("-3.2 dBTP")).toBeTruthy();
    expect(within(details).getByText("brik.genres.reggaeton")).toBeTruthy();
  });

  it("the album genre can't be changed while the album is being measured", async () => {
    signedInAlbum();
    const { container } = render(<AlbumMastering signedIn />);
    drop(container);
    await screen.findByLabelText("analysis.genreEdit");
    let release: (v: unknown) => void = () => {};
    api.negotiateProjectAlbum.mockImplementationOnce(() => new Promise((r) => (release = r)));

    fireEvent.click(screen.getByRole("button", { name: "album.analyze" }));

    await waitFor(() => expect(screen.queryByLabelText("analysis.genreEdit")).toBeNull());
    release(negotiated());
    await screen.findByLabelText("analysis.genreEdit");
  });
});
