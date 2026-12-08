/** Bloque 6 Q1: the stems panel with four or six stems. */
import { describe, expect, it } from "vitest";
import { panelStems, STEMS } from "./stemCatalog";

describe("panelStems", () => {
  it("shows the four stems when the separation had four", () => {
    expect(panelStems(undefined).map((s) => s.name)).toEqual(["vocals", "drums", "bass", "other"]);
    expect(panelStems([]).map((s) => s.name)).toEqual(STEMS.map((s) => s.name));
  });

  it("replaces Otros with guitar, piano and the rest when there are six", () => {
    const rows = panelStems(["guitar", "piano", "rest"]);
    expect(rows.map((s) => s.name)).toEqual(["vocals", "drums", "bass", "guitar", "piano", "rest"]);
    // Never "other" next to its own parts: it would sound twice.
    expect(rows.some((s) => s.name === "other")).toBe(false);
  });

  it("keeps the four when an instrument is missing", () => {
    expect(panelStems(["guitar"]).map((s) => s.name)).toEqual(["vocals", "drums", "bass", "other"]);
  });

  it("names them in Spanish as the brief asks", () => {
    const labels = Object.fromEntries(panelStems(["guitar", "piano", "rest"]).map((s) => [s.name, s.label]));
    expect(labels).toEqual({
      vocals: "Voz",
      drums: "Batería",
      bass: "Bajo",
      guitar: "Guitarra",
      piano: "Piano",
      rest: "Otros (sintes, teclados, efectos)",
    });
    expect(STEMS.find((s) => s.name === "other")?.label).toBe("Otros");
  });
});
