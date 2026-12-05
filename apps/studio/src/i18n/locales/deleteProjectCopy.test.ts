/**
 * The project delete dialog promises a 30-day recovery on request, in the
 * owner's exact words (Bloque 4A). The Spanish fallback in ProjectList.tsx
 * must say the same thing as es.json.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en from "@/i18n/locales/en.json";
import es from "@/i18n/locales/es.json";

const ES_BODY =
  "El proyecto desaparecerá de tu biblioteca. Si lo borraste por error, escríbenos dentro de los 30 días siguientes y lo recuperamos.";
const EN_BODY =
  "The project will disappear from your library. If you deleted it by mistake, write to us within the next 30 days and we will recover it.";

describe("library.deleteProjectBody", () => {
  it("uses the owner's recovery copy in both locales", () => {
    expect((es.library as Record<string, string>).deleteProjectBody).toBe(ES_BODY);
    expect((en.library as Record<string, string>).deleteProjectBody).toBe(EN_BODY);
  });

  it("keeps the ProjectList fallback equal to the Spanish copy", () => {
    const source = readFileSync(
      join(__dirname, "../../features/projects/components/ProjectList.tsx"),
      "utf8",
    );
    expect(source).toContain(`"${ES_BODY}"`);
  });
});
