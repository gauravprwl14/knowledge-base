'use client';

import * as React from 'react';
import { ChevronDown, ChevronRight, FolderOpen, HardDrive, Loader2, RefreshCw } from 'lucide-react';
import { kmsSourcesApi, type KmsSource, type SourceStatus, type SourceType } from '@/lib/api/sources';
import { filesApi } from '@/lib/api/files';
import type { FileStatsDto } from '@/lib/api/files';
import { ApiError } from '@/lib/api/client';
import { Skeleton } from '@/components/ui/skeleton';
import { DisconnectConfirmModal } from '@/components/features/sources/DisconnectConfirmModal';
import { FolderPickerModal } from '@/components/features/sources/FolderPickerModal';
import { EmbedModeIndicator } from '@/components/features/files/EmbedModeIndicator';
import { DriveFileTree } from '@/components/features/drive/DriveFileTree';
import { BulkEmbedButton } from '@/components/features/files/BulkEmbedButton';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function statusBadgeClass(status: SourceStatus): string {
  switch (status) {
    case 'CONNECTED':
    case 'COMPLETED':
      return 'bg-green-100 text-green-800';
    case 'SCANNING':
      return 'bg-blue-100 text-blue-800';
    case 'ERROR':
      return 'bg-red-100 text-red-800';
    case 'EXPIRED':
    case 'DISCONNECTED':
      return 'bg-gray-100 text-gray-600';
    default:
      return 'bg-yellow-100 text-yellow-800';
  }
}

function typeBadgeClass(type: SourceType): string {
  switch (type) {
    case 'GOOGLE_DRIVE':
      return 'bg-blue-50 text-blue-700';
    case 'OBSIDIAN':
      return 'bg-purple-50 text-purple-700';
    default:
      return 'bg-gray-100 text-gray-700';
  }
}

function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return 'Never';
  return new Date(dateStr).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

// ---------------------------------------------------------------------------
// SourceCard
// ---------------------------------------------------------------------------

function SourceCard({
  source,
  onDisconnect,
  onConfigureFolders,
  onScan,
  isScanning,
}: {
  source: KmsSource;
  onDisconnect: (source: KmsSource) => void;
  onConfigureFolders: (source: KmsSource) => void;
  onScan: (id: string, type: 'FULL' | 'INCREMENTAL') => void;
  isScanning: boolean;
}) {
  const canScan =
    source.status === 'CONNECTED' ||
    source.status === 'IDLE' ||
    source.status === 'COMPLETED';

  return (
    <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-bg-primary)] p-5 shadow-sm flex flex-col gap-3">
      {/* Top row: name + badges + disconnect */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex items-center gap-2">
            {source.type === 'GOOGLE_DRIVE'
              ? <HardDrive className="h-4 w-4 shrink-0 text-blue-500" aria-hidden="true" />
              : <FolderOpen className="h-4 w-4 shrink-0 text-[var(--color-text-secondary)]" aria-hidden="true" />}
            <span className="font-semibold text-[var(--color-text-primary)] truncate max-w-[200px]">
              {source.displayName ?? source.id}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${typeBadgeClass(source.type)}`}>
              {source.type.replace('_', ' ')}
            </span>
            <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${statusBadgeClass(source.status)}`}>
              {source.status === 'SCANNING' && (
                <Loader2 className="mr-1 h-2.5 w-2.5 animate-spin" aria-hidden="true" />
              )}
              {source.status}
            </span>
          </div>
        </div>

        {/* Disconnect button */}
        <button
          onClick={() => onDisconnect(source)}
          className="shrink-0 rounded-lg border border-red-200 px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-50 transition-colors"
        >
          Disconnect
        </button>
      </div>

      {/* Last synced */}
      <p className="text-xs text-[var(--color-text-secondary)]">
        Last synced: {formatDate(source.lastSyncedAt)}
      </p>

      {/* Action row */}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {/* Scan controls */}
        {canScan && (
          <>
            <button
              onClick={() => onScan(source.id, 'FULL')}
              disabled={isScanning || source.status === 'SCANNING'}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-secondary)] disabled:opacity-50 transition-colors"
            >
              <RefreshCw className={`h-3 w-3 ${isScanning ? 'animate-spin' : ''}`} aria-hidden="true" />
              {isScanning ? 'Scanning…' : 'Scan Now'}
            </button>
            {source.lastSyncedAt && (
              <button
                onClick={() => onScan(source.id, 'INCREMENTAL')}
                disabled={isScanning || source.status === 'SCANNING'}
                className="rounded-lg px-3 py-1.5 text-xs text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-bg-secondary)] disabled:opacity-50 transition-colors"
              >
                Incremental Scan
              </button>
            )}
          </>
        )}

        {/* Folder picker — Google Drive only */}
        {source.type === 'GOOGLE_DRIVE' && source.status !== 'DISCONNECTED' && (
          <button
            onClick={() => onConfigureFolders(source)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-secondary)] transition-colors"
          >
            <FolderOpen className="h-3 w-3" aria-hidden="true" />
            Configure Folders
          </button>
        )}
      </div>
    </div>
  );
}

function LoadingSkeleton() {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: 3 }).map((_, i) => (
        <Skeleton key={i} className="h-36 w-full rounded-xl" />
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// FileStatsSummary — compact embedded/pending/total counts
// ---------------------------------------------------------------------------

/**
 * FileStatsSummary — displays a row of aggregate file counts fetched from
 * GET /files/stats.  Used at the top of the Sources page as a quick health
 * overview.
 *
 * Renders nothing while loading and silently hides on error (non-critical).
 */
function FileStatsSummary() {
  const [stats, setStats] = React.useState<FileStatsDto | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    filesApi
      .getFileStats()
      .then((data) => { if (!cancelled) setStats(data); })
      .catch(() => { /* silently ignore — non-critical */ });
    return () => { cancelled = true; };
  }, []);

  if (!stats) return null;

  const embedded = stats.byStatus?.INDEXED ?? 0;
  const pending = (stats.byStatus?.PENDING ?? 0) + (stats.byStatus?.PROCESSING ?? 0);
  const failed = stats.byStatus?.ERROR ?? 0;

  const chips: Array<{ label: string; value: number; colorClass: string }> = [
    { label: 'Total', value: stats.total, colorClass: 'text-slate-300' },
    { label: 'Embedded', value: embedded, colorClass: 'text-emerald-400' },
    { label: 'Pending', value: pending, colorClass: 'text-slate-400' },
    { label: 'Failed', value: failed, colorClass: 'text-red-400' },
  ];

  return (
    <div
      className="flex flex-wrap items-center gap-4 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3"
      data-testid="file-stats-summary"
      aria-label="File statistics"
    >
      {chips.map(({ label, value, colorClass }) => (
        <div key={label} className="flex flex-col items-center gap-0.5">
          <span className={`text-lg font-bold tabular-nums ${colorClass}`}>
            {value.toLocaleString()}
          </span>
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            {label}
          </span>
        </div>
      ))}
      {stats.totalGAppsFiles > 0 && (
        <div className="flex flex-col items-center gap-0.5">
          <span className="text-lg font-bold tabular-nums text-amber-400">
            {stats.totalGAppsFiles.toLocaleString()}
          </span>
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            GApps
          </span>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// DriveTreePanel — collapsible folder-tree + bulk embed panel for a GDrive source
// ---------------------------------------------------------------------------

interface DriveTreePanelProps {
  source: KmsSource;
}

/**
 * DriveTreePanel — shown below a Google Drive SourceCard when the user wants
 * to browse the tree and select files/folders for manual embedding.
 *
 * The panel is collapsible (expanded by default) and manages the selection
 * state that feeds the BulkEmbedButton.
 */
function DriveTreePanel({ source }: DriveTreePanelProps) {
  const [isOpen, setIsOpen] = React.useState(true);
  const [selectedFileIds, setSelectedFileIds] = React.useState<string[]>([]);
  const [selectedFolderExtIds, setSelectedFolderExtIds] = React.useState<string[]>([]);
  // Increment this to force the DriveFileTree to remount (clear selection) after embed
  const [treeKey, setTreeKey] = React.useState(0);

  function handleSelectionChange(fileIds: string[], folderExtIds: string[]) {
    setSelectedFileIds(fileIds);
    setSelectedFolderExtIds(folderExtIds);
  }

  function handleEmbedComplete() {
    // Reset selection and remount tree to reflect updated embed statuses
    setSelectedFileIds([]);
    setSelectedFolderExtIds([]);
    setTreeKey((k) => k + 1);
  }

  return (
    <div
      className="rounded-xl border border-white/10 bg-white/[0.02] overflow-hidden"
      data-testid={`drive-tree-panel-${source.id}`}
    >
      {/* Collapsible header */}
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        aria-controls={`drive-tree-body-${source.id}`}
        className="flex w-full items-center justify-between gap-2 px-4 py-3 text-sm font-medium text-slate-200 hover:bg-white/[0.03] transition-colors"
      >
        <span className="flex items-center gap-2">
          <HardDrive className="h-4 w-4 shrink-0 text-blue-400" aria-hidden="true" />
          Browse Drive — {source.displayName ?? source.id}
        </span>
        {isOpen ? (
          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
        ) : (
          <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
        )}
      </button>

      {/* Body */}
      {isOpen && (
        <div
          id={`drive-tree-body-${source.id}`}
          className="border-t border-white/10 px-4 pb-4 pt-3"
        >
          {/* Bulk embed action row */}
          <div className="mb-3 flex items-center justify-between gap-4 flex-wrap">
            <p className="text-xs text-slate-400">
              Select files or folders then click Embed to queue them for indexing.
            </p>
            <BulkEmbedButton
              selectedFileIds={selectedFileIds}
              selectedFolderExternalIds={selectedFolderExtIds}
              onEmbedComplete={handleEmbedComplete}
            />
          </div>

          {/* Folder tree */}
          <DriveFileTree
            key={treeKey}
            sourceId={source.id}
            onSelectionChange={handleSelectionChange}
          />
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function SourcesPage() {
  const [sources, setSources] = React.useState<KmsSource[]>([]);
  const [isLoading, setIsLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [successMessage, setSuccessMessage] = React.useState<string | null>(null);
  const [scanningId, setScanningId] = React.useState<string | null>(null);
  const [isConnecting, setIsConnecting] = React.useState(false);

  // Modal state
  const [disconnectTarget, setDisconnectTarget] = React.useState<KmsSource | null>(null);
  const [folderTarget, setFolderTarget] = React.useState<KmsSource | null>(null);

  // Polling ref for scan status updates
  const pollingRef = React.useRef<ReturnType<typeof setInterval> | null>(null);

  function stopPolling() {
    if (pollingRef.current) {
      clearInterval(pollingRef.current);
      pollingRef.current = null;
    }
  }

  // Stop polling on unmount
  React.useEffect(() => () => stopPolling(), []);

  const loadSources = React.useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await kmsSourcesApi.list();
      setSources(data);
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : 'Failed to load sources. Please try again.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('connected') === 'true') {
      window.history.replaceState({}, '', window.location.pathname);
      loadSources();
    } else if (params.get('error')) {
      setError(`Google Drive connection failed: ${params.get('error')}`);
      window.history.replaceState({}, '', window.location.pathname);
    }
  }, [loadSources]);

  React.useEffect(() => {
    loadSources();
  }, [loadSources]);

  function handleDisconnectDone(sourceId: string) {
    setSources((prev) => prev.filter((s) => s.id !== sourceId));
  }

  async function handleScan(sourceId: string, scanType: 'FULL' | 'INCREMENTAL') {
    setScanningId(sourceId);
    try {
      await kmsSourcesApi.triggerScan(sourceId, scanType);
      // Optimistically flip status to SCANNING
      setSources((prev) =>
        prev.map((s) => (s.id === sourceId ? { ...s, status: 'SCANNING' as const } : s)),
      );
      // Start polling source status every 3s until terminal state or 5 min timeout
      stopPolling();
      const MAX_POLL_MS = 5 * 60 * 1000;
      const pollStart = Date.now();
      pollingRef.current = setInterval(async () => {
        if (Date.now() - pollStart > MAX_POLL_MS) { stopPolling(); return; }
        try {
          const fresh = await kmsSourcesApi.get(sourceId);
          setSources((prev) => prev.map((s) => (s.id === sourceId ? fresh : s)));
          if (['COMPLETED', 'ERROR', 'CONNECTED', 'IDLE'].includes(fresh.status)) {
            stopPolling();
          }
        } catch { stopPolling(); }
      }, 3000);
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : 'Failed to start scan. Please try again.');
    } finally {
      setScanningId(null);
    }
  }

  function handleFolderSave({ folderIds, selectAllChildrenMap }: { folderIds: string[]; selectAllChildrenMap: Record<string, boolean> }) {
    const target = folderTarget;
    setFolderTarget(null);
    // Update the source locally with new folder config
    if (target) {
      setSources((prev) =>
        prev.map((s) =>
          s.id === target.id
            ? { ...s, configJson: { ...(s as KmsSource & { configJson?: Record<string, unknown> }).configJson, syncFolderIds: folderIds, selectAllChildrenMap } }
            : s,
        ),
      );
    }
    // Show brief success banner
    setError(null);
    setSuccessMessage(
      folderIds.length === 0
        ? 'Folder selection saved. All Drive files will be indexed.'
        : `Folder selection saved. ${folderIds.length} folder(s) will be synced.`,
    );
    setTimeout(() => setSuccessMessage(null), 4000);
  }

  const handleConnectGoogleDrive = async () => {
    setIsConnecting(true);
    setError(null);
    try {
      await kmsSourcesApi.initiateGoogleDrive();
    } catch (err) {
      console.error('[Sources] Google Drive connect error:', err);
      setError('Failed to start Google Drive connection. Please try again.');
    } finally {
      setIsConnecting(false);
    }
  };

  return (
    <div className="flex flex-col gap-6 p-6 md:p-8">
      {/* Header */}
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-h2 font-bold text-[var(--color-text-primary)]">Sources</h1>
          <p className="mt-1 text-body-lg text-[var(--color-text-secondary)]">
            Manage your connected knowledge sources.
          </p>
        </div>
        <div className="flex items-center gap-3">
          {/* Embed mode badge — fetches its own data, non-blocking */}
          <EmbedModeIndicator />
          <button
            onClick={handleConnectGoogleDrive}
            disabled={isConnecting}
            className="inline-flex items-center gap-2 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white hover:opacity-90 disabled:opacity-60 disabled:cursor-not-allowed transition-opacity"
          >
            {isConnecting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            {isConnecting ? 'Connecting…' : 'Connect Google Drive'}
          </button>
          <button
            disabled
            title="Coming soon — use local file upload in the meantime"
            className="rounded-lg border border-[var(--color-border)] px-4 py-2 text-sm font-medium text-[var(--color-text-secondary)] opacity-50 cursor-not-allowed"
          >
            Add Local Source
          </button>
        </div>
      </div>

      {/* File stats summary row */}
      <FileStatsSummary />

      {/* Error banner */}
      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 flex items-center justify-between gap-4">
          <p className="text-sm text-red-700">{error}</p>
          <button onClick={() => setError(null)} className="text-xs text-red-500 hover:text-red-700">
            Dismiss
          </button>
        </div>
      )}

      {/* Success banner */}
      {successMessage && (
        <div className="rounded-xl border border-green-200 bg-green-50 p-4 flex items-center justify-between gap-4">
          <p className="text-sm text-green-700">{successMessage}</p>
          <button onClick={() => setSuccessMessage(null)} className="text-xs text-green-500 hover:text-green-700">
            Dismiss
          </button>
        </div>
      )}

      {/* Content */}
      {isLoading ? (
        <LoadingSkeleton />
      ) : sources.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-12 text-center">
          <p className="text-[var(--color-text-secondary)]">No sources connected yet.</p>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">
            Connect Google Drive or add a local source to get started.
          </p>
        </div>
      ) : (
        <div className="flex flex-col gap-6">
          {/* Source cards grid */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {sources.map((source) => (
              <SourceCard
                key={source.id}
                source={source}
                onDisconnect={setDisconnectTarget}
                onConfigureFolders={setFolderTarget}
                onScan={handleScan}
                isScanning={scanningId === source.id}
              />
            ))}
          </div>

          {/*
           * Drive tree panels — rendered below the grid, one per Google Drive
           * source that has been successfully connected and is not disconnected.
           * Only shown when at least one eligible GDrive source exists so the
           * section doesn't appear for Local/Obsidian-only setups.
           */}
          {sources
            .filter(
              (s) =>
                s.type === 'GOOGLE_DRIVE' &&
                s.status !== 'DISCONNECTED' &&
                s.status !== 'PENDING',
            )
            .map((source) => (
              <DriveTreePanel key={`tree-${source.id}`} source={source} />
            ))}
        </div>
      )}

      {/* Disconnect confirmation modal */}
      {disconnectTarget && (
        <DisconnectConfirmModal
          source={disconnectTarget}
          open={Boolean(disconnectTarget)}
          onClose={() => setDisconnectTarget(null)}
          onDone={handleDisconnectDone}
        />
      )}

      {/* Folder picker modal */}
      {folderTarget && (
        <FolderPickerModal
          sourceId={folderTarget.id}
          open={Boolean(folderTarget)}
          onClose={() => setFolderTarget(null)}
          onSave={handleFolderSave}
        />
      )}
    </div>
  );
}
