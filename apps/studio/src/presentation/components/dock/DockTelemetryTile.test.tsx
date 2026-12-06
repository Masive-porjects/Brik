/**
 * Bloque 4B U2: the dock's LUFS tile showed the master's loudness, or the
 * original's when there was no master, with nothing saying which.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (_key: string, fallback?: string) => fallback ?? _key }),
}));
vi.mock("./MotorTileImpl", () => ({ default: () => null }));

import { LufsTile, lufsReading } from "./DockTelemetryTile";

afterEach(cleanup);

describe("LufsTile", () => {
  it("says the loudness is the master's when a master exists", () => {
    render(<LufsTile reading={lufsReading({ master_result: { integrated_lufs: -12 }, analysis: { integrated_lufs: -13.9 } })} />);
    expect(screen.getByText("LUFS master")).toBeTruthy();
    expect(screen.getByText("-12.0")).toBeTruthy();
  });

  it("says the loudness is the original's before any master", () => {
    render(<LufsTile reading={lufsReading({ master_result: null, analysis: { integrated_lufs: -13.9 } })} />);
    expect(screen.getByText("LUFS original")).toBeTruthy();
    expect(screen.getByText("-13.9")).toBeTruthy();
  });

  it("shows a dash with no audio", () => {
    render(<LufsTile reading={lufsReading(null)} />);
    expect(screen.getByText("LUFS")).toBeTruthy();
    expect(screen.getByText("—")).toBeTruthy();
  });
});
