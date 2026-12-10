import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";
import { withRole } from "@/features/auth/testing/AuthRoleProvider";

describe("useHasFullAccess (role gating S2/S3)", () => {
  it("is true for an admin", () => {
    expect(renderHook(useHasFullAccess, { wrapper: withRole("admin") }).result.current).toBe(true);
  });

  it("is false for a common user", () => {
    expect(renderHook(useHasFullAccess, { wrapper: withRole("user") }).result.current).toBe(false);
  });

  it("is false outside an AuthProvider", () => {
    expect(renderHook(useHasFullAccess).result.current).toBe(false);
  });
});
