"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { AlertCircle, CheckCircle2, Loader2, Lock } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { useTranslation } from "@/i18n/useTranslation";
import { createStrongPasswordSchema } from "../schemas/authSchemas";
import AuthCard, { authInputClass, authSubmitClass } from "./AuthCard";

type ResetFormData = { password: string; confirm: string };

/**
 * Sets a new password for the session opened by a recovery link
 * (/auth/confirm with type=recovery). Uses the same strength rules as the
 * register form.
 */
export default function ResetPasswordForm() {
  const { t } = useTranslation();
  const router = useRouter();
  const supabase = createClient();
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const schema = z
    .object({ password: createStrongPasswordSchema(t), confirm: z.string() })
    .refine((data) => data.password === data.confirm, {
      path: ["confirm"],
      message: t("auth.passwordsDontMatch", "Las contraseñas no coinciden"),
    });

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ResetFormData>({ resolver: zodResolver(schema) });

  const onSubmit = async ({ password }: ResetFormData) => {
    setErrorKey(null);
    try {
      const { error } = await supabase.auth.updateUser({ password });
      if (error) {
        const code = (error as { code?: string }).code ?? "";
        if (code === "same_password") setErrorKey("auth.resetPasswordSame");
        else if (code === "session_not_found" || /session missing/i.test(error.message)) {
          setErrorKey("auth.linkInvalid");
        } else setErrorKey("auth.resetPasswordFailed");
        return;
      }
      setDone(true);
      router.push("/");
      router.refresh();
    } catch {
      setErrorKey("auth.resetPasswordFailed");
    }
  };

  const field = (id: "password" | "confirm", labelKey: string, labelFallback: string) => (
    <div>
      <label htmlFor={`reset-${id}`} className="block text-[11px] font-medium text-[var(--text-secondary)] mb-1">
        {t(labelKey, labelFallback)}
      </label>
      <div className="relative">
        <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
        <input
          id={`reset-${id}`}
          type="password"
          autoComplete="new-password"
          {...register(id)}
          placeholder="••••••••"
          className={authInputClass(Boolean(errors[id]))}
        />
      </div>
      {errors[id] && <p className="text-[10px] text-red-400 mt-1 pl-1">{errors[id]?.message}</p>}
    </div>
  );

  return (
    <AuthCard
      title={t("auth.resetPasswordTitle", "Crea una nueva contraseña")}
      subtitle={t("auth.resetPasswordSubtitle", "Elige una contraseña segura para tu cuenta")}
    >
      {errorKey && (
        <div className="mb-2.5 p-2 rounded-xl border border-red-500/30 bg-red-500/10 text-red-400 text-[11px] flex items-start gap-2">
          <AlertCircle size={14} className="shrink-0 mt-0.5" />
          <span>
            {t(errorKey)}
            {errorKey === "auth.linkInvalid" && (
              <>
                {" "}
                <Link href="/forgot-password" className="underline text-[var(--accent-primary)]">
                  {t("auth.requestNewLink", "Pide un enlace nuevo")}
                </Link>
              </>
            )}
          </span>
        </div>
      )}
      {done && (
        <div className="mb-2.5 p-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-400 text-[11px] flex items-center gap-2">
          <CheckCircle2 size={14} className="shrink-0" />
          <span>{t("auth.resetPasswordDone")}</span>
        </div>
      )}
      <form onSubmit={handleSubmit(onSubmit)} className="space-y-2.5" noValidate>
        {field("password", "auth.newPasswordLabel", "Nueva contraseña")}
        {field("confirm", "auth.confirmPasswordLabel", "Confirma la contraseña")}
        <button type="submit" disabled={isSubmitting || done} className={authSubmitClass}>
          {isSubmitting ? (
            <Loader2 size={15} className="animate-spin" />
          ) : (
            <span>{t("auth.resetPasswordButton", "Guardar contraseña")}</span>
          )}
        </button>
      </form>
    </AuthCard>
  );
}
