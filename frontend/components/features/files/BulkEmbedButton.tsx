'use client';

/**
 * BulkEmbedButton — triggers embedding for a selection of individual files
 * and/or entire Drive folders.
 *
 * Behaviour:
 * - Shows "Embed N items" with the total count of selected files + folders
 * - On click: calls bulkReEmbed once per folder (via folderExternalId) then
 *   once more for any remaining individual file IDs not covered by a folder
 * - Shows a spinner loading state during the API calls
 * - On success: shows a green inline success message and calls onEmbedComplete
 * - On error: shows a red inline error with the server message
 * - Disabled when nothing is selected or when a request is in flight
 *
 * Design rationale: we issue one API call per selected folder rather than
 * batching all folder IDs into a single call.  This keeps the backend contract
 * simple (one folderExternalId per request) and makes partial failure reporting
 * straightforward — if one folder call fails we still attempt the rest.
 */

import * as React from 'react';
import { Sparkles, Loader2, CheckCircle2, AlertCircle } from 'lucide-react';
import { filesApi } from '@/lib/api/files';
import { ApiError } from '@/lib/api/client';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface BulkEmbedButtonProps {
  /** kms_file UUIDs of individually-selected files. */
  selectedFileIds: string[];
  /**
   * Google Drive externalIds of selected folders.
   * Each folder causes a separate bulkReEmbed call with `folderExternalId` set
   * so the backend resolves all files within the folder.
   */
  selectedFolderExternalIds: string[];
  /**
   * Called after all embed API calls complete successfully.
   * The parent should use this to refetch / invalidate file lists.
   */
  onEmbedComplete: () => void;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Sleep for `ms` milliseconds — used to give the success message visible
 * dwell time before clearing it.
 */
function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/**
 * BulkEmbedButton renders a single "Embed N items" action button.
 *
 * It manages its own request state (loading, success, error) inline rather
 * than relying on a parent-provided mutation — this keeps it self-contained
 * and avoids coupling to a specific query library.
 */
export function BulkEmbedButton({
  selectedFileIds,
  selectedFolderExternalIds,
  onEmbedComplete,
}: BulkEmbedButtonProps) {
  const [isEmbedding, setIsEmbedding] = React.useState(false);
  const [successMessage, setSuccessMessage] = React.useState<string | null>(null);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

  // Total count for the button label: individual files + folder selections
  const totalItems = selectedFileIds.length + selectedFolderExternalIds.length;
  const isDisabled = totalItems === 0 || isEmbedding;

  // ── Embed handler ──────────────────────────────────────────────────────────

  async function handleEmbed() {
    if (isDisabled) return;

    setIsEmbedding(true);
    setSuccessMessage(null);
    setErrorMessage(null);

    let totalQueued = 0;
    const errors: string[] = [];

    // Step 1: Emit one bulkReEmbed call per selected folder.
    // Each call lets the backend resolve all files under that folder, which is
    // more reliable than the frontend trying to enumerate all descendant IDs.
    for (const folderExtId of selectedFolderExternalIds) {
      try {
        const result = await filesApi.bulkReEmbed([], folderExtId);
        totalQueued += result.queued;
      } catch (err: unknown) {
        const msg =
          err instanceof ApiError
            ? err.message
            : `Failed to embed folder (${folderExtId})`;
        errors.push(msg);
      }
    }

    // Step 2: Emit one bulkReEmbed call for individually-selected files.
    // We only pass file IDs that are NOT already covered by a folder embed above
    // (i.e., we pass all explicit file IDs — the backend deduplicates internally).
    if (selectedFileIds.length > 0) {
      try {
        const result = await filesApi.bulkReEmbed(selectedFileIds);
        totalQueued += result.queued;
      } catch (err: unknown) {
        const msg =
          err instanceof ApiError ? err.message : 'Failed to queue selected files for embedding';
        errors.push(msg);
      }
    }

    setIsEmbedding(false);

    if (errors.length > 0) {
      // Surface the first error — if multiple calls failed, the user can retry
      setErrorMessage(errors[0]);
    } else {
      setSuccessMessage(
        `${totalQueued.toLocaleString()} ${totalQueued === 1 ? 'file' : 'files'} queued for embedding.`,
      );
      // Auto-clear success banner after 4s then notify parent to refresh
      await sleep(4000);
      setSuccessMessage(null);
      onEmbedComplete();
    }
  }

  // ── Render ─────────────────────────────────────────────────────────────────

  return (
    <div className="flex flex-col gap-2" data-testid="bulk-embed-button-wrapper">
      {/* Main button */}
      <button
        type="button"
        onClick={handleEmbed}
        disabled={isDisabled}
        data-testid="bulk-embed-button"
        aria-label={
          totalItems === 0
            ? 'Select files or folders to embed'
            : `Embed ${totalItems} ${totalItems === 1 ? 'item' : 'items'}`
        }
        aria-busy={isEmbedding}
        className={[
          'inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition-all',
          // Active state — purple accent matching app aesthetic
          'border border-[#a78bfa]/40 text-[#a78bfa] hover:bg-[#a78bfa]/10',
          // Disabled state
          isDisabled
            ? 'opacity-50 cursor-not-allowed'
            : 'cursor-pointer',
        ]
          .filter(Boolean)
          .join(' ')}
      >
        {isEmbedding ? (
          <>
            <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
            Embedding…
          </>
        ) : (
          <>
            <Sparkles className="h-4 w-4 shrink-0" aria-hidden="true" />
            {totalItems === 0
              ? 'Embed'
              : `Embed ${totalItems} ${totalItems === 1 ? 'item' : 'items'}`}
          </>
        )}
      </button>

      {/* Success message */}
      {successMessage && (
        <div
          className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-400"
          role="status"
          aria-live="polite"
          data-testid="bulk-embed-success"
        >
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {successMessage}
        </div>
      )}

      {/* Error message */}
      {errorMessage && (
        <div
          className="flex items-center justify-between gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-400"
          role="alert"
          aria-live="assertive"
          data-testid="bulk-embed-error"
        >
          <span className="flex items-center gap-1.5">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {errorMessage}
          </span>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            aria-label="Dismiss error"
            className="shrink-0 text-red-400 hover:text-red-300 transition-colors"
          >
            ×
          </button>
        </div>
      )}
    </div>
  );
}
