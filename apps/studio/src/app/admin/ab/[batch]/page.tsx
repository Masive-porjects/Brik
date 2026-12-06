import type { Metadata } from "next";
import AbReview from "@/features/ab-review/AbReview";

export const metadata: Metadata = {
  title: "Comparación a ciegas | BrikMaster",
  robots: { index: false, follow: false },
};

export default async function AbReviewPage({ params }: { params: Promise<{ batch: string }> }) {
  const { batch } = await params;
  return <AbReview batch={batch} />;
}
