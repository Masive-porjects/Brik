// @vitest-environment node
/**
 * AGENTS.md: visible Spanish is neutral Latin American Spanish, without voseo
 * ("Carga tu audio", never "Cargá tu audio"). Checks es.json and the text of
 * the components (t() fallbacks and literals), skipping comments.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import es from "./es.json";

// Common voseo imperatives and present forms. Past tense first person
// ("subí", "separé") is valid neutral Spanish and is not listed.
const VOSEO =
  /(^|[^A-Za-zñáéíóú])(Separá|Elegí|Cargá|Probá|Tocá|Hacé|Mirá|Usá|Ajustá|Escuchá|Arrastrá|Soltá|Guardá|Descargá|Iniciá|Creá|Volvé|Querés|Podés|Tenés|Sabés|Necesitás|Decidís|Reformulás|Escribí|Compará|Activá|Revisá|Intentá|Esperá|Asegurate|Fijate|Registrate|Seleccioná|Aplicá|Exportá|Mezclá|Masterizá|Confirmá|Generá|Analizá|Agregá|Cambiá|Reprocesá|Dejá|Pegá|Grabá)([^A-Za-zñáéíóú]|$)/i;

function tsxFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return tsxFiles(path);
    return /\.tsx$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}

function strings(node: unknown): string[] {
  if (typeof node === "string") return [node];
  if (node && typeof node === "object") return Object.values(node).flatMap(strings);
  return [];
}

describe("neutral Spanish (no voseo)", () => {
  it("es.json has no voseo", () => {
    expect(strings(es).filter((text) => VOSEO.test(text))).toEqual([]);
  });

  it("component text has no voseo", () => {
    const offenders = tsxFiles(join(__dirname, "..", "..")).flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .filter((line) => !/^\s*(\/\/|\*|\/\*|\{\/\*)/.test(line) && VOSEO.test(line))
        .map((line) => `${file.split(/[\\/]src[\\/]/)[1]}: ${line.trim().slice(0, 80)}`),
    );
    expect(offenders).toEqual([]);
  });
});
