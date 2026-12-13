"use client";

import {
  cloneElement,
  useEffect,
  useState,
  type KeyboardEvent,
  type ReactElement,
  type SyntheticEvent,
} from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Lock } from "lucide-react";

import { useTranslation } from "@/i18n";

/** How long the "premium users only" notice stays on screen. */
const NOTICE_MS = 2500;

interface LockableProps {
  onClick?: (event: never) => void;
  onKeyDown?: (event: never) => void;
  className?: string;
  disabled?: boolean;
  href?: string;
  download?: string | boolean;
  role?: string;
  tabIndex?: number;
  "aria-disabled"?: boolean;
}

interface PremiumLockProps {
  /** Locked for a common user: the control shows, disabled, and downloads nothing. */
  locked: boolean;
  /** One download control: a button or a download link. */
  children: ReactElement<LockableProps>;
}

/**
 * Keeps a download control visible for a common user but locked
 * (album-mix-master-steps S5): a click or Enter/Space downloads nothing and
 * shows a short "premium users only" notice. Unlocked, the control is
 * returned untouched. This only gates the UI; the backend enforces the rule.
 */
export function PremiumLock({ locked, children }: PremiumLockProps) {
  const { t } = useTranslation();
  // 0 = hidden; each click bumps it, so a click while shown restarts the timer.
  const [shown, setShown] = useState(0);
  const visible = shown > 0;

  useEffect(() => {
    if (!shown) return;
    const timer = setTimeout(() => setShown(0), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [shown]);

  if (!locked) return children;

  const showNotice = (event: SyntheticEvent) => {
    event.preventDefault();
    event.stopPropagation();
    setShown((count) => count + 1);
  };

  const isLink = children.props.href !== undefined;
  const control = cloneElement(children, {
    onClick: showNotice as never,
    onKeyDown: ((event: KeyboardEvent) => {
      if (event.key === "Enter" || event.key === " ") showNotice(event);
    }) as never,
    // A disabled button fires no click: keep it enabled and say it is disabled.
    disabled: false,
    "aria-disabled": true,
    className: `${children.props.className ?? ""} cursor-not-allowed opacity-50`,
    // A link would still download: drop its URL and keep it reachable as a button.
    ...(isLink ? { href: undefined, download: undefined, role: "button", tabIndex: 0 } : {}),
  });

  return (
    <>
      {control}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed bottom-6 left-1/2 z-[300] -translate-x-1/2"
      >
        <AnimatePresence>
          {visible && (
            <motion.p
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 8 }}
              transition={{ duration: 0.18 }}
              className="flex items-center gap-2 whitespace-nowrap rounded-full border border-[var(--border-subtle)] bg-[var(--bg-glass-elevated)] px-4 py-2 text-xs font-medium text-[var(--text-primary)] shadow-lg backdrop-blur-2xl"
            >
              <Lock size={13} className="text-[var(--accent-primary)]" aria-hidden="true" />
              {t("access.premiumOnly")}
            </motion.p>
          )}
        </AnimatePresence>
      </div>
    </>
  );
}
