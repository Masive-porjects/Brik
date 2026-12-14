"use client";

import { useEffect, useState, type ReactNode } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { MoreHorizontal, SlidersVertical, type LucideIcon } from "lucide-react";
import type { MasteringParameters } from "@/lib/api";
import DeliveryPanel from "@/components/DeliveryPanel";
import type { DockModuleDef, MasteringTab } from "./types";
import { useDockModules } from "./useDockModules";
import { useTranslation } from "@/i18n/useTranslation";

/** Items the bar shows before the rest move into the "More" sheet. */
const MAX_VISIBLE = 4;

/** Short labels for module names that do not fit a 57px bar item. */
const SHORT_LABEL_KEYS: Partial<Record<MasteringTab, string>> = {
  mezcla: "nav.shortMix",
  modules: "nav.shortMaster",
};

/** The delivery state the floating "Entrega" button edits on desktop. */
export interface DeliveryControls {
  params: MasteringParameters;
  onChange: (updater: (prev: MasteringParameters) => MasteringParameters) => void;
}

type OpenSheet = "more" | "delivery" | null;

interface MobileBottomBarProps {
  activeTab: MasteringTab | null;
  /** The same handler the desktop ModuleDock receives. */
  onSelect: (tab: MasteringTab) => void;
  /** When given, an "Entrega" item opens the same DeliveryPanel in a sheet. */
  delivery?: DeliveryControls;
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

interface BottomSheetProps {
  sheetKey: string;
  label: string;
  closeLabel: string;
  onClose: () => void;
  children: ReactNode;
}

/* A sheet that rises from behind the bar: backdrop tap closes it. */
function BottomSheet({ sheetKey, label, closeLabel, onClose, children }: BottomSheetProps) {
  const reduceMotion = useReducedMotion();
  return (
    <>
      <motion.button
        key={`${sheetKey}-backdrop`}
        type="button"
        aria-label={closeLabel}
        className="fixed inset-0 z-[60] bg-[var(--bg-base)]/60"
        initial={reduceMotion ? false : { opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={reduceMotion ? undefined : { opacity: 0 }}
        transition={{ duration: 0.2 }}
        onClick={onClose}
      />
      <motion.div
        key={`${sheetKey}-sheet`}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        className="fixed inset-x-0 bottom-0 z-[61] max-h-[calc(100dvh-4rem)] overflow-y-auto rounded-t-3xl border-t border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] px-4 pt-3 pb-[calc(56px+0.75rem+env(safe-area-inset-bottom,0px))] backdrop-blur-2xl"
        style={{ boxShadow: "var(--shadow-heavy)" }}
        initial={reduceMotion ? false : { y: "100%" }}
        animate={{ y: 0 }}
        exit={reduceMotion ? undefined : { y: "100%" }}
        transition={{ type: "spring", damping: 30, stiffness: 320 }}
      >
        <div aria-hidden="true" className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--border-subtle)]" />
        <p className="mb-2 text-xs font-semibold text-[var(--text-secondary)]">{label}</p>
        {children}
      </motion.div>
    </>
  );
}

/* ── MobileBottomBar ────────────────────────────────────
   The mobile shell's module navigator: a 56px bar fixed to the bottom
   edge (plus the home-indicator safe area). Up to four modules sit in
   the bar; when there are more, a "More" item opens a bottom sheet with
   the rest. Every tap calls the dock's own onSelect handler. With
   delivery controls, an "Entrega" item opens the same DeliveryPanel the
   floating desktop button shows, in a bottom sheet. */
export default function MobileBottomBar({ activeTab, onSelect, delivery }: MobileBottomBarProps) {
  const { t } = useTranslation();
  const modules = useDockModules();
  const [openSheet, setOpenSheet] = useState<OpenSheet>(null);

  const overflow = modules.length > MAX_VISIBLE;
  const visible = overflow ? modules.slice(0, MAX_VISIBLE) : modules;
  const hidden = overflow ? modules.slice(MAX_VISIBLE) : [];
  const activeInSheet = hidden.some((mod) => mod.key === activeTab);

  // While the bar is up, the scroll areas only clear the bar (see
  // `[data-mobile-shell="on"]` in globals.css) instead of the floating dock.
  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute("data-mobile-shell", "on");
    return () => root.removeAttribute("data-mobile-shell");
  }, []);

  useEffect(() => {
    if (!openSheet) return;
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setOpenSheet(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [openSheet]);

  const toggle = (sheet: Exclude<OpenSheet, null>): void =>
    setOpenSheet((open) => (open === sheet ? null : sheet));
  const close = (): void => setOpenSheet(null);

  const select = (tab: MasteringTab): void => {
    close();
    onSelect(tab);
  };

  const renderItem = (mod: DockModuleDef) => (
    <BarItem
      key={mod.key}
      icon={mod.icon}
      label={
        SHORT_LABEL_KEYS[mod.key]
          ? t(SHORT_LABEL_KEYS[mod.key] as string)
          : t(`nav.${mod.key}`, mod.label)
      }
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
        /* Above the sheet (z-61) while it is open, so its item can close it. */
        className={`fixed inset-x-0 bottom-0 ${openSheet ? "z-[62]" : "z-50"} h-[calc(56px+env(safe-area-inset-bottom,0px))] border-t border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] pb-[env(safe-area-inset-bottom,0px)] backdrop-blur-2xl`}
      >
        <div className="flex h-14 items-center gap-1 px-2">
          {visible.map(renderItem)}
          {overflow && (
            <BarItem
              icon={MoreHorizontal}
              label={t("nav.more", "Más")}
              testId="bottom-bar-more"
              active={activeInSheet}
              expanded={openSheet === "more"}
              onClick={() => toggle("more")}
            />
          )}
          {delivery && (
            <BarItem
              icon={SlidersVertical}
              label={t("delivery.delivery", "Entrega")}
              testId="bottom-bar-delivery"
              active={openSheet === "delivery"}
              expanded={openSheet === "delivery"}
              onClick={() => toggle("delivery")}
            />
          )}
        </div>
      </nav>

      <AnimatePresence>
        {openSheet === "more" && (
          <BottomSheet
            key="more"
            sheetKey="more"
            label={t("nav.moreModules", "Más módulos")}
            closeLabel={t("nav.closeMoreModules", "Cerrar más módulos")}
            onClose={close}
          >
            <div className="grid grid-cols-4 gap-2">{hidden.map(renderItem)}</div>
          </BottomSheet>
        )}
        {openSheet === "delivery" && delivery && (
          <BottomSheet
            key="delivery"
            sheetKey="delivery"
            label={t("delivery.configTitle", "Configuración de entrega")}
            closeLabel={t("delivery.closePanel", "Cerrar panel de entrega")}
            onClose={close}
          >
            <DeliveryPanel params={delivery.params} onChange={delivery.onChange} />
          </BottomSheet>
        )}
      </AnimatePresence>
    </>
  );
}
