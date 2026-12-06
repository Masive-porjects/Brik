"use client";

import { useState } from "react";
import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ArrowLeft, CheckCircle2, Loader2, Mail } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { passwordResetRedirect } from "@/lib/auth/authRedirects";
import { useTranslation } from "@/i18n/useTranslation";
import { createEmailSchema } from "../schemas/authSchemas";
import AuthCard, { authInputClass, authSubmitClass } from "./AuthCard";

/**
 * Asks Supabase to email a password-reset link. The link goes to
 * /auth/confirm on this origin (token_hash + verifyOtp), so it works from any
 * browser or device. The answer never says whether the account exists.
 */
export default function ForgotPasswordForm() {
  const { t } = useTranslation();
  const [sent, setSent] = useState(false);
  const supabase = createClient();

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<{ email: string }>({
    resolver: zodResolver(z.object({ email: createEmailSchema(t) })),
  });

  const onSubmit = async ({ email }: { email: string }) => {
    try {
      await supabase.auth.resetPasswordForEmail(email, { redirectTo: passwordResetRedirect() });
    } catch {
      // Same answer either way: never reveal whether the account exists.
    }
    setSent(true);
  };

  return (
    <AuthCard
      title={t("auth.forgotPasswordTitle", "Recupera tu contraseña")}
      subtitle={t("auth.forgotPasswordSubtitle", "Te enviaremos un enlace para crear una nueva contraseña")}
    >
      {sent ? (
        <div className="mb-2.5 p-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-400 text-[11px] flex items-center gap-2">
          <CheckCircle2 size={14} className="shrink-0" />
          <span>{t("auth.forgotPasswordSent")}</span>
        </div>
      ) : (
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-2.5" noValidate>
          <div>
            <label htmlFor="forgot-email" className="block text-[11px] font-medium text-[var(--text-secondary)] mb-1">
              {t("auth.emailLabel", "Correo Electrónico")}
            </label>
            <div className="relative">
              <Mail size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                id="forgot-email"
                type="email"
                autoComplete="email"
                {...register("email")}
                placeholder="producer@brik.audio"
                className={authInputClass(Boolean(errors.email))}
              />
            </div>
            {errors.email && <p className="text-[10px] text-red-400 mt-1 pl-1">{errors.email.message}</p>}
          </div>
          <button type="submit" disabled={isSubmitting} className={authSubmitClass}>
            {isSubmitting ? (
              <Loader2 size={15} className="animate-spin" />
            ) : (
              <span>{t("auth.forgotPasswordButton", "Enviar enlace")}</span>
            )}
          </button>
        </form>
      )}

      <div className="mt-3 pt-3 border-t border-[var(--border-subtle)] text-center">
        <Link
          href="/login"
          className="inline-flex items-center gap-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
        >
          <ArrowLeft size={12} />
          <span>{t("auth.backToLogin", "Volver a iniciar sesión")}</span>
        </Link>
      </div>
    </AuthCard>
  );
}
