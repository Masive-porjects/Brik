import type { Metadata } from "next";
import AuthLayout from "@/features/auth/components/AuthLayout";
import ResetPasswordForm from "@/features/auth/components/ResetPasswordForm";

export const metadata: Metadata = {
  title: "Nueva contraseña | BrikMaster",
};

export default function ResetPasswordPage() {
  return (
    <AuthLayout>
      <ResetPasswordForm />
    </AuthLayout>
  );
}
