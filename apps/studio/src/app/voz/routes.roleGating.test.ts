// @vitest-environment node
/**
 * The /voz/* route handlers call paid AI providers (Gemini, ElevenLabs), so
 * they answer only an authenticated admin (role gating S2). The check runs on
 * the server: the Supabase session from the request cookies plus the
 * `is_admin` RPC; nothing the client sends can open it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const supa = vi.hoisted(() => ({
  user: null as { id: string } | null,
  isAdmin: false,
  rpc: vi.fn(),
}));

vi.mock("@/lib/supabase/server", () => ({
  createClient: async () => ({
    auth: { getUser: async () => ({ data: { user: supa.user }, error: null }) },
    rpc: supa.rpc,
  }),
}));
vi.mock("@midimastering/agent", () => ({
  IntentParseError: class extends Error {},
  NEUTRAL_PROFILE: {},
  interpretIntent: vi.fn(async () => ({ reply: "ok" })),
}));

import { POST as chat } from "./chat/route";
import { POST as escuchar } from "./escuchar/route";
import { POST as speak } from "./speak/route";

const ORIGIN = "https://waveia.test";

function chatRequest(): Request {
  return new Request(`${ORIGIN}/voz/chat`, {
    method: "POST",
    body: JSON.stringify({ messages: [{ role: "user", content: "más cálida" }] }),
  });
}

function speakRequest(): Request {
  return new Request(`${ORIGIN}/voz/speak`, {
    method: "POST",
    body: JSON.stringify({ text: "hola" }),
  });
}

function escucharRequest(): Request {
  // No audio field: past the gate this is a 400, never a provider call.
  return new Request(`${ORIGIN}/voz/escuchar`, { method: "POST", body: new FormData() });
}

const routes: Array<[string, () => Promise<Response>]> = [
  ["/voz/chat", () => chat(chatRequest())],
  ["/voz/escuchar", () => escuchar(escucharRequest())],
  ["/voz/speak", () => speak(speakRequest())],
];

beforeEach(() => {
  supa.user = null;
  supa.isAdmin = false;
  supa.rpc.mockReset();
  supa.rpc.mockImplementation(async (fn: string) =>
    fn === "is_admin" ? { data: supa.isAdmin, error: null } : { data: null, error: { message: "?" } }
  );
  vi.stubEnv("NEXT_PUBLIC_VOICE_DICTATION", "true");
  vi.stubEnv("GEMINI_API_KEY", "test-key");
  vi.stubEnv("VOICE_MODE", "off");
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe.each(routes)("%s", (_name, call) => {
  it("answers 403 admin_required to an anonymous caller", async () => {
    const res = await call();

    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ detail: { code: "admin_required" } });
  });

  it("answers 403 admin_required to a signed-in common user", async () => {
    supa.user = { id: "u-1" };

    const res = await call();

    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ detail: { code: "admin_required" } });
    expect(supa.rpc).toHaveBeenCalledWith("is_admin");
  });

  it("lets an admin through", async () => {
    supa.user = { id: "a-1" };
    supa.isAdmin = true;

    const res = await call();

    expect(res.status).not.toBe(403);
  });
});

describe("/voz/escuchar with dictation off", () => {
  it("keeps answering 404 before any auth check", async () => {
    vi.stubEnv("NEXT_PUBLIC_VOICE_DICTATION", "false");

    const res = await escuchar(escucharRequest());

    expect(res.status).toBe(404);
    expect(supa.rpc).not.toHaveBeenCalled();
  });
});

describe("admin pass-through outcomes", () => {
  beforeEach(() => {
    supa.user = { id: "a-1" };
    supa.isAdmin = true;
  });

  it("/voz/chat answers the agent result", async () => {
    const res = await chat(chatRequest());
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ reply: "ok" });
  });

  it("/voz/speak keeps the 204 'use the browser voice' answer", async () => {
    expect((await speak(speakRequest())).status).toBe(204);
  });

  it("/voz/escuchar keeps validating the body", async () => {
    expect((await escuchar(escucharRequest())).status).toBe(400);
  });
});
