// @vitest-environment node
/**
 * A file under app/ without "use client" renders on the server. Calling a
 * client hook there (useTranslation, useState, ...) throws "Attempted to call
 * useTranslation() from the server" in production; app/mezclas/loading.tsx
 * did, and the studio fell back to its error screen while loading.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const CLIENT_HOOK = /\buse(Translation|I18n|State|Effect|Router|SearchParams|Pathname|Callback|Memo|Ref)\(/;

function appFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return appFiles(path);
    return /\.tsx$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}

describe("app/ server and client components", () => {
  it("every file that calls a client hook is a client component", () => {
    const offenders = appFiles(__dirname).filter((file) => {
      const code = readFileSync(file, "utf8");
      const isClient = /^\s*["']use client["']/.test(code);
      return !isClient && CLIENT_HOOK.test(code);
    });
    expect(offenders).toEqual([]);
  });
});
