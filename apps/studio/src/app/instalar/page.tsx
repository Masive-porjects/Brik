import type { Metadata } from "next";
import AuthLayout from "@/features/auth/components/AuthLayout";
import InstallScreen from "@/presentation/components/install/InstallScreen";

export const metadata: Metadata = {
  title: "Instala la app",
  description: "Instala BrikMaster en tu celular o computadora como una app.",
  alternates: { canonical: "/instalar" },
};

export default function InstallPage() {
  return (
    <AuthLayout>
      <InstallScreen />
    </AuthLayout>
  );
}
