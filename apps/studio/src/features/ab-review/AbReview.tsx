"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { ApiError } from "@/adapters/api/client";
import { useTranslation } from "@/i18n/useTranslation";
import { fetchAbBatch, sidesOf, type AbBatch } from "./api";

type Failure = "forbidden" | "signIn" | "notFound" | "error";

function failureOf(err: unknown): Failure {
  const code = err instanceof ApiError ? err.status : 0;
  if (code === 403) return "forbidden";
  if (code === 401) return "signIn";
  if (code === 404) return "notFound";
  return "error";
}

/**
 * The owner's blind comparison: each song in two or more versions (A, B, C…)
 * at the same loudness. Nothing on the page says which side is which; the
 * key is kept apart from the bucket.
 */
export default function AbReview({ batch }: { batch: string }) {
  const { t } = useTranslation();
  const [data, setData] = useState<AbBatch | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchInto = useCallback(
    (isCurrent: () => boolean) =>
      fetchAbBatch(batch)
        .then((next) => {
          if (!isCurrent()) return;
          setData(next);
          setFailure(null);
        })
        .catch((err: unknown) => {
          if (isCurrent()) setFailure(failureOf(err));
        })
        .finally(() => {
          if (isCurrent()) setLoading(false);
        }),
    [batch],
  );

  useEffect(() => {
    let current = true;
    void fetchInto(() => current);
    return () => {
      current = false;
    };
  }, [fetchInto]);

  const load = () => {
    setLoading(true);
    void fetchInto(() => true);
  };

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-4 px-4 py-8 text-[var(--text-primary)]">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{t("abReview.title")}</h1>
          <p className="text-sm text-[var(--text-secondary)]">{t("abReview.intro")}</p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] px-3 py-1.5 text-sm hover:bg-[var(--surface-hover)] disabled:opacity-50"
        >
          <RefreshCw size={14} aria-hidden className={loading ? "animate-spin" : ""} />
          <span>{t("abReview.reload")}</span>
        </button>
      </header>

      {failure && (
        <p role="alert" className="rounded-xl border border-[var(--accent-error)]/25 bg-[var(--accent-error)]/10 px-3 py-2 text-sm">
          {t(`abReview.${failure}`)}
        </p>
      )}

      {data && !failure && (
        <>
          <p className="text-xs text-[var(--text-muted)]">
            {t("abReview.expires", { minutes: Math.round(data.expires_in / 60) })}
          </p>
          <ol className="flex flex-col gap-3">
            {data.pairs.map((p) => (
              <li
                key={p.pair}
                data-testid="ab-pair"
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-elevated)] p-3"
              >
                <p className="mb-2 text-sm font-medium">
                  {p.pair}. {p.title}
                </p>
                <div className={`grid gap-2 ${sidesOf(p).length > 2 ? "sm:grid-cols-3" : "sm:grid-cols-2"}`}>
                  {sidesOf(p).map(({ side, url }) => (
                    <label key={side} className="flex flex-col gap-1 text-xs text-[var(--text-secondary)]">
                      <span className="font-semibold text-[var(--text-primary)]">{side}</span>
                      <audio controls preload="none" src={url} className="w-full" />
                    </label>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </main>
  );
}
