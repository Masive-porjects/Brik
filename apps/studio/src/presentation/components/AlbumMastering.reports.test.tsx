/**
 * Album reports and listening (album-mix-master-steps S3, L8): each track
 * reports how it was mixed and how it was mastered, every owner compares its
 * original, mix and master by ear, and a partial master keeps the album's
 * own LRA median.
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
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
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

/** uno.wav (a-1) needs a mix; dos.wav (a-2) goes straight to master. The album median is 7.5. */
const negotiated = {
  target_base_lufs_db: -14,
  lra_median_lu: 7.5,
  tracks: [
    {
      asset_id: "a-1",
      track_number: 1,
      input_lufs_db: -20.4,
      input_lra_lu: 9.7,
      negotiated_target_lufs_db: -14.5,
      offset_db: -0.5,
      analysis: analysis({ needs_mix: true, recommended_path: "mix_then_master" }),
    },
    {
      asset_id: "a-2",
      track_number: 2,
      input_lufs_db: -8.2,
      input_lra_lu: 4.1,
      negotiated_target_lufs_db: -13.5,
      offset_db: 0.5,
      analysis: analysis({ is_already_mastered: true }),
    },
  ],
};

const report = (lufs: number) => ({
  input_sr: 44100,
  output_sr: 44100,
  output_bit_depth: 24,
  lufs_i: lufs,
  true_peak_dbtp: -1,
  lra: 6,
  crest_factor_db: 9,
  stereo_correlation: null,
  target_lufs: -14,
  warnings: [],
  loudness_shortfall: null,
  delivery_qc: null,
});

const mastered = (ids: string[]) => ({
  target_base_lufs_db: -14,
  lra_median_lu: 7.5,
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
    mastering_report: report(id === "a-1" ? -13.9 : -14.2),
  })),
});

const rowOf = (name: string) => screen.getByText(name, { selector: "p" }).closest("tr") as HTMLElement;
const reportPanel = () => screen.getByRole("region", { name: /album\.report\.title/ });

async function measuredAlbum(role: "user" | "admin" = "user") {
  api.createProject.mockResolvedValue({ id: "p-album" });
  api.addOriginalToProject.mockImplementation(async (_pid: string, file: File) => ({
    projectId: "p-album",
    assetId: file.name === "uno.wav" ? "a-1" : "a-2",
  }));
  api.negotiateProjectAlbum.mockResolvedValue(negotiated);
  api.submitProjectSessionMix.mockResolvedValue({ job_id: "job-1", status: "processing", poll_url: "" });
  api.getProjectJob.mockResolvedValue({
    job_id: "job-1",
    status: "completed",
    progress: 100,
    result: { analysis: { tempo_bpm: 97.6, sample_rate: 48000 } },
  });
  api.getAlbumTrackMediaUrl.mockImplementation(async (_p: string, asset: string, kind = "master") => ({
    url: `https://r2.example/${asset}/${kind}`,
    expires_in: 600,
  }));
  const { container } = render(
    <AuthRoleProvider role={role}>
      <AlbumMastering signedIn />
    </AuthRoleProvider>,
  );
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: files() } });
  await screen.findByRole("button", { name: "album.mixGroup:1" });
}

async function mixThenMaster() {
  fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));
  await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy(), { timeout: 3000 });
  api.processProjectAlbum.mockResolvedValue(mastered(["a-1", "a-2"]));
  fireEvent.click(screen.getByRole("button", { name: "album.masterGroup:2" }));
  await screen.findByText("album.doneTitle");
}

const openReport = (name: string) =>
  fireEvent.click(within(rowOf(name)).getByRole("button", { name: `album.report.open:${name}` }));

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

describe("AlbumMastering per-track reports (S3)", () => {
  it("a track has no report before it is mixed or mastered", async () => {
    await measuredAlbum();

    expect(within(rowOf("uno.wav")).queryByRole("button", { name: /album\.report\.open/ })).toBeNull();
    expect(within(rowOf("dos.wav")).queryByRole("button", { name: /album\.report\.open/ })).toBeNull();
  });

  it("a mixed track reports how its mix went, from the mix job's own analysis", async () => {
    await measuredAlbum();
    fireEvent.click(screen.getByRole("button", { name: "album.mixGroup:1" }));
    await waitFor(() => expect(within(rowOf("uno.wav")).getByText("album.status.mixed")).toBeTruthy(), { timeout: 3000 });

    openReport("uno.wav");

    const panel = reportPanel();
    expect(within(panel).getByText("album.report.mixTitle")).toBeTruthy();
    expect(within(panel).getByText("98")).toBeTruthy();
    expect(within(panel).getByText("48000 Hz")).toBeTruthy();
    // Not mastered yet: no master report.
    expect(within(panel).queryByText("album.report.masterTitle")).toBeNull();
  });

  it("a mastered track reports how it was mastered, its own report only", async () => {
    await measuredAlbum();
    await mixThenMaster();

    openReport("dos.wav");

    const panel = reportPanel();
    expect(within(panel).getByText("album.report.masterTitle")).toBeTruthy();
    expect(within(panel).getByText("-14.2 LUFS")).toBeTruthy();
    expect(within(panel).queryByText("-13.9 LUFS")).toBeNull();
    // Straight to master: nothing was mixed.
    expect(within(panel).queryByText("album.report.mixTitle")).toBeNull();
  });

  it("the report can be closed", async () => {
    await measuredAlbum();
    await mixThenMaster();
    openReport("uno.wav");

    fireEvent.click(within(reportPanel()).getByRole("button", { name: "album.report.close" }));

    await waitFor(() => expect(screen.queryByRole("region", { name: /album\.report\.title/ })).toBeNull());
  });
});

describe("AlbumMastering listening (S3)", () => {
  it("a common user compares the original, the mix and the master of a track by ear", async () => {
    await measuredAlbum("user");
    await mixThenMaster();
    openReport("uno.wav");
    const panel = reportPanel();

    fireEvent.click(within(panel).getByRole("button", { name: "album.listen.mix" }));
    await waitFor(() => expect(api.getAlbumTrackMediaUrl).toHaveBeenCalledWith("p-album", "a-1", "mix"));
    fireEvent.click(within(panel).getByRole("button", { name: "album.listen.master" }));
    await waitFor(() => expect(api.getAlbumTrackMediaUrl).toHaveBeenCalledWith("p-album", "a-1", "master"));
    fireEvent.click(within(panel).getByRole("button", { name: "album.listen.original" }));
    await waitFor(() => expect(api.getAlbumTrackMediaUrl).toHaveBeenCalledWith("p-album", "a-1", "original"));

    await waitFor(() =>
      expect(within(panel).getByRole("button", { name: "album.listen.original" }).getAttribute("aria-pressed")).toBe(
        "true",
      ),
    );
    expect(api.downloadProjectAlbumTrack).not.toHaveBeenCalled();
  });

  it("a track that was never mixed offers no mix to listen to", async () => {
    await measuredAlbum("user");
    await mixThenMaster();

    openReport("dos.wav");

    const panel = reportPanel();
    expect(within(panel).queryByRole("button", { name: "album.listen.mix" })).toBeNull();
    expect(within(panel).getByRole("button", { name: "album.listen.original" })).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "album.listen.master" })).toBeTruthy();
  });

  it("switching medium keeps the playback position, so the comparison is at the same moment", async () => {
    await measuredAlbum("user");
    await mixThenMaster();
    openReport("uno.wav");
    const panel = reportPanel();
    fireEvent.click(within(panel).getByRole("button", { name: "album.listen.mix" }));
    await waitFor(() =>
      expect(within(panel).getByRole("button", { name: "album.listen.mix" }).getAttribute("aria-pressed")).toBe("true"),
    );
    const seek = vi.spyOn(HTMLMediaElement.prototype, "currentTime", "get").mockReturnValue(42);
    const set = vi.spyOn(HTMLMediaElement.prototype, "currentTime", "set");

    fireEvent.click(within(panel).getByRole("button", { name: "album.listen.master" }));

    await waitFor(() => expect(set).toHaveBeenCalledWith(42));
    seek.mockRestore();
  });
});

describe("AlbumMastering partial master (L8)", () => {
  it("mastering part of the album sends the album's own LRA median", async () => {
    await measuredAlbum();
    api.processProjectAlbum.mockResolvedValue(mastered(["a-2"]));

    fireEvent.click(screen.getByRole("button", { name: "album.masterGroup:1" }));
    await screen.findByText("album.doneTitle");

    expect(api.processProjectAlbum).toHaveBeenCalledWith("p-album", {
      assetIds: ["a-2"],
      targetLufsDb: -14,
      lraMedianLu: 7.5,
    });
  });
});
