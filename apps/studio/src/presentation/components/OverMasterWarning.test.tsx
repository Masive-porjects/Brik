/**
 * The "already mastered" warning speaks the user's language (Bloque 4B U6):
 * every visible text and label comes from es.json / en.json.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import es from "@/i18n/locales/es.json";
import en from "@/i18n/locales/en.json";

const locale = vi.hoisted(() => ({ current: "es" as "es" | "en" }));

function lookup(dict: unknown, path: string): string | undefined {
  const value = path.split(".").reduce<unknown>(
    (node, key) => (node && typeof node === "object" ? (node as Record<string, unknown>)[key] : undefined),
    dict,
  );
  return typeof value === "string" ? value : undefined;
}

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({
    locale: locale.current,
    t: (key: string, params?: Record<string, string | number> | string) => {
      const base = lookup(locale.current === "es" ? es : en, key) ?? key;
      if (!params || typeof params === "string") return base;
      return Object.entries(params).reduce((acc, [k, v]) => acc.replaceAll(`{${k}}`, String(v)), base);
    },
  }),
}));

import OverMasterWarning from "./OverMasterWarning";

afterEach(cleanup);

function show() {
  render(<OverMasterWarning open confidence={0.8} onConfirm={vi.fn()} onCancel={vi.fn()} />);
}

describe("OverMasterWarning i18n", () => {
  it("renders in Spanish", () => {
    locale.current = "es";
    show();
    expect(screen.getByText("Este audio ya cuenta con mastering")).toBeTruthy();
    expect(screen.getByText("80% de confianza en la detección")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Procesar de todas formas" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancelar" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cerrar" })).toBeTruthy();
  });

  it("renders in English with no Spanish left", () => {
    locale.current = "en";
    show();
    expect(screen.getByText("This audio is already mastered")).toBeTruthy();
    expect(screen.getByText("80% detection confidence")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Process anyway" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Close" })).toBeTruthy();
    expect(screen.getByLabelText("Over-mastering warning")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/mastering\b.*cuenta|confianza|sobremasterización|Cancelar|todas formas|decides/);
  });
});
