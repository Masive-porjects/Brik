/**
 * /voz is the AI voice agent: a common user gets a "not available" notice
 * instead of the flow (role gating S2); an admin keeps the upload step.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { AuthRoleProvider } from "@/features/auth/testing/AuthRoleProvider";

vi.mock("@/i18n/useTranslation", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock("@/presentation/components/DropZone", () => ({
  default: () => <div data-testid="dropzone" />,
}));
vi.mock("@/presentation/components/chat/ChatPanel", () => ({
  default: () => <div data-testid="chat" />,
  NEUTRAL_PROFILE: {},
}));
vi.mock("@/lib/voice/speak", () => ({ speak: vi.fn() }));

import VozPage from "./page";

afterEach(cleanup);

describe("/voz by role", () => {
  it("a common user sees the admin-only notice and no upload step", () => {
    render(
      <AuthRoleProvider role="user">
        <VozPage />
      </AuthRoleProvider>
    );

    expect(screen.getByText("access.voiceAdminOnlyTitle")).toBeTruthy();
    expect(screen.queryByTestId("dropzone")).toBeNull();
  });

  it("an admin gets the upload step", () => {
    render(
      <AuthRoleProvider role="admin">
        <VozPage />
      </AuthRoleProvider>
    );

    expect(screen.getByTestId("dropzone")).toBeTruthy();
    expect(screen.queryByText("access.voiceAdminOnlyTitle")).toBeNull();
  });
});
