import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/voice/speak", () => ({ speak: vi.fn(), stopSpeaking: vi.fn() }));
// The route gates transcription to admins (role gating S2) before it reads the
// body. This file exercises the off switch and the request validation, so the
// caller is an admin here and the admin gate is not under test.
vi.mock("@/lib/access/requireAdmin", () => ({ requireAdmin: async () => null }));
vi.mock("@/lib/voice/useVoiceInput", () => ({
  useVoiceInput: () => ({
    supported: true,
    listening: false,
    transcribing: false,
    error: null,
    toggle: vi.fn(),
    cancel: vi.fn(),
  }),
}));

import ChatPanel from "@/presentation/components/chat/ChatPanel";
import { POST } from "@/app/voz/escuchar/route";

import { isDictationEnabled } from "./dictation";

const FLAG = "NEXT_PUBLIC_VOICE_DICTATION";

// jsdom does not implement scrolling; the chat scrolls to the last turn.
Element.prototype.scrollTo = () => {};

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

function clipRequest(): Request {
  const form = new FormData();
  form.append("audio", new File([new Uint8Array([1, 2, 3])], "clip.webm", { type: "audio/webm" }));
  return new Request("http://localhost/voz/escuchar", { method: "POST", body: form });
}

describe("voice dictation flag (off unless explicitly turned on)", () => {
  it("is off when the variable is absent or anything but 'true'", () => {
    vi.stubEnv(FLAG, "");
    expect(isDictationEnabled()).toBe(false);
    vi.stubEnv(FLAG, "false");
    expect(isDictationEnabled()).toBe(false);
    vi.stubEnv(FLAG, "1");
    expect(isDictationEnabled()).toBe(false);
    vi.stubEnv(FLAG, "true");
    expect(isDictationEnabled()).toBe(true);
  });

  it("the transcription route answers 404 and sends the clip nowhere when off", async () => {
    vi.stubEnv(FLAG, "");
    vi.stubEnv("ELEVENLABS_API_KEY", "key");
    vi.stubEnv("GEMINI_API_KEY", "key");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const res = await POST(clipRequest());
    expect(res.status).toBe(404);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("the transcription route still validates the request when on", async () => {
    vi.stubEnv(FLAG, "true");
    const empty = new Request("http://localhost/voz/escuchar", { method: "POST", body: new FormData() });
    const res = await POST(empty);
    expect(res.status).toBe(400);
  });

  it("the chat hides the microphone when off", () => {
    vi.stubEnv(FLAG, "");
    render(<ChatPanel voiceOutput={false} />);
    expect(screen.queryByRole("button", { name: "Empezar a hablar" })).toBeNull();
    expect(screen.queryByText(/tu voz \(no tu música\)/)).toBeNull();
    expect(screen.getByRole("textbox")).toBeTruthy();
  });

  it("the chat shows the microphone and says the voice leaves the device when on", () => {
    vi.stubEnv(FLAG, "true");
    render(<ChatPanel voiceOutput={false} />);
    expect(screen.getByRole("button", { name: "Empezar a hablar" })).toBeTruthy();
    expect(screen.getByText(/tu voz \(no tu música\) se envía a un servicio externo/)).toBeTruthy();
  });
});
