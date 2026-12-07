/** Bloque 5C B: the owner's blind A/B page. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiError } from "@/adapters/api/client";

vi.mock("@/i18n/useTranslation", () => ({
  useTranslation: () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key} ${JSON.stringify(params)}` : key) }),
}));

const fetchAbBatch = vi.fn();
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  fetchAbBatch: (...args: unknown[]) => fetchAbBatch(...args),
}));

import AbReview from "./AbReview";

const BATCH = {
  batch: "eq-5c",
  expires_in: 900,
  pairs: [
    { pair: "01", title: "Atlanta", lufs: -14, a_url: "https://r2/01_A.flac", b_url: "https://r2/01_B.flac" },
    { pair: "02", title: "Ecos", lufs: -14.2, a_url: "https://r2/02_A.flac", b_url: "https://r2/02_B.flac" },
  ],
};

afterEach(() => {
  cleanup();
  fetchAbBatch.mockReset();
});

describe("AbReview", () => {
  it("shows every pair with an A and a B player and no hint of which is which", async () => {
    fetchAbBatch.mockResolvedValue(BATCH);
    const { container } = render(<AbReview batch="eq-5c" />);

    await waitFor(() => expect(screen.getAllByTestId("ab-pair")).toHaveLength(2));
    expect(fetchAbBatch).toHaveBeenCalledWith("eq-5c");
    const sources = Array.from(container.querySelectorAll("audio")).map((a) => a.getAttribute("src"));
    expect(sources).toEqual(["https://r2/01_A.flac", "https://r2/01_B.flac", "https://r2/02_A.flac", "https://r2/02_B.flac"]);
    expect(container.textContent).not.toMatch(/corrected|current|corregid|actual/i);
  });

  it("plays every side a bench song has (Bloque 6: original, Brik, Moi)", async () => {
    fetchAbBatch.mockResolvedValue({
      batch: "bench-q0",
      expires_in: 900,
      pairs: [
        {
          pair: "01",
          title: "Vintage",
          lufs: -15.2,
          sides: [
            { side: "A", url: "https://r2/01_A.flac" },
            { side: "B", url: "https://r2/01_B.flac" },
            { side: "C", url: "https://r2/01_C.flac" },
          ],
        },
      ],
    });
    const { container } = render(<AbReview batch="bench-q0" />);

    await waitFor(() => expect(screen.getAllByTestId("ab-pair")).toHaveLength(1));
    const sources = Array.from(container.querySelectorAll("audio")).map((a) => a.getAttribute("src"));
    expect(sources).toEqual(["https://r2/01_A.flac", "https://r2/01_B.flac", "https://r2/01_C.flac"]);
    expect(screen.getByText("C")).toBeTruthy();
    expect(container.textContent).not.toMatch(/original|brik|moi/i);
  });

  it("reloads the short-lived links on demand", async () => {
    fetchAbBatch.mockResolvedValue(BATCH);
    render(<AbReview batch="eq-5c" />);
    await waitFor(() => expect(screen.getAllByTestId("ab-pair")).toHaveLength(2));

    fireEvent.click(screen.getByText("abReview.reload"));

    await waitFor(() => expect(fetchAbBatch).toHaveBeenCalledTimes(2));
  });

  it.each([
    [403, "abReview.forbidden"],
    [401, "abReview.signIn"],
    [404, "abReview.notFound"],
    [500, "abReview.error"],
  ])("explains a %s", async (code, message) => {
    fetchAbBatch.mockRejectedValue(new ApiError("x", code, true));
    render(<AbReview batch="eq-5c" />);

    expect(await screen.findByRole("alert")).toHaveProperty("textContent", message);
  });
});
