/**
 * The stereo field panel and the auth footer speak the user's language:
 * their labels come from the locale files, none is hardcoded.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import en from "@/i18n/locales/en.json";

function lookup(key: string): string {
  const value = key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], en);
  return typeof value === "string" ? value : key;
}

vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "en", t: (key: string) => lookup(key) }),
}));

vi.mock("@/adapters/api/useSignedMediaUrl", () => ({
  useSignedMediaUrl: () => ({ src: null }),
}));

vi.mock("@/application/hooks/useStereoField", () => ({
  useStereoField: () => ({
    active: false,
    ready: true,
    error: null,
    correlation: 0.5,
    width: 0.4,
    levelL: 0,
    levelR: 0,
    lData: null,
    rData: null,
    start: vi.fn(),
    stop: vi.fn(),
  }),
}));

import StereoField from "./StereoField";
import AuthFooterTagline from "@/features/auth/components/AuthFooterTagline";

afterEach(cleanup);

describe("StereoField i18n", () => {
  it("shows the title, the analyze button and the start label in English", () => {
    render(<StereoField audioUrl="https://example.test/master.wav" />);

    expect(screen.getByText("Stereo field")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Analyze" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Start stereo analysis" })).toBeTruthy();
    expect(screen.queryByText(/Campo Estéreo|Analizar/)).toBeNull();
  });
});

describe("AuthFooterTagline i18n", () => {
  it("renders the tagline from the locale file", () => {
    render(<AuthFooterTagline />);

    expect(screen.getByText("Next-Gen Audio Engine")).toBeTruthy();
  });
});
