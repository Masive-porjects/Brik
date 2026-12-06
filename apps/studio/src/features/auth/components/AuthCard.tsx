"use client";

import type { ReactNode } from "react";
import { motion } from "framer-motion";

/** Glass card shared by the password recovery screens (same look as the login card). */
export default function AuthCard({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 15 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35 }}
      className="w-full max-w-[390px] mx-auto p-5 sm:p-6 rounded-3xl border shadow-2xl backdrop-blur-2xl relative overflow-hidden"
      style={{
        background: "var(--bg-glass-elevated)",
        borderColor: "var(--border-strong)",
        boxShadow: "0 24px 60px -15px rgba(0,0,0,0.6), inset 0 1px 0 rgba(255,255,255,0.08)",
      }}
    >
      <div className="text-center mb-3">
        <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider mb-1.5 border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/10 text-[var(--accent-primary)]">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/brand/mascota-3d.webp" alt="Brik Logo" className="w-4 h-4 rounded-full object-contain" />
          Brik Studio
        </div>
        <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-[var(--text-primary)]">{title}</h1>
        <p className="text-xs text-[var(--text-secondary)] mt-0.5">{subtitle}</p>
      </div>
      {children}
    </motion.div>
  );
}

export const authInputClass = (hasError: boolean) =>
  `w-full pl-9 pr-3 py-1.5 text-xs rounded-xl border bg-[var(--surface-elevated)] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none transition-all ${
    hasError
      ? "border-red-500/50 focus:border-red-500"
      : "border-[var(--border-subtle)] focus:border-[var(--accent-primary)]"
  }`;

export const authSubmitClass =
  "w-full mt-1 py-2.5 px-4 rounded-xl font-semibold text-xs text-[var(--bg-base)] bg-[var(--accent-primary)] hover:brightness-110 active:scale-[0.99] transition-all flex items-center justify-center gap-2 shadow-lg shadow-[var(--accent-primary)]/20 disabled:opacity-50 disabled:pointer-events-none cursor-pointer";
