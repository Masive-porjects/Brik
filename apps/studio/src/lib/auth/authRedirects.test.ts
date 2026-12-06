// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  LINK_INVALID_ERROR,
  emailConfirmRedirect,
  isStaleLinkError,
  passwordResetRedirect,
  safeNextPath,
} from "./authRedirects";

const ORIGIN = "https://wave-ia-studio-git-x-waveiamusic-3974.vercel.app";

afterEach(() => vi.unstubAllGlobals());

describe("safeNextPath", () => {
  it.each([
    ["/projects/1", "/projects/1"],
    [null, "/"],
    ["//evil.example.com", "/"],
    ["https://evil.example.com", "/"],
    ["projects", "/"],
    ["/\\evil.example.com", "/"],
    ["/ok\\path", "/"],
  ])("maps %s to %s", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });
});

describe("email link redirects", () => {
  it("points the signup confirmation at /auth/confirm on the current origin", () => {
    vi.stubGlobal("window", { location: { origin: ORIGIN } });

    expect(emailConfirmRedirect("/projects")).toBe(`${ORIGIN}/auth/confirm?next=%2Fprojects`);
  });

  it("points the password reset at /auth/confirm with next=/reset-password", () => {
    vi.stubGlobal("window", { location: { origin: ORIGIN } });

    expect(passwordResetRedirect()).toBe(`${ORIGIN}/auth/confirm?next=%2Freset-password`);
  });
});

describe("isStaleLinkError", () => {
  it.each([
    "otp_expired",
    "flow_state_not_found",
    "flow_state_expired",
    "bad_code_verifier",
    "PKCE code verifier not found in storage. This can happen if the auth flow was initiated in a different browser or device, or if the storage was cleared.",
    "Email link is invalid or has expired",
    LINK_INVALID_ERROR,
  ])("recognises %s", (value) => {
    expect(isStaleLinkError(value)).toBe(true);
  });

  it.each(["account_exists_with_different_provider", "provider_email_needs_verification", "access_denied"])(
    "leaves %s alone",
    (value) => {
      expect(isStaleLinkError(value)).toBe(false);
    },
  );
});
