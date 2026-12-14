/**
 * QA-01: the eight desktop preset cards must be reachable and usable from
 * the keyboard (Tab focus, Enter/Space to apply) and expose their selected
 * state, while a mouse click keeps working as before.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/i18n", () => ({
  useTranslation: () => ({
    locale: "es",
    t: (key: string, fallback?: string) => fallback ?? key,
  }),
}));

import ModulePanel, { PRESETS } from "./ModulePanel";

afterEach(cleanup);

const panel = (props: { disabled?: boolean; activePresetId?: string | null } = {}) => {
  const onPresetSelect = vi.fn();
  render(
    <ModulePanel
      params={PRESETS[0].params}
      onChange={vi.fn()}
      onPresetSelect={onPresetSelect}
      disabled={props.disabled}
      activePresetId={props.activePresetId ?? null}
    />,
  );
  return { onPresetSelect };
};

const card = (title: string) => screen.getByRole("button", { name: new RegExp(`^${title}`) });

describe("ModulePanel preset cards — keyboard access (QA-01)", () => {
  it("exposes each of the eight presets as a focusable button", () => {
    panel();
    for (const preset of PRESETS) {
      const el = card(preset.title);
      expect(el.tabIndex).toBe(0);
    }
  });

  it("applies the preset with Enter and with Space", () => {
    const { onPresetSelect } = panel();
    const first = PRESETS[0];
    const second = PRESETS[1];

    fireEvent.keyDown(card(first.title), { key: "Enter" });
    expect(onPresetSelect).toHaveBeenLastCalledWith(first.params, first.id);

    fireEvent.keyDown(card(second.title), { key: " " });
    expect(onPresetSelect).toHaveBeenLastCalledWith(second.params, second.id);
    expect(onPresetSelect).toHaveBeenCalledTimes(2);
  });

  it("exposes the selected state with aria-pressed", () => {
    panel({ activePresetId: PRESETS[2].id });
    expect(card(PRESETS[2].title).getAttribute("aria-pressed")).toBe("true");
    expect(card(PRESETS[0].title).getAttribute("aria-pressed")).toBe("false");
  });

  it("does nothing from the keyboard when disabled", () => {
    const { onPresetSelect } = panel({ disabled: true });
    const el = card(PRESETS[0].title);
    expect(el.getAttribute("aria-disabled")).toBe("true");
    fireEvent.keyDown(el, { key: "Enter" });
    expect(onPresetSelect).not.toHaveBeenCalled();
  });

  it("keeps the mouse click working (previous behavior)", () => {
    const { onPresetSelect } = panel();
    fireEvent.click(card(PRESETS[3].title));
    expect(onPresetSelect).toHaveBeenCalledWith(PRESETS[3].params, PRESETS[3].id);
  });
});
