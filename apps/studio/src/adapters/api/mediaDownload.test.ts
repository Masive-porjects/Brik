/**
 * Saving a project's media: a signed storage URL is cross-origin, so the
 * browser ignores the link's `download` attribute and plays the file instead.
 * The download is signed again as an attachment (`/media/download`), which makes
 * the storage answer `Content-Disposition: attachment`.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

const { getMediaUrlMock } = vi.hoisted(() => ({ getMediaUrlMock: vi.fn() }));
vi.mock("@/adapters/api/projects", () => ({ getMediaUrl: getMediaUrlMock }));

import { attachmentHref, saveMedia, saveUrl } from "./mediaDownload";

afterEach(() => {
  getMediaUrlMock.mockReset();
  vi.restoreAllMocks();
});

function spyOnClicks(): { href: string; download: string }[] {
  const clicks: { href: string; download: string }[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push({ href: this.href, download: this.download });
  });
  return clicks;
}

describe("media downloads", () => {
  it("a project media request is signed again as an attachment", async () => {
    getMediaUrlMock.mockResolvedValueOnce({ url: "https://r2.test/vocals?att", expires_in: 900 });

    const href = await attachmentHref({ projectId: "p-1", kind: "stem", stem: "vocals" });

    expect(href).toBe("https://r2.test/vocals?att");
    expect(getMediaUrlMock).toHaveBeenCalledWith("p-1", { kind: "stem", stem: "vocals", download: true });
  });

  it("a guest's media (a backend URL) has no attachment URL to sign", async () => {
    await expect(attachmentHref("http://api.test/stem/vocals")).resolves.toBeNull();
    expect(getMediaUrlMock).not.toHaveBeenCalled();
  });

  it("saveUrl clicks a link carrying the file name and removes it", () => {
    const clicks = spyOnClicks();

    saveUrl("blob:http://localhost/abc", "mix.wav");

    expect(clicks).toEqual([{ href: "blob:http://localhost/abc", download: "mix.wav" }]);
    expect(document.querySelectorAll("a")).toHaveLength(0);
  });

  it("saveMedia saves a project media from its attachment URL, never the playback one", async () => {
    getMediaUrlMock.mockResolvedValueOnce({ url: "https://r2.test/mix?att", expires_in: 900 });
    const clicks = spyOnClicks();

    await saveMedia({ projectId: "p-1", kind: "mix" }, "https://r2.test/mix?play", "mix.wav");

    expect(clicks).toEqual([{ href: "https://r2.test/mix?att", download: "mix.wav" }]);
  });

  it("saveMedia saves a guest's media from the playable (same-origin blob) URL", async () => {
    const clicks = spyOnClicks();

    await saveMedia("http://api.test/mix", "blob:http://localhost/mix", "mix.wav");

    expect(clicks).toEqual([{ href: "blob:http://localhost/mix", download: "mix.wav" }]);
  });
});
