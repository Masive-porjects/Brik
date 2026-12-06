// @vitest-environment node
/**
 * Bloque 4B, owner decision 2: the texts said "4 Módulos DSP" on the upload
 * screen and "5 módulos" in the mode window. The mastering chain
 * (apps/audiomind/src/audiomind/processing/engine.py, process_audio) has no
 * fixed module count: 13 numbered steps with sub-stages (7a, 7b, 11a-c),
 * stages that only run when their parameter engages them, and a validation
 * step that processes nothing. So the copy names the chain without a number.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import es from "./es.json";
import en from "./en.json";

const MODULE_COUNT = /\b\d+\s+(m[oó]dulos|DSP modules|modules)\b|\b\d+\s+M[oó]dulos\b/i;

function tsxFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return tsxFiles(path);
    return /\.tsx$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}

describe("DSP module count in the copy", () => {
  it("no locale text states a number of DSP modules", () => {
    expect(JSON.stringify(es)).not.toMatch(MODULE_COUNT);
    expect(JSON.stringify(en)).not.toMatch(MODULE_COUNT);
  });

  it("no component fallback states a number of DSP modules", () => {
    const offenders = tsxFiles(join(__dirname, "..", "..")).filter((file) =>
      MODULE_COUNT.test(readFileSync(file, "utf8")),
    );
    expect(offenders).toEqual([]);
  });

  it("the upload pill and the manual mode text name the DSP chain", () => {
    expect(es.upload.dspModules).toBe("Cadena DSP completa");
    expect(en.upload.dspModules).toBe("Full DSP chain");
    expect(es.workflow.manualDescription).toMatch(/^Tendrás acceso completo a la cadena DSP/);
    expect(en.workflow.manualDescription).toMatch(/^Full access to the DSP mastering chain/);
  });
});
