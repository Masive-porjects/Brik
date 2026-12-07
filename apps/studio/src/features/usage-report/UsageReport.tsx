"use client";

import { useEffect, useState } from "react";
import { ApiError } from "@/adapters/api/client";
import { useTranslation } from "@/i18n/useTranslation";
import { fetchUsage, type UsageReportData } from "./api";

type Failure = "forbidden" | "signIn" | "error";

function failureOf(err: unknown): Failure {
  const code = err instanceof ApiError ? err.status : 0;
  if (code === 403) return "forbidden";
  if (code === 401) return "signIn";
  return "error";
}

/** Container seconds per user and job type for one month (beta pricing input). */
export default function UsageReport({ initialMonth }: { initialMonth: string }) {
  const { t } = useTranslation();
  const [month, setMonth] = useState(initialMonth);
  const [data, setData] = useState<UsageReportData | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);

  useEffect(() => {
    let current = true;
    fetchUsage(month)
      .then((next) => {
        if (!current) return;
        setData(next);
        setFailure(null);
      })
      .catch((err: unknown) => {
        if (current) setFailure(failureOf(err));
      });
    return () => {
      current = false;
    };
  }, [month]);

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-4 px-4 py-8 text-[var(--text-primary)]">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{t("usageReport.title")}</h1>
          <p className="text-sm text-[var(--text-secondary)]">{t("usageReport.intro")}</p>
        </div>
        <label className="flex flex-col gap-1 text-xs text-[var(--text-secondary)]">
          <span>{t("usageReport.month")}</span>
          <input
            type="month"
            value={month}
            onChange={(e) => e.target.value && setMonth(e.target.value)}
            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-elevated)] px-2 py-1 text-sm text-[var(--text-primary)]"
          />
        </label>
      </header>

      {failure && (
        <p role="alert" className="rounded-xl border border-[var(--accent-error)]/25 bg-[var(--accent-error)]/10 px-3 py-2 text-sm">
          {t(`usageReport.${failure}`)}
        </p>
      )}

      {data && !failure && data.rows.length === 0 && (
        <p className="text-sm text-[var(--text-secondary)]">{t("usageReport.empty")}</p>
      )}

      {data && !failure && data.rows.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-[var(--text-secondary)]">
            <tr>
              <th className="py-1 pr-3 font-medium">{t("usageReport.user")}</th>
              <th className="py-1 pr-3 font-medium">{t("usageReport.kind")}</th>
              <th className="py-1 pr-3 text-right font-medium">{t("usageReport.jobs")}</th>
              <th className="py-1 pr-3 text-right font-medium">{t("usageReport.seconds")}</th>
              <th className="py-1 text-right font-medium">{t("usageReport.auto")}</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={`${r.user_id}-${r.kind}`} data-testid="usage-row" className="border-t border-[var(--border-subtle)]">
                <td className="py-1 pr-3 font-mono text-xs">{r.user_id ?? t("usageReport.noUser")}</td>
                <td className="py-1 pr-3">{t(`usageReport.kinds.${r.kind}`)}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{r.jobs}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{r.seconds}</td>
                <td className="py-1 text-right tabular-nums text-[var(--text-secondary)]" data-testid="usage-auto">
                  {r.auto_jobs > 0 ? t("usageReport.autoValue", { jobs: r.auto_jobs, seconds: r.auto_seconds }) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr data-testid="usage-total" className="border-t border-[var(--border-strong)] font-semibold">
              <td className="py-1 pr-3" colSpan={3}>
                {t("usageReport.total")}
              </td>
              <td className="py-1 pr-3 text-right tabular-nums">{data.total_seconds}</td>
              <td />
            </tr>
          </tfoot>
        </table>
      )}
    </main>
  );
}
