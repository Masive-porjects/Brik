/**
 * Mobile shell T5 (S6, gated by S1): the mix flow actions (Masterizar,
 * Cancelar mezcla, download) stack in one full-width column of 44px targets
 * on mobile. With the shell off they keep the wrapping row as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const shell = vi.hoisted(() => ({ on: false }));
vi.mock("@/shared/hooks/useMobileShell", () => ({ useMobileShell: () => shell.on }));
vi.mock("@/i18n", () => ({
  useTranslation: () => ({ locale: "es", t: (key: string) => key }),
}));

import MixActionBar from "./MixActionBar";

beforeEach(() => {
  shell.on = false;
});
afterEach(cleanup);

const bar = (props: Partial<{ hasMixed: boolean; mixing: boolean }> = {}) => {
  const onMasterize = vi.fn();
  const onCancel = vi.fn();
  render(
    <MixActionBar
      hasMixed={props.hasMixed ?? true}
      mixing={props.mixing ?? false}
      onMasterize={onMasterize}
      onCancel={onCancel}
      download={<a href="/mix.wav">mezcla.downloadWav</a>}
    />,
  );
  return {
    onMasterize,
    onCancel,
    masterize: screen.getByRole("button", { name: /mezcla.masterizeLabel/ }),
    cancel: screen.getByRole("button", { name: /mezcla.cancelMixLabel/ }),
    actions: screen.getByTestId("mix-actions"),
  };
};

const classes = (el: Element) => el.className.split(/\s+/);

describe("MixActionBar with the mobile shell off", () => {
  it("keeps the wrapping row of compact buttons, as before", () => {
    const { actions, masterize, cancel } = bar();
    expect(classes(actions)).toEqual(expect.arrayContaining(["flex", "flex-wrap", "items-center", "gap-2"]));
    expect(classes(actions)).not.toContain("flex-col");
    for (const button of [masterize, cancel]) {
      expect(classes(button)).toEqual(expect.arrayContaining(["px-3.5", "py-2"]));
      expect(classes(button)).not.toContain("w-full");
    }
  });

  it("masterizes when mixed and cancels while mixing", () => {
    const done = bar();
    fireEvent.click(done.masterize);
    expect(done.onMasterize).toHaveBeenCalledOnce();
    expect((done.cancel as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    const running = bar({ hasMixed: false, mixing: true });
    expect((running.masterize as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(running.cancel);
    expect(running.onCancel).toHaveBeenCalledOnce();
  });
});

describe("MixActionBar with the mobile shell on", () => {
  beforeEach(() => {
    shell.on = true;
  });

  it("stacks the actions in one full-width column", () => {
    const { actions } = bar();
    expect(classes(actions)).toEqual(expect.arrayContaining(["flex", "flex-col", "w-full"]));
    expect(classes(actions)).not.toContain("flex-wrap");
    expect(classes(actions.parentElement as Element)).toContain("flex-col");
  });

  it("gives every action a full-width 44px target, in flow", () => {
    const { masterize, cancel } = bar();
    for (const button of [masterize, cancel]) {
      expect(classes(button)).toEqual(expect.arrayContaining(["w-full", "min-h-11", "justify-center"]));
      expect(classes(button)).not.toContain("absolute");
      expect(classes(button)).not.toContain("fixed");
    }
    expect(screen.getByText("mezcla.downloadWav")).toBeTruthy();
  });

  it("keeps the same handlers and states", () => {
    const { masterize, cancel, onMasterize } = bar();
    fireEvent.click(masterize);
    expect(onMasterize).toHaveBeenCalledOnce();
    expect((cancel as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("MixActionBar status hint (QA-02)", () => {
  it("does not announce a generated mix before there is one", () => {
    bar({ hasMixed: false });
    expect(screen.queryByText("mezcla.generatedHint")).toBeNull();
    expect(screen.getByText("mezcla.readyHint")).toBeTruthy();
  });

  it("announces the generated mix once it exists (previous text)", () => {
    bar({ hasMixed: true });
    expect(screen.getByText("mezcla.generatedHint")).toBeTruthy();
    expect(screen.queryByText("mezcla.readyHint")).toBeNull();
  });

  it("shows the same hint with the mobile shell on", () => {
    shell.on = true;
    bar({ hasMixed: false });
    expect(screen.getByText("mezcla.readyHint")).toBeTruthy();
  });
});

describe("MixActionBar status hint while mixing (QA-02)", () => {
  it("shows neither hint while the first mix runs", () => {
    bar({ hasMixed: false, mixing: true });
    expect(screen.queryByText("mezcla.readyHint")).toBeNull();
    expect(screen.queryByText("mezcla.generatedHint")).toBeNull();
  });
});
