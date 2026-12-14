"use client";

import { useEffect, useRef, useState } from "react";
import gsap from "gsap";
import { Ghost, Sparkles, X } from "lucide-react";

import { useTranslation } from "@/i18n";
import type { StudioBackend } from "@/features/mastering/studioBackend";

import AgentPanel, { type DecisionPhase } from "./AgentPanel";

/** Levitation amplitude and beat, in px / seconds. */
const GHOST_LIFT_PX = -7;
const GHOST_CYCLE_S = 1.7;

/** Tone per engine state. Semantic colours, same palette the panel uses. */
const STATUS_TONE: Record<
  DecisionPhase,
  { color: string; background: string; border: string }
> = {
  idle: {
    color: "var(--text-muted)",
    background: "var(--surface-hover)",
    border: "var(--border-subtle)",
  },
  analyzing: {
    color: "var(--accent-warning)",
    background: "rgba(251, 191, 36, 0.12)",
    border: "rgba(251, 191, 36, 0.28)",
  },
  verdict: {
    color: "var(--accent-warning)",
    background: "rgba(251, 191, 36, 0.12)",
    border: "rgba(251, 191, 36, 0.28)",
  },
  producing: {
    color: "var(--accent-primary)",
    background: "rgba(0, 212, 170, 0.12)",
    border: "rgba(0, 212, 170, 0.28)",
  },
  completed: {
    color: "#30d158",
    background: "rgba(48, 209, 88, 0.12)",
    border: "rgba(48, 209, 88, 0.28)",
  },
  error: {
    color: "var(--accent-error)",
    background: "rgba(220, 38, 38, 0.12)",
    border: "rgba(220, 38, 38, 0.28)",
  },
};

/* ── AgentSidebar ───────────────────────────────────────
   Brik como widget de chat flotante (pop-up) en la esquina inferior derecha.
   No ocupa espacio del layout: el canvas de la forma de onda no se desplaza ni
   cambia de tamaño cuando el widget se abre. El botón fantasma permanece anclado
   debajo del widget y su levitación GSAP solo anima el icono interno. */
export default function AgentSidebar({
  studio,
  disabled,
  locked = false,
}: {
  /** What is open: a guest's demo session or a signed-in user's project. */
  studio: StudioBackend | null;
  disabled?: boolean;
  /**
   * AI is admin-only (role gating S2). A common user still SEES this entry
   * point; tapping it explains the restriction instead of opening the agent.
   * `AgentPanel` is never mounted here, and the backend also answers 403
   * `admin_required` on its own.
   */
  locked?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [phase, setPhase] = useState<DecisionPhase>("idle");
  const ghostRef = useRef<HTMLSpanElement>(null);

  /* Levitation. GSAP owns the inner span's transform. */
  useEffect(() => {
    const ghost = ghostRef.current;
    if (!ghost) return;
    const reduceMotion =
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
    if (reduceMotion) return;

    const tween = gsap.to(ghost, {
      y: GHOST_LIFT_PX,
      duration: GHOST_CYCLE_S,
      ease: "sine.inOut",
      repeat: -1,
      yoyo: true,
    });

    return () => {
      tween.kill();
      gsap.set(ghost, { y: 0 });
    };
  }, []);

  const toggleLabel = open ? t("productor.sidebarCollapse") : t("productor.sidebarExpand");

  return (
    <>
      {/* Fantasma de activación — anclado debajo del widget, cerca de ENTREGA */}
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-label={toggleLabel}
        data-testid="brik-ghost"
        className="above-mobile-bar fixed bottom-48 right-20 md:bottom-6 md:right-6 z-[101] grid size-11 place-items-center rounded-full border
          transition-colors duration-300 hover:border-[var(--accent-primary)]
          focus-visible:outline focus-visible:outline-2
          focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-primary)]"
        style={{
          background: "var(--bg-glass-elevated)",
          borderColor: "var(--border-strong)",
          color: "var(--accent-primary)",
          boxShadow: "0 6px 20px rgba(0, 0, 0, 0.35)",
          backdropFilter: "blur(18px)",
          WebkitBackdropFilter: "blur(18px)",
        }}
      >
        <span ref={ghostRef} className="grid place-items-center">
          <Ghost size={20} />
        </span>
      </button>

      {/* Locked mode: the entry point stays visible for a common user, and
          tapping it explains that the AI needs an admin account. The agent
          never mounts here. */}
      {locked && (
        <div
          hidden={!open}
          role="dialog"
          aria-label={t("access.aiAdminOnly")}
          data-testid="brik-locked"
          className={`${open ? "flex" : "hidden"} fixed bottom-[15rem] md:bottom-[120px] right-6 z-[100] w-[320px] max-w-[calc(100vw-3rem)] flex-col overflow-hidden rounded-2xl border p-4 shadow-2xl`}
          style={{
            background: "var(--bg-elevated)",
            borderColor: "var(--border-subtle)",
            color: "var(--text-primary)",
          }}
        >
          <div className="mb-2 flex items-center gap-2" style={{ color: "var(--accent-primary)" }}>
            <Sparkles size={16} />
            <h2 className="text-sm font-semibold">{t("productor.sidebarTitle")}</h2>
          </div>
          <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            {t("access.aiAdminOnly")}
          </p>
          <button
            type="button"
            onClick={() => setOpen(false)}
            className="mt-3 self-end rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
            style={{ color: "var(--text-secondary)" }}
          >
            {t("common.close")}
          </button>
        </div>
      )}

      {/* Widget de chat flotante — overlay independiente.
          Siempre montado: cerrarlo solo lo oculta, así AgentPanel conserva su
          estado (mensajes, job en curso) en vez de perderlo al desmontarse.
          Locked mode never mounts it. */}
      {!locked && (
      <div
        hidden={!open}
        className={`${open ? "flex" : "hidden"} fixed bottom-[15rem] md:bottom-[120px] right-6 z-[100] w-[440px] max-w-[calc(100vw-3rem)] max-h-[calc(100dvh-17rem)] md:max-h-[calc(100dvh-13rem)] overflow-hidden shadow-2xl rounded-2xl
          bg-[var(--bg-elevated)] text-[var(--text-primary)] flex-col border border-[var(--border-subtle)]`}
      >
          <header
            className="flex shrink-0 gap-2 border-b px-4 py-3 items-center justify-between"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <span
              className="grid size-7 shrink-0 place-items-center rounded-full"
              style={{
                background: "var(--surface-hover)",
                border: "1px solid var(--border-subtle)",
                color: "var(--accent-primary)",
              }}
            >
              <Sparkles size={15} />
            </span>

            <div className="min-w-0 flex-1">
              <h2
                className="truncate text-sm font-semibold leading-tight"
                style={{ color: "var(--text-primary)" }}
              >
                {t("productor.sidebarTitle")}
              </h2>
              <span
                className="mt-1 inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                style={{
                  background: STATUS_TONE[phase].background,
                  border: `1px solid ${STATUS_TONE[phase].border}`,
                  color: STATUS_TONE[phase].color,
                }}
                role="status"
                aria-live="polite"
              >
                <span
                  className={`size-1.5 rounded-full ${
                    phase === "analyzing" || phase === "producing"
                      ? "animate-pulse"
                      : ""
                  }`}
                  style={{ background: STATUS_TONE[phase].color }}
                />
                {t(`productor.status.${phase}`)}
              </span>
            </div>

            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label={t("common.close")}
              className="grid size-7 shrink-0 place-items-center rounded-lg border transition-colors
                hover:border-[var(--accent-primary)] hover:text-[var(--text-primary)]
                focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]"
              style={{
                background: "var(--surface-hover)",
                borderColor: "var(--border-subtle)",
                color: "var(--text-secondary)",
              }}
            >
              <X size={15} />
            </button>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto">
            <AgentPanel
              studio={studio}
              disabled={disabled}
              compact
              onPhaseChange={setPhase}
            />
          </div>
      </div>
      )}
    </>
  );
}
