import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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
});
