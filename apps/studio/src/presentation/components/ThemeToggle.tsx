"use client";

import { useState, useCallback, useId, useSyncExternalStore } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useTranslation } from "@/i18n/useTranslation";
import { useIsMounted } from "@/shared/hooks";

const THEME_KEY = "waveai-theme";

/* Dark is forced globally (product decision). While true, a stored "light" theme
   is ignored, the toggle does nothing and its button is not rendered. Set to
   false to bring the light theme back. */
export const FORCE_DARK_THEME = false;

export type Theme = "dark" | "light";

/* The theme lives in the document/localStorage, not in a store we can subscribe to:
   there is no cross-tab sync, so the subscription is inert and the value is only read
   on render. `getServerSnapshot` keeps SSR deterministic ('dark') and React re-renders
   with the stored value right after hydration. */
const subscribeToTheme = () => () => {};

function readStoredTheme(): Theme {
  if (FORCE_DARK_THEME) return "dark";
  try {
    const current = document.documentElement.dataset.theme as Theme | undefined;
    if (current === "light" || current === "dark") {
      return current;
    }
    const saved = localStorage.getItem(THEME_KEY) as Theme | null;
    if (saved === "light" || saved === "dark") {
      return saved;
    }
  } catch {
    // Modo incógnito o storage bloqueado
  }
  return "dark";
}

const getServerTheme = (): Theme => "dark";

/* Single place that mirrors the chosen theme onto <html>. `data-theme` drives
   the token blocks in globals.css, `dark` keeps the Tailwind dark variant in
   sync, and `colorScheme` themes native UI (scrollbars, inputs). */
/* The phone browser bar follows the page background (--bg-base of each theme). */
const THEME_BAR_COLOR: Record<Theme, string> = { dark: "#0b0b0c", light: "#f4f4f2" };

function applyThemeToDocument(theme: Theme) {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_BAR_COLOR[theme]);
}

/* ── useThemeMode ────────────────────────────────────────
   Shared theme state (dark/light). Reads the persisted theme straight from the DOM
   and localStorage, with 'dark' as the deterministic SSR fallback. */
export function useThemeMode() {
  const storedTheme = useSyncExternalStore(subscribeToTheme, readStoredTheme, getServerTheme);
  // An explicit toggle wins over whatever is persisted until the next full reload.
  const [themeOverride, setThemeOverride] = useState<Theme | null>(null);
  const theme = themeOverride ?? storedTheme;

  // The DOM is the source of truth at load (the inline script in layout.tsx
  // already applied the stored theme before paint). Writing it back here would
  // re-apply the SSR snapshot "dark" and clobber a stored "light" preference.
  // `toggle` is the only writer.

  const toggle = useCallback(() => {
    if (FORCE_DARK_THEME) return;
    // Keep the updater pure: React may invoke it twice (StrictMode), and side
    // effects inside it would run twice and persist the opposite theme.
    const next: Theme = readStoredTheme() === "dark" ? "light" : "dark";
    setThemeOverride(next);
    applyThemeToDocument(next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      // Private mode — theme still applies for this session
    }
  }, []);

  return { theme, toggle, isDark: theme === "dark" };
}

/* ── Ghost (Mente y Alma) ────────────────────────────── */

export function GhostIcon({ size = 18 }: { size?: number }) {
  const maskId = useId().replace(/:/g, "");
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <defs>
        <mask id={maskId}>
          <rect width="24" height="24" fill="white" />
          <circle cx="9" cy="10" r="1.6" fill="black" />
          <circle cx="15" cy="10" r="1.6" fill="black" />
          <rect x="10.4" y="13" width="3.2" height="2.4" rx="1.2" fill="black" />
        </mask>
      </defs>
      <path
        d="M2 12a10 10 0 0 1 20 0v10l-2 1.5-2-1.5-2 1.5-2-1.5-2 1.5-2-1.5-2 1.5-2-1.5-2 1.5-2-1.5z"
        fill="currentColor"
        mask={`url(#${maskId})`}
      />
    </svg>
  );
}

/* ── Music note (dark — estudio) ─────────────────────── */

function MusicNote({ size = 12 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M9 18V5l12-2v13" />
      <circle cx="6" cy="18" r="3" />
      <circle cx="18" cy="16" r="3" />
    </svg>
  );
}

/* ── AI spark (light — dev) ──────────────────────────── */

function AISpark({ size = 12 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 3c.3 4 1.7 5.7 6 6-4 .3-5.7 1.7-6 6-.3-4-1.7-5.7-6-6 4-.3 5.7-1.7 6-6z" />
    </svg>
  );
}

/* ── Toggle ──────────────────────────────────────────── */

export default function ThemeToggle() {
  const isMounted = useIsMounted();
  const { theme, toggle, isDark } = useThemeMode();
  const { t } = useTranslation();

  if (!isMounted) {
    return (
      <div
        className="w-9 h-9 rounded-full flex items-center justify-center shrink-0 bg-[var(--bg-glass)] border border-[var(--border-subtle)]"
        aria-hidden="true"
      />
    );
  }

  return (
    // Área táctil: el ::after transparente expande el objetivo a 44px sin agrandar el círculo visible de 36px.
    <button
      onClick={toggle}
      suppressHydrationWarning
      className="relative w-9 h-9 rounded-full flex items-center justify-center shrink-0
        after:absolute after:-inset-1 after:rounded-full after:content-['']
        bg-[var(--bg-glass)] backdrop-blur-xl
        border border-[var(--border-subtle)] hover:border-[var(--border-strong)]
        text-[var(--accent-primary)]
        transition-all duration-200 hover:brightness-110 active:scale-95"
      aria-label={
        isDark
          ? t("theme.toggleLight", "Cambiar a tema claro")
          : t("theme.toggleDark", "Cambiar a tema oscuro")
      }
      title={
        isDark
          ? t("theme.studioMode", "Modo estudio")
          : t("theme.devMode", "Modo dev")
      }
    >
      {/* Ambient float + playful pop on theme change */}
      <motion.span
        className="flex"
        animate={{ y: [0, -1.2, 0] }}
        transition={{ duration: 2.6, repeat: Infinity, ease: "easeInOut" }}
      >
        <AnimatePresence mode="wait" initial={false}>
          <motion.span
            key={theme}
            className="flex"
            initial={{ y: 4, opacity: 0, rotate: -14, scale: 0.6 }}
            animate={{ y: 0, opacity: 1, rotate: 0, scale: 1 }}
            exit={{ y: -6, opacity: 0, rotate: 14, scale: 0.5 }}
            transition={{ type: "spring", stiffness: 320, damping: 16 }}
          >
            <GhostIcon size={18} />
          </motion.span>
        </AnimatePresence>
      </motion.span>

      {/* Badge: music note (dark) / AI spark (light) */}
      <span
        className="absolute -bottom-1 -right-1 w-5 h-5 rounded-full flex items-center justify-center
          bg-[var(--bg-glass-elevated)] border border-[var(--border-strong)]
          text-[var(--accent-primary)]"
      >
        <AnimatePresence mode="wait" initial={false}>
          <motion.span
            key={theme}
            initial={{ opacity: 0, rotate: -50, scale: 0.4 }}
            animate={{ opacity: 1, rotate: 0, scale: 1 }}
            exit={{ opacity: 0, rotate: 50, scale: 0.4 }}
            transition={{ duration: 0.4, ease: "easeOut" }}
            className="flex"
          >
            {isDark ? <MusicNote size={12} /> : <AISpark size={12} />}
          </motion.span>
        </AnimatePresence>
      </span>
    </button>
  );
}
