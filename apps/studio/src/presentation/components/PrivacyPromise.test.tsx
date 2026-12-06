/** Bloque 5C D: the privacy promise on the landing and next to the upload. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import es from "@/i18n/locales/es.json";
import en from "@/i18n/locales/en.json";

const t = (key: string) => key;
vi.mock("@/i18n/useTranslation", () => ({ useTranslation: () => ({ locale: "es", t }) }));
vi.mock("@/i18n", () => ({ useTranslation: () => ({ locale: "es", t }) }));
vi.mock("@/presentation/components/BigGhostWithNotes", () => ({ default: () => null }));

class NoopObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal("IntersectionObserver", NoopObserver);

import LandingHero from "./landing/LandingHero";
import DropZone from "./DropZone";

afterEach(cleanup);

describe("privacy promise", () => {
  it("says it word for word, in both languages", () => {
    expect((es as { privacy: { noTraining: string } }).privacy.noTraining).toBe(
      "Tu música es tuya. Nunca la usamos para entrenar ninguna IA.",
    );
    expect((en as { privacy: { noTraining: string } }).privacy.noTraining).toBe(
      "Your music is yours. We never use it to train any AI.",
    );
  });

  it("is on the landing", () => {
    render(<LandingHero />);
    expect(screen.getByTestId("privacy-promise").textContent).toContain("privacy.noTraining");
  });

  it("is next to the upload", () => {
    render(<DropZone onFileSelected={vi.fn()} />);
    expect(screen.getByTestId("privacy-promise")).toBeTruthy();
  });
});
