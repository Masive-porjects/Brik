"use client";

import { useState } from "react";
import type { MasteringParameters } from "@/lib/api";
import DeliveryPanel from "@/components/DeliveryPanel";
import IconButton from "@/components/ui/IconButton";
import { SlidersVertical, X } from "lucide-react";
import { useTranslation } from "@/i18n";
import { useMobileShell } from "@/shared/hooks/useMobileShell";

/* ── FloatingDeliveryPanel ────────────────────────────────
   FAB + floating sheet for the delivery controls. The studio canvas
   stays clean: nothing pushes the module column down — the sheet is a
   fixed overlay (z-50, por debajo de modales/error y del ModuleSheet)
   que el usuario abre solo cuando quiere configurar la entrega.
   With the mobile shell on, "Entrega" lives in the bottom bar
   (MobileBottomBar) instead, so this floating button renders nothing. */

interface FloatingDeliveryPanelProps {
  params: MasteringParameters;
  onChange: (updater: (prev: MasteringParameters) => MasteringParameters) => void;
  /** A side panel or the Brik card holds the right edge: move left of it (from md). */
  avoidRight?: boolean;
}

export default function FloatingDeliveryPanel({
  params,
  onChange,
  avoidRight = false,
}: FloatingDeliveryPanelProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const mobileShell = useMobileShell();
  if (mobileShell) return null;
  const right = avoidRight ? "right-4 md:right-[22rem] 2xl:right-[26rem]" : "right-4";

  return (
    <>
      {/* FAB — alterna el sheet de entrega */}
      {/* Above the module dock: two rows on phones, one from md (Bloque 4B U4). */}
      <div className={`fixed ${right} bottom-48 md:bottom-28 z-50 flex flex-col items-center gap-1`}>
        <IconButton
          label={t("delivery.delivery", "Entrega")}
          icon={SlidersVertical}
          active={open}
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          size="lg"
        />
        <span className="text-[9px] font-semibold uppercase tracking-widest text-[var(--text-muted)]">
          {t("delivery.delivery", "Entrega")}
        </span>
      </div>

      {/* Sheet flotante — los controles de entrega sobre el lienzo */}
      {open && (
        <div
          role="dialog"
          aria-label={t("delivery.configTitle", "Configuración de entrega")}
          className={`fixed ${right} bottom-52 md:bottom-32 z-50 overflow-y-auto rounded-2xl p-4`}
          style={{
            width: "min(320px, calc(100vw - 2rem))",
            maxHeight: "calc(100dvh - 16rem)",
            background: "var(--bg-glass)",
            border: "1px solid var(--border-subtle)",
            backdropFilter: "blur(12px)",
            WebkitBackdropFilter: "blur(12px)",
          }}
        >
          <div className="mb-3 flex items-center justify-between">
            <span className="text-[10px] font-semibold text-[var(--text-muted)] uppercase tracking-widest">
              {t("delivery.delivery", "Entrega")}
            </span>
            <button
              type="button"
              aria-label={t("delivery.closePanel", "Cerrar panel de entrega")}
              onClick={() => setOpen(false)}
              className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--text-muted)] transition-all hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
            >
              <X size={14} />
            </button>
          </div>
          <DeliveryPanel params={params} onChange={onChange} />
        </div>
      )}
    </>
  );
}