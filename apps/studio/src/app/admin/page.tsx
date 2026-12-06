import type { Metadata } from "next";
import { AdminDashboard } from "@/features/admin";

export const metadata: Metadata = {
  title: "Admin Panel | BrikMaster",
  description: "Panel de administración y gestión de roles de usuarios en BrikMaster",
};

export default function AdminPage() {
  return <AdminDashboard />;
}
