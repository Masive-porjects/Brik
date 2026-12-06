import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import es from "@/i18n/locales/es.json";

vi.mock("@/i18n/useTranslation", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

import { DiscardMastersButton } from "./DiscardMastersButton";

describe("DiscardMastersButton (IA6)", () => {
  afterEach(() => cleanup());

  it("asks before discarding, and only then calls the reset", () => {
    const onConfirm = vi.fn();
    render(<DiscardMastersButton onConfirm={onConfirm} />);

    fireEvent.click(screen.getByText("mastering.discardMasters"));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeTruthy();

    fireEvent.click(screen.getByText("mastering.discardConfirm"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("cancelling discards nothing", () => {
    const onConfirm = vi.fn();
    render(<DiscardMastersButton onConfirm={onConfirm} />);

    fireEvent.click(screen.getByText("mastering.discardMasters"));
    fireEvent.click(screen.getByText("mastering.discardCancel"));

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("the confirmation says what goes and what stays", () => {
    const body = es.mastering.discardConfirmBody;
    expect(body).toMatch(/masters de todos los presets/);
    expect(body).toMatch(/original/);
    expect(body).toMatch(/stems/);
    expect(body).toMatch(/no se borran/);
  });

  it("5C A4: opening moves focus into the dialog, on the safe choice", async () => {
    render(<DiscardMastersButton onConfirm={vi.fn()} />);

    fireEvent.click(screen.getByText("mastering.discardMasters"));

    await waitFor(() => expect(document.activeElement).toBe(screen.getByText("mastering.discardCancel")));
  });

  it("5C A4: Escape closes it, discards nothing and returns focus to the button", async () => {
    const onConfirm = vi.fn();
    render(<DiscardMastersButton onConfirm={onConfirm} />);
    const trigger = screen.getByText("mastering.discardMasters");

    fireEvent.click(trigger);
    fireEvent.keyDown(screen.getByRole("alertdialog"), { key: "Escape" });

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onConfirm).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(trigger.closest("button"));
  });
});
