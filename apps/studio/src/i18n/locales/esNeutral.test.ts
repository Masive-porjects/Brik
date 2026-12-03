/**
 * es.json is neutral Latin American Spanish: no voseo (AGENTS.md microcopy
 * rule, Bloque 2 U6). The agent narrates in first-person preterite ("Separé",
 * "Masterricé"), which is neutral and allowed; only the voseo imperative and
 * present forms are rejected.
 */
import { describe, expect, it } from "vitest";

import es from "@/i18n/locales/es.json";

function strings(node: unknown, path = ""): Array<[string, string]> {
  if (typeof node === "string") return [[path, node]];
  if (node && typeof node === "object") {
    return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) =>
      strings(v, path ? `${path}.${k}` : k),
    );
  }
  return [];
}

// Voseo forms seen in this codebase plus the usual suspects. -ir imperatives
// ("elegí", "subí", "escribí", "seguí") are spelled like the first-person
// preterite the agent uses ("subí +1.5 dB"), so they cannot be checked here.
const VOSEO =
  /(^|[^\p{L}])(vos|sos|podés|tenés|querés|sabés|hacés|necesitás|reintentá|probá|cargá|tocá|hacé|esperá|revisá|iniciá|intentá|volvé|mirá|escuchá|ajustá|usá|guardá|descargá|seleccioná|arrastrá|soltá|creá|agregá|activá|confirmá|presioná|procesá|reprocesá|terminá|registrate|asegurate|fijate)(?![\p{L}])/iu;

describe("es.json has no voseo", () => {
  it("every Spanish string uses neutral forms", () => {
    const offenders = strings(es).filter(([, text]) => VOSEO.test(text));
    expect(offenders).toEqual([]);
  });
});
