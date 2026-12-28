import type { RateLimitEnv } from "./rateLimit";

/**
 * Bindings and secrets the orchestrator Worker sees.
 *
 * The Worker holds these as encrypted secrets (wrangler secret bulk). They are
 * NOT inherited by container instances: `Container.envVars` defaults to `{}`,
 * so `src/container.ts` forwards every key below explicitly at start time.
 */
export interface Env extends RateLimitEnv {
  DSP: DurableObjectNamespace;

  // Supabase (service role: the DSP worker writes sessions/jobs server-side).
  AUDIOMIND_SUPABASE_URL?: string;
  AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY?: string;
  // Project apikey of per-user clients; the user token rides in Authorization.
  AUDIOMIND_SUPABASE_ANON_KEY?: string;

  // Cloudflare R2 (mastered/mixed audio destination).
  AUDIOMIND_R2_ENDPOINT?: string;
  AUDIOMIND_R2_ACCESS_KEY_ID?: string;
  AUDIOMIND_R2_SECRET_ACCESS_KEY?: string;
  AUDIOMIND_R2_BUCKET?: string;
  AUDIOMIND_OBJECT_KEY_SECRET?: string;

  // LLM panel inside the container.
  GEMINI_API_KEY?: string;

  // Operational config (plain "vars", not secrets).
  AUDIOMIND_PRERENDER_MODE?: string;
  AUDIOMIND_MAX_CONCURRENT_DSP?: string;
  AUDIOMIND_DEMO_MAX_DURATION_SECONDS?: string;
  AUDIOMIND_MAX_FILE_SIZE_MB?: string;
  AUDIOMIND_SESSION_TTL_MINUTES?: string;
  AUDIOMIND_DEBUG?: string;
  AUDIOMIND_PREVIEW_30S?: string;

  // Session persistence backend consumed by audiomind/config.py. Forwarded as
  // a canonical AUDIOMIND_* variable so the container does not fall back to
  // the image default when a deployment needs durable sessions.
  AUDIOMIND_SESSION_STORE_BACKEND?: string;

  // Deployment environment; only "production" may write to the production
  // R2 bucket (audiomind services/storage.py refuse_production_writes).
  AUDIOMIND_ENVIRONMENT?: string;

  // Brik IA (Bloque 5): "true" turns the recommendation on; BRIK_AI_LLM lets
  // the LLM reword it. Both off unless set.
  BRIK_AI_RECOMMEND?: string;
  BRIK_AI_LLM?: string;

  // Bloque 6 Q1: "true" separates with htdemucs_6s (adds guitar and piano).
  // Off until the owner's blind test decides.
  DEMUCS_6S?: string;
  // Bloque 6 Q2-Q4, "true" to turn on: engineer-style stem mix, master lift
  // past +6 dB when the peaks tolerate it, QC before delivery.
  ENGINEER_MIX?: string;
  MASTER_ADAPTIVE_LIFT?: string;
  // Bloque 6 Q3: master targets by genre/destination and the louder option.
  MASTER_GENRE_TARGETS?: string;
  DELIVERY_QC?: string;
  // master-quality-pass S1: bound the side reverb and the correlation drop.
  // The backend defaults it (and ENGINEER_MIX, DELIVERY_QC) on; "false" pins
  // it off.
  MASTER_STEREO_GUARD?: string;
}
