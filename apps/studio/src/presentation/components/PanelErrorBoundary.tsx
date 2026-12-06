"use client";

import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { useTranslation } from "@/i18n";

interface BoundaryProps {
  children: ReactNode;
  /** Names the panel in the console log, e.g. "player" or "stems". */
  panel: string;
}

interface BoundaryState {
  error: Error | null;
}

/**
 * Keeps one failing studio panel from taking the whole studio down. Without
 * it a render error reaches Next's root boundary, the layout (and the open
 * session) unmounts, and the page guard sends the user back to /upload.
 * The panel shows a short message and a retry button instead.
 */
export default class PanelErrorBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): BoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`[studio] the ${this.props.panel} panel failed:`, error, info.componentStack);
  }

  private retry = () => this.setState({ error: null });

  render() {
    if (this.state.error) return <PanelErrorFallback onRetry={this.retry} />;
    return this.props.children;
  }
}

export function PanelErrorFallback({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      className="w-full flex flex-col items-center gap-2 rounded-2xl p-3 text-center backdrop-blur-2xl"
      style={{ background: "var(--bg-glass-elevated)", border: "1px solid var(--border-subtle)" }}
    >
      <p className="flex items-center gap-1.5 text-[11px]" style={{ color: "var(--text-secondary)" }}>
        <AlertTriangle size={14} className="shrink-0 text-amber-400" />
        {t("studio.panelError")}
      </p>
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-[10px] font-semibold transition-colors hover:bg-[var(--accent-primary)] hover:text-[var(--bg-base)]"
        style={{
          background: "var(--surface-elevated)",
          border: "1px solid var(--accent-primary)",
          color: "var(--accent-primary)",
        }}
      >
        <RotateCcw size={12} />
        {t("studio.panelRetry")}
      </button>
    </div>
  );
}
