/**
 * Bloque 4B U4 (375 / 768 px sweep): the report pill and the delivery button
 * sat under the module dock, which takes two rows on phones and the full
 * width on tablets. Below md they sit above the dock and the "back to the
 * main flow" button; from md up, above the one-row dock.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string, fallback?: string) => fallback ?? key }),
}));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string, fallback?: string) => fallback ?? key }),
}));
vi.mock("@/components/MasteringReportCard", () => ({ default: () => null }));

import FloatingReportCard from "./FloatingReportCard";
import FloatingDeliveryPanel from "./FloatingDeliveryPanel";

afterEach(cleanup);

const classes = (el: Element | null) => (el?.getAttribute("class") ?? "").split(/\s+/);

describe("floating studio controls clear the dock", () => {
  it("report pill (Bloque 5B R2): in the page flow, never a fixed overlay", () => {
    render(<FloatingReportCard report={{ lufs_i: -11, true_peak_dbtp: -1, output_sr: 44100, output_bit_depth: 24 } as never} mode="master" platform={null} />);
    const pill = classes(screen.getByRole("button", { name: "report.showFullReport" }));
    expect(pill).not.toContain("fixed");
    expect(pill).not.toContain("absolute");
    expect(pill).toContain("max-w-full");
  });

  it("delivery button: above the dock", () => {
    render(<FloatingDeliveryPanel params={{} as never} onChange={vi.fn()} />);
    const fab = screen.getByRole("button", { name: "Entrega" }).closest("div.fixed");
    expect(classes(fab)).toEqual(expect.arrayContaining(["bottom-48", "md:bottom-28"]));
  });
});
