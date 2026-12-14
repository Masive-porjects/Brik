"use client";

import { useEffect, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { MoreHorizontal, type LucideIcon } from "lucide-react";
import type { DockModuleDef, MasteringTab } from "./types";
import { useDockModules } from "./useDockModules";
import { useTranslation } from "@/i18n/useTranslation";

/** Items the bar shows before the rest move into the "More" sheet. */
const MAX_VISIBLE = 4;

interface MobileBottomBarProps {
  activeTab: MasteringTab | null;
  /** The same handler the desktop ModuleDock receives. */
  onSelect: (tab: MasteringTab) => void;
}

interface BarItemProps {
  icon: LucideIcon;
  label: string;
  active: boolean;
  testId: string;
  onClick: () => void;
  expanded?: boolean;
}

/* One tap target: icon over a short label, at least 44x44px. */
function BarItem({ icon: Icon, label, active, testId, onClick, expanded }: BarItemProps) {
  return (
    <button
      type="button"
      data-testid={testId}
      aria-current={active ? "page" : undefined}
      aria-expanded={expanded}
      onClick={onClick}
      className={`flex min-h-11 min-w-11 flex-1 flex-col items-center justify-center gap-0.5 rounded-xl px-1 text-[10px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)] ${
        active
          ? "bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]"
          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      }`}
    >
      <Icon aria-hidden="true" className="h-5 w-5 shrink-0" />
      <span className="max-w-full truncate leading-tight">{label}</span>
    </button>
  );
}

/* ── MobileBottomBar ────────────────────────────────────
   The mobile shell's module navigator: a 56px bar fixed to the bottom
   edge (plus the home-indicator safe area). Up to four modules sit in
   the bar; when there are more, a "More" item opens a bottom sheet with
   the rest. Every tap calls the dock's own onSelect handler. */
export default function MobileBottomBar({ activeTab, onSelect }: MobileBottomBarProps) {
  const { t } = useTranslation();
  const reduceMotion = useReducedMotion();
  const modules = useDockModules();
  const [sheetOpen, setSheetOpen] = useState(false);

  const overflow = modules.length > MAX_VISIBLE;
  const visible = overflow ? modules.slice(0, MAX_VISIBLE) : modules;
  const hidden = overflow ? modules.slice(MAX_VISIBLE) : [];
  const activeInSheet = hidden.some((mod) => mod.key === activeTab);

  useEffect(() => {
    if (!sheetOpen) return;
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setSheetOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sheetOpen]);

  const select = (tab: MasteringTab): void => {
    setSheetOpen(false);
    onSelect(tab);
  };

  const renderItem = (mod: DockModuleDef) => (
    <BarItem
      key={mod.key}
      icon={mod.icon}
      label={t(`nav.${mod.key}`, mod.label)}
      testId={`bottom-bar-tab-${mod.key}`}
      active={activeTab === mod.key}
      onClick={() => select(mod.key)}
    />
  );

  return (
    <>
      <nav
        data-testid="mobile-bottom-bar"
        aria-label={t("nav.studioModules", "Módulos del estudio")}
        /* Above the sheet (z-61) while it is open, so "More" can close it. */
        className={`fixed inset-x-0 bottom-0 ${sheetOpen ? "z-[62]" : "z-50"} h-[calc(56px+env(safe-area-inset-bottom,0px))] border-t border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] pb-[env(safe-area-inset-bottom,0px)] backdrop-blur-2xl`}
      >
        <div className="flex h-14 items-center gap-1 px-2">
          {visible.map(renderItem)}
          {overflow && (
            <BarItem
              icon={MoreHorizontal}
              label={t("nav.more", "Más")}
              testId="bottom-bar-more"
              active={activeInSheet}
              expanded={sheetOpen}
              onClick={() => setSheetOpen((open) => !open)}
            />
          )}
        </div>
      </nav>

      <AnimatePresence>
        {sheetOpen && (
          <>
            <motion.button
              key="more-backdrop"
              type="button"
              aria-label={t("nav.closeMoreModules", "Cerrar más módulos")}
              className="fixed inset-0 z-[60] bg-[var(--bg-base)]/60"
              initial={reduceMotion ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0 }}
              transition={{ duration: 0.2 }}
              onClick={() => setSheetOpen(false)}
            />
            <motion.div
              key="more-sheet"
              role="dialog"
              aria-modal="true"
              aria-label={t("nav.moreModules", "Más módulos")}
              className="fixed inset-x-0 bottom-0 z-[61] rounded-t-3xl border-t border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] px-4 pt-3 pb-[calc(56px+0.75rem+env(safe-area-inset-bottom,0px))] backdrop-blur-2xl"
              style={{ boxShadow: "var(--shadow-heavy)" }}
              initial={reduceMotion ? false : { y: "100%" }}
              animate={{ y: 0 }}
              exit={reduceMotion ? undefined : { y: "100%" }}
              transition={{ type: "spring", damping: 30, stiffness: 320 }}
            >
              <div aria-hidden="true" className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--border-subtle)]" />
              <p className="mb-2 text-xs font-semibold text-[var(--text-secondary)]">
                {t("nav.moreModules", "Más módulos")}
              </p>
              <div className="grid grid-cols-4 gap-2">{hidden.map(renderItem)}</div>
            </motion.div>
          </>
        )}
      </AnimatePresence>
    </>
  );
}
