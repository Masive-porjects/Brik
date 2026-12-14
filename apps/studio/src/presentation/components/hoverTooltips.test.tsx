/**
 * Mobile shell T4 (S5): dock labels and preset tooltips appear on hover only
 * where the device can hover with a fine pointer. On touch they no longer
 * stick after a tap. With tooltips allowed, both behave as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Sliders } from "lucide-react";

const hover = vi.hoisted(() => ({ on: true }));
vi.mock("@/shared/hooks/useHoverTooltips", () => ({ useHoverTooltips: () => hover.on }));

import DockItem from "./dock/DockItem";
import PresetTooltip from "./PresetTooltip";

const HOVER_REVEAL = ["group-hover:opacity-100", "group-hover:scale-100", "group-focus-within:opacity-100"];

beforeEach(() => {
  hover.on = true;
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const dockLabel = (props: { active?: boolean; revealLabels?: boolean } = {}) => {
  render(<DockItem icon={Sliders} label="Splitter" active={false} onSelect={vi.fn()} {...props} />);
  return screen.getByText("Splitter");
};

const hoverPreset = () => {
  vi.useFakeTimers();
  render(<PresetTooltip text="Cadena equilibrada" color="#627e84" />);
  const info = screen.queryByRole("button", { name: "Más información sobre este preset" });
  if (info) {
    fireEvent.mouseEnter(info);
    act(() => vi.advanceTimersByTime(400));
  }
  return info;
};

describe("hover tooltips allowed (desktop, or flag off)", () => {
  it("dock label reveals on hover and focus, as before", () => {
    const label = dockLabel();
    for (const cls of HOVER_REVEAL) expect(label.className).toContain(cls);
    expect(label.className).toContain("opacity-0");
  });

  it("preset tooltip shows on hover, as before", () => {
    expect(hoverPreset()).toBeTruthy();
    expect(screen.getByText("Cadena equilibrada")).toBeTruthy();
  });
});

describe("hover tooltips off (mobile shell on a touch screen)", () => {
  beforeEach(() => {
    hover.on = false;
  });

  it("dock label never reveals on hover or focus", () => {
    const label = dockLabel();
    for (const cls of HOVER_REVEAL) expect(label.className).not.toContain(cls);
    expect(label.className).toContain("opacity-0");
  });

  it("active dock label stays visible", () => {
    const label = dockLabel({ active: true });
    expect(label.className).toContain("opacity-100");
    expect(label.className).not.toContain("opacity-0");
  });

  it("preset tooltip and its info icon do not render", () => {
    expect(hoverPreset()).toBeNull();
    expect(screen.queryByText("Cadena equilibrada")).toBeNull();
  });
});
