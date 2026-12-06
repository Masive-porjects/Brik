// @vitest-environment node
/**
 * Brand decision (2026-12-06): the product is called BrikMaster. Visible
 * Studio text must not use the old "Brik Studio" name. "Brik" / "BrikIA"
 * alone is the AI assistant, not the product, and stays.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import en from "./en.json";
import es from "./es.json";

const OLD_NAMES = /Brik Studio|Brik Master\b|Bienvenido a Brik"|Welcome to Brik"/;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(tsx|ts)$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}

describe("BrikMaster brand name", () => {
  it.each([
    ["es", es],
    ["en", en],
  ])("the %s locale never shows an old product name", (_lang, locale) => {
    expect(JSON.stringify(locale)).not.toMatch(OLD_NAMES);
  });

  it("welcomes the user to BrikMaster", () => {
    expect(es.auth.welcome).toBe("Bienvenido a BrikMaster");
    expect(en.auth.welcome).toBe("Welcome to BrikMaster");
  });

  it("no visible string in the Studio source uses an old product name", () => {
    const src = join(__dirname, "..", "..");
    const offenders = sourceFiles(src).filter((file) => {
      const code = readFileSync(file, "utf8")
        .split("\n")
        .filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
        .join("\n");
      // "Brik Studio", or the bare "Brik" wordmark as a JSX text node.
      return /Brik Studio/.test(code) || />\s*Brik\s*</.test(code) || /\bBrik<span/.test(code);
    });
    expect(offenders).toEqual([]);
  });
});
