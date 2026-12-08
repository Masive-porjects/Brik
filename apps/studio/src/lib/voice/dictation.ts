/**
 * Voice dictation switch (decision D10).
 *
 * Dictation sends the user's spoken clip to ElevenLabs Scribe and, as a
 * fallback, to Gemini. It stays OFF until the owner turns it back on: only the
 * exact value "true" enables it, so an absent or mistyped variable keeps the
 * clip on the user's device. The variable is NEXT_PUBLIC_ because the chat
 * reads it to hide the microphone; the route reads the same one to refuse.
 */
export function isDictationEnabled(): boolean {
  return process.env.NEXT_PUBLIC_VOICE_DICTATION === "true";
}
