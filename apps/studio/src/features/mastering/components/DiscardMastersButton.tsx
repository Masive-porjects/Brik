"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { RotateCcw } from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";

interface Props {
  onConfirm: () => void;
  disabled?: boolean;
}

/**
 * "Descartar masters" (Bloque 5B, IA6). `POST /dsp/reset` discards every
 * preset master and the loaded reference, and the mix stops feeding the
 * master; it never deletes the original, the stems or the project. The button
 * says it, and asks before doing it.
 */
export function DiscardMastersButton({ onConfirm, disabled = false }: Props) {
  const { t } = useTranslation();
  const [asking, setAsking] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);

  // Focus goes to the safe choice when the dialog opens (Bloque 5C A4).
  useEffect(() => {
    if (asking) cancelRef.current?.focus();
  }, [asking]);

  const close = () => {
    setAsking(false);
    triggerRef.current?.focus();
  };

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setAsking(true)}
        disabled={disabled}
        aria-expanded={asking}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium
          text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)]
          disabled:opacity-30 disabled:cursor-not-allowed transition-all duration-200"
      >
        <RotateCcw size={13} aria-hidden />
        {t("mastering.discardMasters")}
      </button>
      <AnimatePresence>
        {asking && (
          <motion.div
            role="alertdialog"
            aria-labelledby="discard-masters-title"
            aria-describedby="discard-masters-body"
            aria-modal="false"
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.stopPropagation();
                close();
              }
            }}
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            className="absolute right-0 top-full z-30 mt-2 w-72 max-w-[calc(100vw-2rem)] space-y-2 rounded-xl border
              border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] p-3 shadow-lg backdrop-blur-2xl"
          >
            <p id="discard-masters-title" className="text-xs font-semibold text-[var(--text-primary)]">
              {t("mastering.discardConfirmTitle")}
            </p>
            <p id="discard-masters-body" className="text-[11px] leading-snug text-[var(--text-secondary)]">
              {t("mastering.discardConfirmBody")}
            </p>
            <div className="flex justify-end gap-2 pt-1">
              <button
                ref={cancelRef}
                type="button"
                onClick={close}
                className="rounded-lg px-2.5 py-1 text-xs text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
              >
                {t("mastering.discardCancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  setAsking(false);
                  onConfirm();
                }}
                className="rounded-lg bg-[var(--accent-primary)] px-2.5 py-1 text-xs font-semibold text-[var(--bg-base)]"
              >
                {t("mastering.discardConfirm")}
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
