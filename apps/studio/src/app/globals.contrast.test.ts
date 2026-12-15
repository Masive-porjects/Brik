/**
 * preview-30s S11 ("cumplir al menos WCAG AA (contraste >= 4.5:1 en textos
 * normales), cuidando botones, cabeceras de tablas y etiquetas"): every token
 * meant for normal text reaches 4.5:1 on every surface it can sit on, in both
 * themes. The values are read from globals.css itself, so a token edit that
 * breaks AA fails here.
 *
 * Formats parsed: hex (#rgb, #rrggbb, #rrggbbaa), rgb()/rgba(), and the bare
 * HSL triplets of the canonical shadcn tokens ("170 15% 45%"). Translucent
 * surfaces (glass, hover) are composited over the theme's --bg-base first.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const AA_NORMAL_TEXT = 4.5;

type Tokens = Record<string, string>;
type Rgba = [number, number, number, number];

const css = readFileSync(join(__dirname, "globals.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

/** Top-level rules (selector + body), skipping nested braces inside bodies. */
function topLevelRules(source: string): { selector: string; body: string }[] {
  const rules: { selector: string; body: string }[] = [];
  let depth = 0;
  let start = 0;
  let selector = "";
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (ch === "{") {
      if (depth === 0) {
        selector = source.slice(start, i).replace(/^[\s\S]*;/, "").trim();
        start = i + 1;
      }
      depth++;
    } else if (ch === "}") {
      depth--;
      if (depth === 0) {
        rules.push({ selector, body: source.slice(start, i) });
        start = i + 1;
      }
    }
  }
  return rules;
}

function declarations(body: string): Tokens {
  const out: Tokens = {};
  for (const m of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    out[m[1]] = m[2].trim();
  }
  return out;
}

const rules = topLevelRules(css);
const selectorsOf = (s: string) => s.split(",").map((part) => part.trim());

function ruleTokens(match: (selectors: string[]) => boolean, label: string): Tokens {
  const rule = rules.find((r) => match(selectorsOf(r.selector)));
  if (!rule) throw new Error(`globals.css: no ${label} block found`);
  return declarations(rule.body);
}

const themeTokens = ruleTokens((s) => s[0] === "@theme", "@theme");
/* The dark block also lists html[data-theme="light"] in its selector: it is the
   base every theme starts from. The light block is the one that names only it. */
const darkTokens: Tokens = {
  ...themeTokens,
  ...ruleTokens((s) => s.includes("html.dark") && s.includes(":root"), "dark (:root)"),
};
const lightTokens: Tokens = {
  ...darkTokens,
  ...ruleTokens(
    (s) => s.length === 1 && s[0] === 'html[data-theme="light"]',
    'light (html[data-theme="light"])',
  ),
};

function hslToRgb(h: number, s: number, l: number): [number, number, number] {
  const a = s * Math.min(l, 1 - l);
  const f = (n: number) => {
    const k = (n + h / 30) % 12;
    return 255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)));
  };
  return [f(0), f(8), f(4)];
}

function parseColor(value: string): Rgba | null {
  const v = value.trim();
  const hex = v.match(/^#([0-9a-f]{3,8})$/i);
  if (hex) {
    let h = hex[1];
    if (h.length === 3 || h.length === 4) h = [...h].map((c) => c + c).join("");
    const byte = (i: number) => parseInt(h.slice(i, i + 2), 16);
    return [byte(0), byte(2), byte(4), h.length === 8 ? byte(6) / 255 : 1];
  }
  const rgb = v.match(/^rgba?\(([^)]+)\)$/i);
  if (rgb) {
    const p = rgb[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    return [p[0], p[1], p[2], p[3] ?? 1];
  }
  const hsl = v.match(/^([\d.]+)\s+([\d.]+)%\s+([\d.]+)%$/);
  if (hsl) {
    const [r, g, b] = hslToRgb(Number(hsl[1]), Number(hsl[2]) / 100, Number(hsl[3]) / 100);
    return [r, g, b, 1];
  }
  return null;
}

function resolve(tokens: Tokens, name: string): Rgba {
  const raw = tokens[name];
  if (raw === undefined) throw new Error(`token ${name} is not defined`);
  const color = parseColor(raw);
  if (!color) throw new Error(`token ${name} has an unparsed value: ${raw}`);
  return color;
}

const over = (fg: Rgba, bg: Rgba): Rgba => [
  fg[0] * fg[3] + bg[0] * (1 - fg[3]),
  fg[1] * fg[3] + bg[1] * (1 - fg[3]),
  fg[2] * fg[3] + bg[2] * (1 - fg[3]),
  1,
];

function luminance([r, g, b]: Rgba): number {
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function contrast(a: Rgba, b: Rgba): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/** Ratio of a text token on a surface token; translucent layers sit on --bg-base. */
function pairRatio(tokens: Tokens, text: string, surface: string): number {
  const base = resolve(tokens, "--bg-base");
  let bg = resolve(tokens, surface);
  if (bg[3] < 1) bg = over(bg, base);
  return contrast(over(resolve(tokens, text), bg), bg);
}

/* Legacy semantic family: the tokens the app uses through var(--…). */
const TEXT_TOKENS = [
  "--text-primary",
  "--text-secondary",
  "--text-muted",
  "--text-success",
  "--text-danger",
  "--accent-hover",
  "--accent-primary-text",
  "--accent-secondary-text",
  "--accent-warning-text",
  "--accent-error-text",
  "--accent-success-text",
  "--accent-amber-text",
];
const SURFACES = [
  "--bg-base",
  "--bg-primary",
  "--bg-secondary",
  "--bg-tertiary",
  "--bg-elevated",
  "--bg-app",
  "--bg-sidebar",
  "--surface",
  "--surface-base",
  "--surface-elevated",
  "--bg-glass",
  "--bg-glass-elevated",
  "--surface-hover",
];

/* Ink on a filled control (buttons, chips) and the canonical HSL / @theme
   families, each against its own surfaces. */
const FIXED_PAIRS: [text: string, surface: string][] = [
  ["--text-on-accent", "--accent-primary"],
  ["--text-on-accent", "--accent-hover"],
  ["--text-on-amber", "--accent-amber"],
  ["--color-on-primary", "--color-primary"],
  ["--color-on-primary-container", "--color-primary-container"],
  ["--color-on-secondary", "--color-secondary"],
  ["--color-on-secondary-container", "--color-secondary-container"],
  ["--color-on-tertiary", "--color-tertiary"],
  ["--color-on-tertiary-container", "--color-tertiary-container"],
  ["--color-on-surface", "--color-surface"],
  ["--color-on-surface", "--color-surface-container-highest"],
  ["--color-on-surface-variant", "--color-surface-container-highest"],
  ["--foreground", "--background"],
  ["--card-foreground", "--card"],
  ["--primary-foreground", "--primary"],
  ["--secondary-foreground", "--secondary"],
  ["--muted-foreground", "--muted"],
  ["--muted-foreground", "--background"],
  ["--muted-foreground", "--card"],
  ["--hero-subtitle", "--background"],
  ["--accent", "--background"],
  ["--accent", "--card"],
];

const THEMES: [name: string, tokens: Tokens][] = [
  ["dark", darkTokens],
  ["light", lightTokens],
];

describe("globals.css WCAG AA contrast for normal text (S11)", () => {
  for (const [theme, tokens] of THEMES) {
    describe(`${theme} theme`, () => {
      for (const text of TEXT_TOKENS) {
        it(`${text} reaches ${AA_NORMAL_TEXT}:1 on every surface`, () => {
          const failures = SURFACES.map((surface) => ({
            surface,
            ratio: pairRatio(tokens, text, surface),
          }))
            .filter(({ ratio }) => ratio < AA_NORMAL_TEXT)
            .map(
              ({ surface, ratio }) =>
                `${theme}: ${text} (${tokens[text]}) on ${surface} (${tokens[surface]}) is ${ratio.toFixed(2)}:1, needs ${AA_NORMAL_TEXT}:1`,
            );
          expect(failures, failures.join("\n")).toEqual([]);
        });
      }

      for (const [text, surface] of FIXED_PAIRS) {
        it(`${text} on ${surface} reaches ${AA_NORMAL_TEXT}:1`, () => {
          const ratio = pairRatio(tokens, text, surface);
          expect(
            ratio,
            `${theme}: ${text} (${tokens[text]}) on ${surface} (${tokens[surface]}) is ${ratio.toFixed(2)}:1, needs ${AA_NORMAL_TEXT}:1`,
          ).toBeGreaterThanOrEqual(AA_NORMAL_TEXT);
        });
      }

      it("defines the mix ink at 4.5:1 on both ends of the fixed mix green", () => {
        const mixGreens: [label: string, rgba: Rgba][] = [
          ["#10b981", [0x10, 0xb9, 0x81, 1]],
          ["#00d4aa", [0x00, 0xd4, 0xaa, 1]],
        ];
        for (const [green, rgba] of mixGreens) {
          const ratio = contrast(resolve(tokens, "--text-on-mix"), rgba);
          expect(ratio, `${theme}: --text-on-mix on ${green} is ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(
            AA_NORMAL_TEXT,
          );
        }
      });
    });
  }

  it("keeps the brand accents themselves unchanged for fills", () => {
    expect(darkTokens["--accent-primary"]).toBe("#6ee9e0");
    expect(lightTokens["--accent-primary"]).toBe("#4c6a72");
    expect(darkTokens["--accent-error"]).toBe("#dc2626");
  });
});
