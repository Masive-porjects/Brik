import type { Metadata } from "next";
import AuthLayout from "@/features/auth/components/AuthLayout";
import ForgotPasswordForm from "@/features/auth/components/ForgotPasswordForm";

export const metadata: Metadata = {
  title: "Recupera tu contraseña | BrikMaster",
};

export default function ForgotPasswordPage() {
  return (
    <AuthLayout>
      <ForgotPasswordForm />
    </AuthLayout>
  );
}
