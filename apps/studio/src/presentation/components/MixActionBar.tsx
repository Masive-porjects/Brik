"use client";

import type { ReactNode } from "react";
import { Sparkles, X } from "lucide-react";
import { useTranslation } from "@/i18n";
import { useMobileShell } from "@/shared/hooks/useMobileShell";

interface MixActionBarProps {
  /** A mix finished: Masterizar is enabled. */
  hasMixed: boolean;
  /** POST /mix is running: Cancelar mezcla is enabled. */
  mixing: boolean;
  onMasterize?: () => void;
  onCancel: () => void;
  /** The WAV download link, when there is a mix to download. */
  download?: ReactNode;
}

const BUTTON_BASE =
  "flex items-center gap-1.5 rounded-lg text-xs font-bold uppercase tracking-wide transition-all duration-200 hover:brightness-110 active:scale-95 disabled:cursor-not-allowed disabled:opacity-40";
/* Desktop and the shell-off layout: compact buttons in a wrapping row. */
const BUTTON_ROW = "px-3.5 py-2";
/* Mobile shell (S6): one full-width column of 44px touch targets. */
const BUTTON_STACKED = "w-full min-h-11 justify-center px-4";

/* ── MixActionBar ─────────────────────────────────────────
   The mix panel's flow actions. Masterizar: green primary, enabled only
   with a finished mix (onMasterize → mastering view). Cancelar mezcla:
   ALWAYS present; enabled only while POST /mix runs (aborts the fetch).
   Descargar WAV: only with a result. With the mobile shell on they stack
   in one full-width column, in the flow, so nothing overlaps. */
export default function MixActionBar({ hasMixed, mixing, onMasterize, onCancel, download }: MixActionBarProps) {
  const { t } = useTranslation();
  const stacked = useMobileShell();
  const size = stacked ? BUTTON_STACKED : BUTTON_ROW;

  return (
    <div
      className={
        stacked
          ? "mt-4 flex flex-col items-stretch gap-3 border-t px-4 pt-3"
          : "mt-4 flex flex-wrap items-center justify-between gap-3 border-t px-4 pt-3"
      }
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
        {/* QA-02: only announce a mix once one exists. */}
        {hasMixed ? t("mezcla.generatedHint") : mixing ? null : t("mezcla.readyHint")}
      </span>
      {/* Wraps on narrow phones (320-400px) instead of clipping a button. */}
      <div
        data-testid="mix-actions"
        className={stacked ? "flex w-full flex-col gap-2" : "flex flex-wrap items-center gap-2"}
      >
        <button
          onClick={onMasterize}
          disabled={!hasMixed || mixing}
          title={hasMixed ? t("mezcla.masterizeReady") : t("mezcla.masterizeNeedsMix")}
          className={`${BUTTON_BASE} ${size} text-[var(--text-on-mix)]`}
          style={{
            background: "linear-gradient(135deg, #10b981, #00d4aa)",
            boxShadow: "0 4px 12px rgba(16, 185, 129, 0.3)",
          }}
        >
          <Sparkles size={13} />
          {t("mezcla.masterizeLabel")}
        </button>
        <button
          onClick={onCancel}
          disabled={!mixing}
          title={mixing ? t("mezcla.cancelMixActive") : t("mezcla.cancelMixIdle")}
          className={`${BUTTON_BASE} ${size} text-white`}
          style={{
            background: "var(--accent-error)",
            boxShadow: "0 4px 12px color-mix(in srgb, var(--accent-error) 30%, transparent)",
          }}
        >
          <X size={13} strokeWidth={2.5} />
          {t("mezcla.cancelMixLabel")}
        </button>
        {download &&
          (stacked ? (
            <div className="w-full [&_a]:w-full [&_a]:min-h-11 [&_a]:justify-center">{download}</div>
          ) : (
            download
          ))}
      </div>
    </div>
  );
}
