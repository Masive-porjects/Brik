/** Bloque 5C E: the beta usage report (container seconds per user and type). */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiError } from "@/adapters/api/client";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key} ${JSON.stringify(params)}` : key) }),
}));

const fetchUsage = vi.fn();
vi.mock("./api", () => ({ fetchUsage: (...args: unknown[]) => fetchUsage(...args) }));

import UsageReport from "./UsageReport";

const REPORT = {
  month: "2026-12",
  rows: [
    { user_id: "u1", kind: "master", jobs: 2, seconds: 15.5, auto_jobs: 1, auto_seconds: 4.5 },
    { user_id: "u1", kind: "stems", jobs: 1, seconds: 40, auto_jobs: 0, auto_seconds: 0 },
    { user_id: "u2", kind: "mix", jobs: 1, seconds: 20, auto_jobs: 0, auto_seconds: 0 },
  ],
  total_seconds: 75.5,
};

afterEach(() => {
  cleanup();
  fetchUsage.mockReset();
});

describe("UsageReport", () => {
  it("shows one row per user and type, with jobs, seconds and the month's total", async () => {
    fetchUsage.mockResolvedValue(REPORT);
    render(<UsageReport initialMonth="2026-12" />);

    const rows = await screen.findAllByTestId("usage-row");
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain("u1");
    expect(rows[0].textContent).toContain("usageReport.kinds.master");
    expect(rows[0].textContent).toContain("15.5");
    // Of which automatic (presets rendered on upload).
    expect(rows[0].querySelector("[data-testid='usage-auto']")?.textContent).toContain("4.5");
    expect(screen.getByTestId("usage-total").textContent).toContain("75.5");
    expect(fetchUsage).toHaveBeenCalledWith("2026-12");
  });

  it("asks for another month when the month changes", async () => {
    fetchUsage.mockResolvedValue({ ...REPORT, rows: [], total_seconds: 0 });
    render(<UsageReport initialMonth="2026-12" />);
    await screen.findByText("usageReport.empty");

    fireEvent.change(screen.getByLabelText("usageReport.month"), { target: { value: "2026-11" } });

    await waitFor(() => expect(fetchUsage).toHaveBeenLastCalledWith("2026-11"));
  });

  it("tells a non-admin the page is not for them", async () => {
    fetchUsage.mockRejectedValue(new ApiError("no", 403));
    render(<UsageReport initialMonth="2026-12" />);

    expect((await screen.findByRole("alert")).textContent).toBe("usageReport.forbidden");
  });
});
