/**
 * P0 "Continuar al Estudio en Modo Manual me devuelve a /upload": opening the
 * studio of a freshly uploaded project (no stems, no mix) threw React #185
 * (maximum update depth) and asked for stem media that does not exist (409).
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { StudioBackend } from "@/features/mastering/studioBackend";
import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

const LABELS: Record<string, string> = {
  "productor.stemsNotSeparated": "Esta pista aún no está separada en stems.",
  "productor.separateStems": "Separar stems",
};
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ t: (key: string) => LABELS[key] ?? key }),
}));

const mediaRequests: unknown[] = [];
vi.mock("@/adapters/api/useMediaSrc", () => ({
  useMediaSrc: (locator: unknown) => {
    if (locator) mediaRequests.push(locator);
    return { src: null, loading: false, error: null, onError: () => undefined, audioRef: () => undefined };
  },
}));
vi.mock("wavesurfer.js", () => ({ default: { create: vi.fn() } }));
vi.mock("@/lib/api", () => ({ downloadStem: vi.fn() }));
vi.mock("@/adapters/api/mediaDownload", () => ({ attachmentHref: vi.fn() }));

import AgentStemStack from "./AgentStemStack";
import { attachmentHref } from "@/adapters/api/mediaDownload";
import { useAudioPlayerStore } from "@/features/audio/store/audioPlayerStore";

function fakeStudio(stems: string[]): StudioBackend {
  return {
    target: { mode: "project", projectId: "p-1" },
    storeKey: "project:p-1",
    stems: vi.fn(async () => stems),
    publishStems: vi.fn(async () => undefined),
    stemMedia: vi.fn((stem: string) => ({ projectId: "p-1", kind: "stem", stem })),
    media: vi.fn(),
    playableUrl: vi.fn(),
  } as unknown as StudioBackend;
}

afterEach(cleanup);
beforeEach(() => {
  mediaRequests.length = 0;
});

describe("AgentStemStack on a project without stems", () => {
  it("renders without an update loop and asks for no stem media", async () => {
    const studio = fakeStudio([]);
    const onSeparate = vi.fn();

    render(<AgentStemStack studio={studio} onSeparate={onSeparate} />);

    await screen.findByText(LABELS["productor.stemsNotSeparated"]);
    expect(studio.stemMedia).not.toHaveBeenCalled();
    expect(mediaRequests).toEqual([]);
    expect(screen.queryByLabelText("productor.playMix")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: LABELS["productor.separateStems"] }));
    expect(onSeparate).toHaveBeenCalledTimes(1);
  });

  it("renders nothing when the caller offers no way to separate", async () => {
    const studio = fakeStudio([]);

    const { container } = render(<AgentStemStack studio={studio} />);

    await waitFor(() => expect(studio.stems).toHaveBeenCalled());
    await waitFor(() => expect(container.textContent).toBe(""));
    expect(mediaRequests).toEqual([]);
  });
});

describe("AgentStemStack while the manifest loads", () => {
  // Bloque 4B U3: it rendered nothing until the manifest answered, then the
  // "not separated" card appeared and pushed the centred Player up (CLS).
  it("reserves the card's space, hidden, until the manifest answers", async () => {
    let answer: (names: string[]) => void = () => undefined;
    const studio = fakeStudio([]);
    (studio.stems as ReturnType<typeof vi.fn>).mockImplementation(
      () => new Promise<string[]>((resolve) => { answer = resolve; }),
    );

    render(<AgentStemStack studio={studio} onSeparate={vi.fn()} />);

    const placeholder = screen.getByTestId("stem-stack-placeholder");
    expect(placeholder.getAttribute("aria-hidden")).toBe("true");
    expect(placeholder.className).toMatch(/(^| )invisible( |$)/);
    expect(screen.queryByRole("button", { name: LABELS["productor.separateStems"] })).toBeNull();

    answer([]);
    await screen.findByRole("button", { name: LABELS["productor.separateStems"] });
    expect(screen.queryByTestId("stem-stack-placeholder")).toBeNull();
  });
});

describe("AgentStemStack on a project with stems", () => {
  it("only asks for the stems the manifest lists", async () => {
    const studio = fakeStudio(["vocals", "drums"]);

    render(<AgentStemStack studio={studio} />);

    await waitFor(() => expect(mediaRequests.length).toBeGreaterThan(0));
    const asked = new Set((mediaRequests as { stem: string }[]).map((m) => m.stem));
    expect([...asked].every((stem) => ["vocals", "drums"].includes(stem))).toBe(true);
    expect(screen.queryByText(LABELS["productor.stemsNotSeparated"])).toBeNull();
  });
});

describe("AgentStemStack stem downloads by role (role gating S3)", () => {
  it("a common user can play the stems and sees each download locked, with a premium note on click", async () => {
    vi.mocked(attachmentHref).mockClear();
    render(
      <AuthRoleProvider role="user">
        <AgentStemStack studio={fakeStudio(["vocals", "drums"])} />
      </AuthRoleProvider>
    );

    await waitFor(() => expect(screen.getAllByLabelText("productor.stemPlay").length).toBe(2));
    const locked = screen.getAllByLabelText("productor.downloadStem");
    expect(locked).toHaveLength(2);
    expect(locked.every((el) => el.getAttribute("aria-disabled") === "true")).toBe(true);
    fireEvent.click(locked[0]);
    expect(attachmentHref).not.toHaveBeenCalled();
    expect(screen.getByText("access.premiumOnly")).toBeTruthy();
  });

  it("an admin gets a download button per stem", async () => {
    render(
      <AuthRoleProvider role="admin">
        <AgentStemStack studio={fakeStudio(["vocals", "drums"])} />
      </AuthRoleProvider>
    );

    await waitFor(() => expect(screen.getAllByLabelText("productor.downloadStem")).toHaveLength(2));
  });

  it("downloading a stem saves the file without loading it into the global player", async () => {
    const studio = fakeStudio(["vocals"]);
    (studio.playableUrl as ReturnType<typeof vi.fn>).mockResolvedValue("https://r2.test/vocals.wav");
    vi.mocked(attachmentHref).mockResolvedValue("https://r2.test/vocals.wav?attachment");
    const clicked: string[] = [];
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        clicked.push(this.href);
      });
    useAudioPlayerStore.setState({ src: null });

    render(
      <AuthRoleProvider role="admin">
        <AgentStemStack studio={studio} />
      </AuthRoleProvider>
    );
    fireEvent.click(await screen.findByLabelText("productor.downloadStem"));

    await waitFor(() => expect(clicked).toEqual(["https://r2.test/vocals.wav?attachment"]));
    expect(useAudioPlayerStore.getState().src).toBeNull();
    click.mockRestore();
  });
});
