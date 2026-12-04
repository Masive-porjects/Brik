/**
 * `errors.analysisTimeout` exists in both locales (Bloque 3A U5: it was missing
 * from both, so users saw the hardcoded Spanish fallback even in English), and
 * the `errors` section of es.json and en.json define the same keys.
 *
 * Other `errors.*` keys the code asks for with a fallback but neither locale
 * defines are tracked in docs/recovery/backlog.md (B3A U5).
 */
import { describe, expect, it } from "vitest";

import en from "@/i18n/locales/en.json";
import es from "@/i18n/locales/es.json";

const esErrors = es.errors as Record<string, string>;
const enErrors = en.errors as Record<string, string>;

describe("errors.analysisTimeout", () => {
  it("is translated in both locales", () => {
    expect(esErrors.analysisTimeout).toBe(
      "El análisis del audio tardó demasiado. Vuelve a subir el track.",
    );
    expect(enErrors.analysisTimeout).toBe(
      "Audio analysis took too long. Upload the track again.",
    );
  });

  it("es and en define the same errors.* keys", () => {
    expect(Object.keys(esErrors).sort()).toEqual(Object.keys(enErrors).sort());
  });
});
