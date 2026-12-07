import type { Metadata } from "next";
import UsageReport from "@/features/usage-report/UsageReport";

export const metadata: Metadata = {
  title: "Uso del contenedor | BrikMaster",
  robots: { index: false, follow: false },
};

export default function UsageReportPage() {
  const month = new Date().toISOString().slice(0, 7);
  return <UsageReport initialMonth={month} />;
}
