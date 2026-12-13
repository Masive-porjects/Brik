/**
 * Owner, 2026-12-12: "desde la vista previa de cargar audio también exista una
 * opción de cargar álbum y nos lleve al módulo de cargar álbum".
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));
vi.mock("@/presentation/components/DropZone", () => ({ default: () => <div data-testid="dropzone" /> }));
vi.mock("@/presentation/components/BigGhostWithNotes", () => ({ default: () => null }));

import UploadView from "./UploadView";

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
});
afterEach(cleanup);

const props = { onFileSelected: vi.fn(), onError: vi.fn(), loading: false, uploadBurst: 0 };

describe("UploadView album entry", () => {
  it("links to the album module when given its route", () => {
    render(<UploadView {...props} albumHref="/album" />);

    const link = screen.getByRole("link", { name: /upload\.loadAlbum/ });
    expect(link.getAttribute("href")).toBe("/album");
  });

  it("shows no album entry without a route", () => {
    render(<UploadView {...props} />);

    expect(screen.queryByRole("link", { name: /upload\.loadAlbum/ })).toBeNull();
  });
});
