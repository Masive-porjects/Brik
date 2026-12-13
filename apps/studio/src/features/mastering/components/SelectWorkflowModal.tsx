"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  SlidersHorizontal,
  Sparkles,
  Lock,
  ArrowRight,
  CheckCircle2,
  X,
  Loader2,
} from "lucide-react";
import { useTranslation } from "@/i18n/useTranslation";
import { GhostIcon } from "@/presentation/components/ThemeToggle";
import { MusicNote } from "@/presentation/components/Player";
import { useBrikFeatures } from "@/features/brik-ai/useBrikFeatures";
import { useAuth } from "@/features/auth";
import { useHasFullAccess } from "@/features/auth/hooks/useHasFullAccess";

interface SelectWorkflowModalProps {
  isOpen: boolean;
  trackTitle?: string;
  onConfirm: (mode: "manual" | "ai") => void;
  onClose?: () => void;
  canDismiss?: boolean;
  isLoading?: boolean;
}

export default function SelectWorkflowModal({
  isOpen,
  trackTitle,
  onConfirm,
  onClose,
  canDismiss = false,
  isLoading = false,
}: SelectWorkflowModalProps) {
  const { t } = useTranslation();
  const [selectedMode, setSelectedMode] = useState<"manual" | "ai">("manual");
  // Tapping the locked AI card shows the reason as a visible notice instead of
  // silently ignoring the tap.
  const [lockNotice, setLockNotice] = useState(false);

  // Bloque 5: the second option is "Brik IA te recomienda", available to every
  // user wherever BRIK_AI_RECOMMEND is on; elsewhere the locked card stays.
  const brikFeatures = useBrikFeatures();
  const brikEnabled = brikFeatures.brik_ai_recommend;
  // The proposal is kept on the project, so a guest (no project) is asked
  // to sign in instead of landing in a studio without the card.
  const { user } = useAuth();
  const needsAccount = brikEnabled && !user;
  // While the flags load or when they cannot be read, the second option is
  // Brik IA, not the old "Próximamente" card.
  const brikPending = !brikFeatures.loaded || brikFeatures.failed;
  const brikCopy = needsAccount || brikPending;
  const lockedBadgeKey = needsAccount
    ? "workflow.brikAccountBadge"
    : !brikFeatures.loaded
      ? "workflow.brikLoadingBadge"
      : "workflow.brikUnavailableBadge";
  // Brik IA is for admins only (role gating S2): a signed-in common user is
  // not offered the second option at all.
  const hasFullAccess = useHasFullAccess();
  const aiHiddenForRole = Boolean(user) && !hasFullAccess;
  const aiModeDisabled = !brikEnabled || !user || aiHiddenForRole;

  // Título para el botón de confirmación según el estado del usuario
  const buttonTitle = aiModeDisabled && !aiHiddenForRole
    ? t("workflow.aiTitle", "Asistente IA Autónomo") + " - " + t("workflow.lockedNoticeMessage", "Módulo actualmente apagado: La red de inferencia acústica se integrará en la fase de Agentes Inteligentes.")
    : t("workflow.continueManual", "Continuar al Estudio en Modo Manual");

  // Locked card copy: the card stays VISIBLE for a signed-in common user
  // (aiHiddenForRole) so the AI entry point is discoverable, and explains that
  // it needs an admin account instead of disappearing.
  const lockedBadge = aiHiddenForRole
    ? t("workflow.brikAdminBadge", "Solo administradores")
    : brikCopy
      ? t(lockedBadgeKey)
      : t("workflow.lockedBadge", "Próximamente • Fase 6");
  const lockedTitle = aiHiddenForRole
    ? t("workflow.brikTitle", "Brik IA te recomienda")
    : brikCopy
      ? t("workflow.brikTitle")
      : t("workflow.aiTitle", "Asistente IA Autónomo");
  const lockedDescription =
    aiHiddenForRole || brikCopy
      ? t("workflow.brikDescription")
      : t(
          "workflow.aiDescription",
          "Un agente neural analiza el espectro sonoro, densidad armónica y rango dinámico para aplicar sugerencias de ecualización y loudness LUFS de forma automatizada.",
        );
  const lockedNoticeTitle = aiHiddenForRole
    ? t("workflow.brikAdminTitle", "Función para administradores")
    : needsAccount
      ? t("workflow.brikAccountTitle")
      : brikPending
        ? t("workflow.brikPendingTitle")
        : t("workflow.lockedNoticeTitle", "Módulo actualmente apagado:");
  const lockedNoticeBody = aiHiddenForRole
    ? t("access.aiAdminOnly")
    : needsAccount
      ? t("workflow.brikAccountMessage")
      : brikPending
        ? t(brikFeatures.failed ? "brik.unavailable" : "workflow.brikLoadingMessage")
        : t(
            "workflow.lockedNoticeMessage",
            "La red de inferencia acústica se integrará en la fase de Agentes Inteligentes. Todo el flujo actual opera con precisión analógica en Modo Manual.",
          );
  const lockedStatus = aiHiddenForRole
    ? t("workflow.statusAdminOnly", "Requiere cuenta de administrador")
    : needsAccount
      ? t("workflow.brikAccountStatus")
      : brikPending
        ? t("workflow.brikPendingStatus")
        : t("workflow.statusLocked", "Bloqueado en esta versión");

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="workflow-modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.22, ease: "easeOut" }}
          className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-3 sm:p-4 backdrop-blur-2xl bg-black/80"
          role="dialog"
          aria-modal="true"
          aria-labelledby="select-workflow-title"
        >
          <motion.div
            key="workflow-modal-card"
            initial={{ scale: 0.94, opacity: 0, y: 16 }}
            animate={{ scale: 1, opacity: 1, y: 0 }}
            exit={{ scale: 0.94, opacity: 0, y: 16 }}
            transition={{ duration: 0.26, ease: [0.16, 1, 0.3, 1] }}
            className="relative flex flex-col w-full max-w-2xl max-h-[calc(100dvh-1.5rem)] rounded-3xl border overflow-x-hidden overflow-y-auto p-5 sm:p-6 shadow-2xl"
            style={{
              background:
                "linear-gradient(135deg, rgba(26, 32, 34, 0.96) 0%, rgba(14, 18, 19, 0.98) 100%)",
              borderColor: "rgba(255, 255, 255, 0.12)",
              boxShadow:
                "0 36px 90px -15px rgba(0, 0, 0, 0.95), 0 0 0 1px rgba(255, 255, 255, 0.05), inset 0 1px 0 rgba(255, 255, 255, 0.15)",
            }}
          >
            {/* Ambient Mystical Light Gradients */}
            <div
              className="pointer-events-none absolute -top-24 -left-20 size-64 rounded-full blur-3xl opacity-20"
              style={{ background: "var(--accent-primary)" }}
              aria-hidden="true"
            />
            <div
              className="pointer-events-none absolute -bottom-24 -right-20 size-64 rounded-full blur-3xl opacity-15"
              style={{ background: "var(--accent-secondary)" }}
              aria-hidden="true"
            />

            {/* Ambient Brik Floating Notes & Ghost Mascot Accent */}
            <div className="pointer-events-none absolute top-4 right-16 opacity-25" aria-hidden="true">
              <MusicNote color="#4ecdc4" size={14} />
            </div>
            <div className="pointer-events-none absolute bottom-4 left-6 opacity-20" aria-hidden="true">
              <MusicNote color="#ff5a5f" size={12} />
            </div>
            <div className="pointer-events-none absolute top-12 left-5 opacity-15" aria-hidden="true">
              <GhostIcon size={18} />
            </div>

            {/* Close button if dismissible */}
            {canDismiss && onClose && (
              <button
                type="button"
                onClick={onClose}
                className="absolute top-5 right-5 p-2 rounded-full text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] transition-all cursor-pointer"
                aria-label={t("common.close", "Cerrar")}
              >
                <X size={18} />
              </button>
            )}

            {/* Header */}
            <div className="relative z-10 text-center mb-4">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-[10px] font-bold uppercase tracking-wider bg-[var(--surface-elevated)] border border-[var(--border-subtle)] text-[var(--accent-primary)] mb-2 shadow-sm">
                <span className="text-[var(--accent-primary)]">
                  <GhostIcon size={14} />
                </span>
                <span>{t("workflow.stepBadge", "Configuración de Flujo")}</span>
                <span className="opacity-70 animate-bounce">
                  <MusicNote color="#4ecdc4" size={10} />
                </span>
              </div>

              <h2
                id="select-workflow-title"
                className="text-xl sm:text-2xl font-extrabold text-[var(--text-primary)] tracking-tight mb-1"
              >
                {t("workflow.title", "¿Cómo deseas trabajar esta pista?")}
              </h2>

              {trackTitle && (
                <p className="text-xs text-[var(--text-muted)] truncate max-w-md mx-auto mb-1">
                  <span className="text-[var(--text-secondary)] font-medium">Track:</span> {trackTitle}
                </p>
              )}

              <p className="text-xs sm:text-sm text-[var(--text-secondary)] max-w-lg mx-auto font-light leading-relaxed">
                {t(
                  "workflow.subtitle",
                  "Elige la modalidad de masterización. Podrás cambiar entre perfiles analógicos una vez ingreses a la consola."
                )}
              </p>
            </div>

            {/* Options Grid */}
            <div className="relative z-10 grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Option 1: Manual Mode (Active) */}
              <div
                onClick={() => setSelectedMode("manual")}
                role="radio"
                aria-checked={selectedMode === "manual"}
                tabIndex={0}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setSelectedMode("manual")}
                className={`relative flex flex-col justify-between p-4 rounded-2xl border transition-all duration-300 cursor-pointer text-left ${selectedMode === "manual" ? "bg-[var(--surface-elevated)]/90 border-[var(--accent-primary)] shadow-[0_0_24px_rgba(98,126,132,0.25)] ring-1 ring-[var(--accent-primary)]" : "bg-[var(--surface-elevated)]/50 border-[var(--border-strong)] hover:border-[var(--border-strong)] opacity-100"}`}
              >
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <div className="size-9 rounded-xl flex items-center justify-center bg-[var(--accent-primary)]/15 border border-[var(--accent-primary)]/30 text-[var(--accent-primary)]">
                      <SlidersHorizontal size={20} />
                    </div>

                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider bg-emerald-500/15 border border-emerald-500/30 text-emerald-400">
                      <CheckCircle2 size={11} />
                      <span>{t("workflow.activeBadge", "Disponible")}</span>
                    </span>
                  </div>

                  <h3 className="text-base font-bold text-[var(--text-primary)] mb-1 flex items-center gap-2">
                    <span>{t("workflow.manualTitle", "Modo Manual")}</span>
                    <span className="text-[10px] font-semibold text-[var(--accent-primary)] uppercase tracking-wider">
                      ({t("workflow.fullControl", "Control Total")})
                    </span>
                  </h3>

                  <p className="text-xs text-[var(--text-secondary)] leading-relaxed mb-3">
                    {t(
                      "workflow.manualDescription",
                      "Tendrás acceso completo a la cadena DSP de mastering: ecualización, compresión, saturación, limitador True-Peak y campo estéreo. El balance final responde 100% a tus decisiones y criterio acústico."
                    )}
                  </p>

                  <ul className="space-y-1.5 text-[11px] text-[var(--text-muted)] border-t border-white/5 pt-3">
                    <li className="flex items-center gap-1.5 text-emerald-400/90 font-medium">
                      <span className="size-1 rounded-full bg-emerald-400" />
                      <span>{t("workflow.manualBenefit1", "Control quirúrgico y presets de género")}</span>
                    </li>
                    <li className="flex items-center gap-1.5 text-[var(--text-secondary)]">
                      <span className="size-1 rounded-full bg-[var(--accent-primary)]" />
                      <span>{t("workflow.manualBenefit2", "Monitoreo A/B en tiempo real")}</span>
                    </li>
                    <li className="flex items-center gap-1.5 text-[var(--text-secondary)]">
                      <span className="size-1 rounded-full bg-[var(--accent-primary)]" />
                      <span>{t("workflow.manualBenefit3", "Historial de borradores automáticos")}</span>
                    </li>
                  </ul>
                </div>
              </div>

              {/* Option 2: AI Assistant Mode */}
              {!aiModeDisabled && (
                <div
                  onClick={() => setSelectedMode("ai")}
                  role="radio"
                  aria-checked={selectedMode === "ai"}
                  tabIndex={0}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setSelectedMode("ai")}
                  className={`relative flex flex-col justify-between p-4 rounded-2xl border transition-all duration-300 cursor-pointer text-left ${selectedMode === "ai" ? "bg-[var(--surface-elevated)]/90 border-[var(--accent-primary)] shadow-[0_0_24px_rgba(98,126,132,0.25)] ring-1 ring-[var(--accent-primary)]" : "bg-[var(--surface-elevated)]/50 border-[var(--border-strong)] hover:border-[var(--border-strong)] opacity-100"}`}
                >
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <div className="size-9 rounded-xl flex items-center justify-center bg-[var(--accent-primary)]/20 border border-[var(--accent-primary)]/30 text-[var(--accent-primary)]">
                        <Sparkles size={20} />
                      </div>

                      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider bg-emerald-500/20 border border-emerald-500/30 text-emerald-400">
                        <CheckCircle2 size={11} />
                        <span>{t("workflow.brikBadge", "Disponible")}</span>
                      </span>
                    </div>

                    <h3 className="text-base font-bold text-[var(--text-primary)] mb-1 flex items-center gap-2">
                      <span>{t("workflow.brikTitle", "Brik IA te recomienda")}</span>
                    </h3>

                    <p className="text-xs text-[var(--text-secondary)] leading-relaxed mb-3">
                      {t("workflow.brikDescription")}
                    </p>

                    <ul className="space-y-1.5 text-[11px] text-[var(--text-muted)] border-t border-white/5 pt-3">
                      <li className="flex items-center gap-1.5 text-emerald-400/90 font-medium">
                        <span className="size-1 rounded-full bg-emerald-400" />
                        <span>{t("workflow.brikBenefit1")}</span>
                      </li>
                      <li className="flex items-center gap-1.5 text-[var(--text-secondary)]">
                        <span className="size-1 rounded-full bg-[var(--accent-primary)]" />
                        <span>{t("workflow.brikBenefit2")}</span>
                      </li>
                      <li className="flex items-center gap-1.5 text-[var(--text-secondary)]">
                        <span className="size-1 rounded-full bg-[var(--accent-primary)]" />
                        <span>{t("workflow.brikBenefit3")}</span>
                      </li>
                    </ul>
                  </div>
                </div>
              )}

              {/* Option 2 (locked): AI off, guest, flags still loading, or a
                  signed-in common user (role gating S2). It stays VISIBLE so
                  the entry point is discoverable, and tapping it shows why it
                  is unavailable instead of silently doing nothing. */}
              {aiModeDisabled && (
                <div
                  onClick={() => setLockNotice(true)}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setLockNotice(true)}
                  role="button"
                  tabIndex={0}
                  aria-disabled={true}
                  aria-label={lockedTitle}
                  className="relative flex flex-col justify-between p-4 rounded-2xl border border-white/5 bg-[var(--surface-elevated)]/20 opacity-60 text-left cursor-not-allowed select-none"
                >
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <div className="size-9 rounded-xl flex items-center justify-center bg-white/5 border border-white/10 text-[var(--text-muted)]">
                        <Sparkles size={20} />
                      </div>

                      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider bg-white/5 border border-white/10 text-[var(--text-muted)]">
                        <Lock size={10} />
                        <span>{lockedBadge}</span>
                      </span>
                    </div>

                    <h3 className="text-base font-bold text-[var(--text-muted)] mb-1 flex items-center gap-2">
                      <span>{lockedTitle}</span>
                    </h3>

                    <p className="text-xs text-[var(--text-muted)] leading-relaxed mb-3">
                      {lockedDescription}
                    </p>

                    <div className="p-2.5 rounded-xl bg-black/30 border border-white/5 text-[11px] text-[var(--text-muted)] leading-relaxed">
                      <span className="font-semibold text-amber-400/90 block mb-0.5">
                        {lockedNoticeTitle}
                      </span>
                      <span>{lockedNoticeBody}</span>
                    </div>
                  </div>

                  <div className="mt-4 pt-3 flex items-center justify-between border-t border-white/5">
                    <span className="text-[10px] text-[var(--text-muted)] uppercase tracking-wider">
                      {lockedStatus}
                    </span>
                    <Lock size={13} className="text-[var(--text-muted)]" />
                  </div>
                </div>
              )}


              {/* Tap feedback on the locked card: the reason, announced. */}
              <AnimatePresence>
                {lockNotice && aiModeDisabled && (
                  <motion.div
                    role="alert"
                    initial={{ opacity: 0, y: -6 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    className="relative z-10 col-span-full -mt-2 mb-1 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] leading-relaxed text-amber-300"
                  >
                    {lockedNoticeTitle} {lockedNoticeBody}
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Action Button */}
              <div className="relative z-10 col-span-full flex flex-col sm:flex-row items-center justify-end gap-3 pt-3 border-t border-white/5">
                {canDismiss && onClose && (
                  <button
                    type="button"
                    onClick={onClose}
                    className="w-full sm:w-auto px-5 py-2.5 rounded-xl font-medium text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] transition-all cursor-pointer"
                  >
                    {t("common.cancel", "Cancelar")}
                  </button>
                )}

                <button
                  type="button"
                  disabled={isLoading}
                  onClick={() => onConfirm(selectedMode === "ai" && !aiModeDisabled ? "ai" : "manual")}
                  className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-2.5 rounded-xl font-bold text-xs bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] text-[var(--text-on-accent)] shadow-[0_4px_20px_rgba(98,126,132,0.35)] transition-all hover:scale-[1.02] active:scale-[0.98] cursor-pointer disabled:opacity-85 disabled:cursor-wait"
                  title={buttonTitle}
                >
                  {isLoading ? (
                    <>
                      <Loader2 size={15} className="animate-spin" />
                      <span>{t("workflow.enteringStudio", "Ingresando a la Consola...")}</span>
                    </>
                  ) : (
                    <>
                      <span>{t(selectedMode === "ai" && !aiModeDisabled ? "workflow.continueBrik" : "workflow.continueManual")}</span>
                      <ArrowRight size={15} />
                    </>
                  )}
                </button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}