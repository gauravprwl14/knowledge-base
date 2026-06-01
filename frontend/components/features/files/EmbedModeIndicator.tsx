'use client';

/**
 * EmbedModeIndicator — banner/badge shown at the top of Files and Sources pages
 * to communicate the current embedding mode to the user.
 *
 * Embedding modes:
 *   "auto"   — Files are embedded automatically after scanning.
 *              Rendered as a green "Auto-embed: ON" badge.
 *   "manual" — Files are scanned but NOT embedded until the user selects them.
 *              Rendered as an amber informational banner.
 *
 * The component fetches its own data via GET /files/stats so it can be dropped
 * anywhere without the parent needing to provide the embeddingMode prop.
 * It is intentionally lightweight — a tiny query on mount, no polling.
 */

import * as React from 'react';
import { CheckCircle2, Info, Loader2 } from 'lucide-react';
import { filesApi } from '@/lib/api/files';
import type { EmbeddingMode, FileStatsDto } from '@/lib/api/files';
import { ApiError } from '@/lib/api/client';

// ---------------------------------------------------------------------------
// Pure presentational sub-component
// ---------------------------------------------------------------------------

/**
 * EmbedModeBanner — the presentational layer.
 * Accepts embeddingMode directly so it can be used in tests / Storybook
 * without a real API.
 */
export interface EmbedModeBannerProps {
  embeddingMode: EmbeddingMode;
  /** Optional additional stats to surface (total, pending count). */
  stats?: FileStatsDto;
  className?: string;
}

/**
 * Renders the correct banner variant for the given embedding mode.
 */
export function EmbedModeBanner({ embeddingMode, stats, className }: EmbedModeBannerProps) {
  if (embeddingMode === 'auto') {
    return (
      <div
        className={[
          'inline-flex items-center gap-2 rounded-full bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-400',
          className,
        ]
          .filter(Boolean)
          .join(' ')}
        role="status"
        aria-label="Embedding mode: automatic. Files are embedded immediately after scanning."
        data-testid="embed-mode-banner-auto"
      >
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Auto-embed: ON
        {stats && (
          // Show a brief embedded / total count when stats are available
          <span className="ml-1 font-normal text-emerald-400/70">
            ({(stats.byStatus?.INDEXED ?? 0).toLocaleString()} / {stats.total.toLocaleString()} embedded)
          </span>
        )}
      </div>
    );
  }

  // Manual mode — show a more prominent amber banner because it is a call to
  // action: the user must select files and click Embed to process them.
  const pendingCount = stats
    ? (stats.byStatus?.PENDING ?? 0)
    : null;

  return (
    <div
      className={[
        'flex items-start gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      role="status"
      aria-label="Embedding mode: manual. Files will not be embedded until you select and embed them."
      data-testid="embed-mode-banner-manual"
    >
      <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
      <div className="flex flex-col gap-0.5">
        <p className="text-sm font-semibold text-amber-300">
          Manual embed mode
        </p>
        <p className="text-xs text-amber-400/80">
          Files are shown but{' '}
          <strong className="font-semibold text-amber-300">not embedded</strong>{' '}
          until you select them and click &ldquo;Embed&rdquo;.
          {pendingCount !== null && pendingCount > 0 && (
            <span className="ml-1">
              {pendingCount.toLocaleString()} {pendingCount === 1 ? 'file' : 'files'} pending.
            </span>
          )}
        </p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Container — fetches stats, then renders banner
// ---------------------------------------------------------------------------

export interface EmbedModeIndicatorProps {
  /** Optional extra className for layout placement. */
  className?: string;
}

/**
 * EmbedModeIndicator — fetches GET /files/stats and renders the appropriate
 * banner for the current embedding mode.
 *
 * Shows nothing while loading (to avoid layout shift) and silently hides on
 * error — the indicator is informational and must not break the page.
 */
export function EmbedModeIndicator({ className }: EmbedModeIndicatorProps) {
  const [stats, setStats] = React.useState<FileStatsDto | null>(null);
  const [isLoading, setIsLoading] = React.useState(true);
  // Error is intentionally discarded — the banner is non-critical UI
  const [fetchFailed, setFetchFailed] = React.useState(false);

  React.useEffect(() => {
    let cancelled = false;
    setIsLoading(true);

    filesApi
      .getFileStats()
      .then((data) => {
        if (!cancelled) setStats(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          // Log in dev, silently hide in prod — indicator is non-critical
          if (process.env.NODE_ENV !== 'production') {
            const msg = err instanceof ApiError ? err.message : String(err);
            // Intentional: use console.warn not console.log — DevTools warning
            // level is appropriate for a degraded-gracefully path.
            console.warn('[EmbedModeIndicator] Failed to fetch file stats:', msg);
          }
          setFetchFailed(true);
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  // Loading — render an invisible placeholder to prevent layout shift
  if (isLoading) {
    return (
      <div
        className={['inline-flex items-center gap-2 h-7 px-3 opacity-40', className]
          .filter(Boolean)
          .join(' ')}
        aria-hidden="true"
        data-testid="embed-mode-indicator-loading"
      >
        <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-500" aria-hidden="true" />
        <span className="text-xs text-slate-500">Loading…</span>
      </div>
    );
  }

  // Error or no data — hide silently
  if (fetchFailed || !stats) {
    return null;
  }

  return (
    <EmbedModeBanner
      embeddingMode={stats.embeddingMode}
      stats={stats}
      className={className}
    />
  );
}
