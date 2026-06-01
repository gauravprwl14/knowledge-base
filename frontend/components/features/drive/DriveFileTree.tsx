'use client';

/**
 * DriveFileTree — interactive Google Drive folder tree with multi-select,
 * embedding status badges, and folder cascade selection.
 *
 * Features:
 * - Renders a recursive FolderNode tree with expand/collapse per folder
 * - File type icons: folder, Google Workspace (Docs/Sheets/Slides), generic
 * - "View in Drive" link on each entry (webViewLink)
 * - "Content not available for preview" badge on GApps files (non-folder)
 * - Embedding status badge on file nodes (PENDING / INDEXED / ERROR)
 * - Multi-select checkboxes on every entry
 * - Selecting a folder cascades to all its descendant files
 * - Keyboard accessible (Space to toggle, ArrowLeft/Right to collapse/expand)
 * - Full ARIA tree semantics
 *
 * @param sourceId - The kms_source UUID whose tree to load
 * @param onSelectionChange - Callback fired on every selection change
 */

import * as React from 'react';
import {
  ChevronRight,
  ExternalLink,
  Folder,
  FolderOpen,
  Loader2,
  FileText,
  Sheet,
  Presentation,
  File,
  AlertCircle,
} from 'lucide-react';
import { filesApi } from '@/lib/api/files';
import type { FolderNode, EmbeddingStatus } from '@/lib/api/files';
import { ApiError } from '@/lib/api/client';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface DriveFileTreeProps {
  /** kms_source UUID to load the folder tree for. */
  sourceId: string;
  /**
   * Fires whenever the selection changes.
   * @param selectedIds - Array of kms_file UUIDs for selected file nodes
   * @param selectedFolderExternalIds - Array of Google Drive externalIds for
   *   selected folder nodes (used to drive folder-level bulk embed)
   */
  onSelectionChange: (selectedIds: string[], selectedFolderExternalIds: string[]) => void;
}

// ---------------------------------------------------------------------------
// Helpers — icon resolution
// ---------------------------------------------------------------------------

/**
 * Resolve a Lucide icon component + Tailwind color for a Drive MIME type.
 * GApps-specific types get branded color icons; folders get yellow; rest fallback.
 */
function getDriveIcon(
  mimeType: string,
  isFolder: boolean,
  isExpanded: boolean,
): { Icon: React.ComponentType<React.SVGProps<SVGSVGElement>>; colorClass: string } {
  if (isFolder) {
    return {
      Icon: isExpanded ? FolderOpen : Folder,
      colorClass: 'text-yellow-400',
    };
  }

  // Google Docs
  if (mimeType === 'application/vnd.google-apps.document') {
    return { Icon: FileText, colorClass: 'text-blue-400' };
  }
  // Google Sheets
  if (mimeType === 'application/vnd.google-apps.spreadsheet') {
    return { Icon: Sheet, colorClass: 'text-green-400' };
  }
  // Google Slides
  if (mimeType === 'application/vnd.google-apps.presentation') {
    return { Icon: Presentation, colorClass: 'text-orange-400' };
  }

  // All other GApps types (Forms, Sites, etc.)
  if (mimeType.startsWith('application/vnd.google-apps.')) {
    return { Icon: FileText, colorClass: 'text-slate-400' };
  }

  // Generic fallback — the FileTypeIcon component from /drive handles full
  // MIME coverage; here we keep it simple since this tree is Drive-specific.
  return { Icon: File, colorClass: 'text-slate-400' };
}

// ---------------------------------------------------------------------------
// Helpers — embedding status
// ---------------------------------------------------------------------------

/**
 * Maps an EmbeddingStatus to a compact inline badge for tree rows.
 * Keeps the badge minimal (dot + label) to avoid crowding the row.
 */
function EmbedStatusDot({ status }: { status: EmbeddingStatus | undefined }) {
  if (!status) return null;

  const map: Record<EmbeddingStatus, { dotClass: string; label: string }> = {
    pending:     { dotClass: 'bg-slate-400',   label: 'Not embedded' },
    processing:  { dotClass: 'bg-blue-400 animate-pulse', label: 'Processing' },
    embedded:    { dotClass: 'bg-emerald-400', label: 'Embedded' },
    failed:      { dotClass: 'bg-red-400',     label: 'Embed failed' },
    unsupported: { dotClass: 'bg-amber-400',   label: 'Cannot embed' },
    deleted:     { dotClass: 'bg-slate-600',   label: 'Deleted' },
  };

  const cfg = map[status] ?? map.pending;

  return (
    <span
      className="inline-flex items-center gap-1 shrink-0"
      title={cfg.label}
      aria-label={`Embedding status: ${cfg.label}`}
    >
      <span
        className={`inline-block h-1.5 w-1.5 rounded-full ${cfg.dotClass}`}
        aria-hidden="true"
      />
    </span>
  );
}

// ---------------------------------------------------------------------------
// Helpers — collect all descendant file IDs and folder externalIds from a node
// ---------------------------------------------------------------------------

/**
 * Recursively collect all non-folder file IDs within a FolderNode subtree.
 * Used to implement cascade-selection when a folder row is checked.
 */
function collectFileIds(node: FolderNode): string[] {
  const ids: string[] = [];
  if (!node.isFolder) {
    ids.push(node.id);
  }
  for (const child of node.children) {
    ids.push(...collectFileIds(child));
  }
  return ids;
}

/**
 * Recursively collect all folder externalIds within a FolderNode subtree,
 * including the node itself if it is a folder.
 */
function collectFolderExtIds(node: FolderNode): string[] {
  const ids: string[] = [];
  if (node.isFolder) {
    ids.push(node.externalId);
  }
  for (const child of node.children) {
    ids.push(...collectFolderExtIds(child));
  }
  return ids;
}

// ---------------------------------------------------------------------------
// TreeRow — a single row in the tree
// ---------------------------------------------------------------------------

interface TreeRowProps {
  node: FolderNode;
  depth: number;
  isExpanded: boolean;
  isSelected: boolean;
  /** True when all direct children are selected (folder cascade). */
  isIndeterminate: boolean;
  onToggleExpand: (externalId: string) => void;
  onToggleSelect: (node: FolderNode) => void;
  /** Ref callback so the keyboard handler can imperatively focus rows. */
  rowRef?: (el: HTMLLIElement | null) => void;
  isFocused: boolean;
}

/**
 * Renders one row of the Drive tree: depth-indent guides, expand/collapse
 * arrow, checkbox, icon, name, badges, and Drive link.
 */
function TreeRow({
  node,
  depth,
  isExpanded,
  isSelected,
  isIndeterminate,
  onToggleExpand,
  onToggleSelect,
  rowRef,
  isFocused,
}: TreeRowProps) {
  const hasChildren = node.isFolder && node.children.length > 0;
  const { Icon, colorClass } = getDriveIcon(node.mimeType, node.isFolder, isExpanded);

  // GApps badge: only show on non-folder GApps files
  const showGAppsBadge = node.isGAppsFile && !node.isFolder;

  return (
    <li
      ref={rowRef}
      role="treeitem"
      aria-expanded={node.isFolder ? isExpanded : undefined}
      aria-selected={isSelected}
      tabIndex={isFocused ? 0 : -1}
      data-node-id={node.id}
      className={[
        'flex items-center gap-1 rounded-lg px-1 py-1 text-sm transition-colors outline-none',
        'hover:bg-white/5',
        isFocused ? 'ring-1 ring-[var(--color-accent,#a78bfa)]' : '',
      ]
        .filter(Boolean)
        .join(' ')}
      style={{ paddingLeft: `${depth * 18 + 4}px` }}
    >
      {/* Expand/collapse arrow — only shown on folders */}
      <button
        type="button"
        tabIndex={-1}
        onClick={() => node.isFolder && onToggleExpand(node.externalId)}
        aria-label={isExpanded ? 'Collapse folder' : 'Expand folder'}
        className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-slate-400 hover:text-slate-200 transition-colors"
        style={{ visibility: hasChildren || node.isFolder ? 'visible' : 'hidden' }}
      >
        <ChevronRight
          className={[
            'h-3.5 w-3.5 transition-transform duration-150',
            isExpanded ? 'rotate-90' : '',
          ]
            .filter(Boolean)
            .join(' ')}
          aria-hidden="true"
        />
      </button>

      {/* Checkbox */}
      <button
        type="button"
        role="checkbox"
        aria-checked={isIndeterminate ? 'mixed' : isSelected}
        tabIndex={-1}
        onClick={() => onToggleSelect(node)}
        className={[
          'flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors',
          isSelected
            ? 'border-[var(--color-accent,#a78bfa)] bg-[var(--color-accent,#a78bfa)]'
            : isIndeterminate
            ? 'border-[var(--color-accent,#a78bfa)] bg-[var(--color-accent,#a78bfa)]/40'
            : 'border-white/20 bg-white/5',
        ]
          .filter(Boolean)
          .join(' ')}
        aria-label={`${isSelected ? 'Deselect' : 'Select'} ${node.name}`}
      >
        {isSelected && (
          // Check mark via a simple border trick — no extra icon import needed
          <svg
            className="h-2.5 w-2.5 text-white"
            viewBox="0 0 10 10"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M1.5 5L4 7.5L8.5 3"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        )}
        {isIndeterminate && !isSelected && (
          <span className="inline-block h-0.5 w-2 bg-white rounded-full" aria-hidden="true" />
        )}
      </button>

      {/* File/folder icon */}
      <Icon
        className={['h-4 w-4 shrink-0', colorClass].join(' ')}
        aria-hidden="true"
      />

      {/* Name — truncated */}
      <span
        className="min-w-0 flex-1 truncate text-slate-200 select-none"
        title={node.name}
      >
        {node.name}
      </span>

      {/* GApps "content not available" badge */}
      {showGAppsBadge && (
        <span
          className="inline-flex items-center gap-0.5 shrink-0 rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-amber-400"
          title="Google Workspace files cannot be embedded until export support is added"
          aria-label="Content not available for preview"
        >
          <AlertCircle className="h-2.5 w-2.5" aria-hidden="true" />
          No preview
        </span>
      )}

      {/* File count badge on folders */}
      {node.isFolder && node.fileCount > 0 && (
        <span
          className="shrink-0 text-xs text-slate-500"
          aria-label={`${node.fileCount} files`}
        >
          {node.fileCount}
        </span>
      )}

      {/* Embedding status dot on files */}
      {!node.isFolder && (
        <EmbedStatusDot status={node.embeddingStatus} />
      )}

      {/* View in Drive link */}
      {node.webViewLink && (
        <a
          href={node.webViewLink}
          target="_blank"
          rel="noopener noreferrer"
          tabIndex={-1}
          onClick={(e) => e.stopPropagation()}
          aria-label={`Open ${node.name} in Google Drive`}
          className="shrink-0 text-slate-500 hover:text-blue-400 transition-colors"
          title="Open in Google Drive"
        >
          <ExternalLink className="h-3 w-3" aria-hidden="true" />
        </a>
      )}
    </li>
  );
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

/**
 * DriveFileTree — loads and renders the Google Drive folder tree for a source.
 *
 * Selection state is managed internally and surfaced via `onSelectionChange`.
 * The component does NOT use TanStack Query — it manages its own loading state
 * to keep the keyboard-navigation ref bookkeeping self-contained.
 */
export function DriveFileTree({ sourceId, onSelectionChange }: DriveFileTreeProps) {
  // ── Data state ─────────────────────────────────────────────────────────────
  const [roots, setRoots] = React.useState<FolderNode[]>([]);
  const [isLoading, setIsLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  // ── UI state ───────────────────────────────────────────────────────────────
  /**
   * Set of folder externalIds that are currently expanded.
   * We use externalId (not DB id) because tree nodes that haven't been saved
   * to the DB yet may lack a stable id.
   */
  const [expanded, setExpanded] = React.useState<Set<string>>(new Set());
  /**
   * Combined selection:
   *   selectedFileIds     — kms_file UUIDs for individual files
   *   selectedFolderExtIds — Google Drive externalIds for folders
   */
  const [selectedFileIds, setSelectedFileIds] = React.useState<Set<string>>(new Set());
  const [selectedFolderExtIds, setSelectedFolderExtIds] = React.useState<Set<string>>(new Set());

  // ── Keyboard navigation ────────────────────────────────────────────────────
  /** externalId of the currently keyboard-focused row. */
  const focusedIdRef = React.useRef<string | null>(null);
  /** Map from externalId → li element for imperative focus. */
  const rowEls = React.useRef<Record<string, HTMLLIElement | null>>({});

  // ── Load tree ──────────────────────────────────────────────────────────────
  React.useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError(null);

    filesApi
      .getSourceTree(sourceId)
      .then((tree) => {
        if (cancelled) return;
        setRoots(tree);
        // Auto-expand the first level so users see content immediately
        const firstLevelFolderIds = tree
          .filter((n) => n.isFolder)
          .map((n) => n.externalId);
        setExpanded(new Set(firstLevelFolderIds));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : 'Failed to load Drive folder tree. Please try again.';
        setError(msg);
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sourceId]);

  // ── Notify parent whenever selection changes ───────────────────────────────
  // We use a layout effect so the parent always receives the latest selection
  // synchronously after render — before the browser paints — which avoids
  // flicker in the BulkEmbedButton count display.
  React.useLayoutEffect(() => {
    onSelectionChange(
      Array.from(selectedFileIds),
      Array.from(selectedFolderExtIds),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedFileIds, selectedFolderExtIds]);

  // ── Flatten visible nodes (DFS order, respecting expanded state) ───────────
  const visibleNodes = React.useMemo<FolderNode[]>(() => {
    const result: FolderNode[] = [];
    function walk(nodes: FolderNode[]) {
      for (const n of nodes) {
        result.push(n);
        if (n.isFolder && expanded.has(n.externalId)) {
          walk(n.children);
        }
      }
    }
    walk(roots);
    return result;
  }, [roots, expanded]);

  // ── Handlers ───────────────────────────────────────────────────────────────

  function handleToggleExpand(externalId: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(externalId)) {
        next.delete(externalId);
      } else {
        next.add(externalId);
      }
      return next;
    });
  }

  function handleToggleSelect(node: FolderNode) {
    if (node.isFolder) {
      // Cascade: toggle the folder externalId + all descendant file IDs
      const allDescendantFileIds = collectFileIds(node);
      const allDescendantFolderExtIds = collectFolderExtIds(node);

      setSelectedFolderExtIds((prev) => {
        const next = new Set(prev);
        if (next.has(node.externalId)) {
          // Deselect the folder and all its descendants
          for (const id of allDescendantFolderExtIds) next.delete(id);
        } else {
          for (const id of allDescendantFolderExtIds) next.add(id);
        }
        return next;
      });

      setSelectedFileIds((prev) => {
        const next = new Set(prev);
        if (selectedFolderExtIds.has(node.externalId)) {
          // We're deselecting — remove all descendant files
          for (const id of allDescendantFileIds) next.delete(id);
        } else {
          // Selecting — add all descendant files
          for (const id of allDescendantFileIds) next.add(id);
        }
        return next;
      });
    } else {
      // Individual file toggle
      setSelectedFileIds((prev) => {
        const next = new Set(prev);
        if (next.has(node.id)) {
          next.delete(node.id);
        } else {
          next.add(node.id);
        }
        return next;
      });
    }
  }

  // ── Keyboard navigation ────────────────────────────────────────────────────

  function handleKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const currentId = focusedIdRef.current;
    const idx = currentId
      ? visibleNodes.findIndex((n) => n.externalId === currentId)
      : -1;

    switch (e.key) {
      case 'ArrowDown': {
        e.preventDefault();
        const next = visibleNodes[Math.min(idx + 1, visibleNodes.length - 1)];
        if (next) {
          focusedIdRef.current = next.externalId;
          rowEls.current[next.externalId]?.focus();
        }
        break;
      }
      case 'ArrowUp': {
        e.preventDefault();
        const prev = visibleNodes[Math.max(idx - 1, 0)];
        if (prev) {
          focusedIdRef.current = prev.externalId;
          rowEls.current[prev.externalId]?.focus();
        }
        break;
      }
      case 'ArrowRight': {
        e.preventDefault();
        if (currentId) {
          const node = visibleNodes.find((n) => n.externalId === currentId);
          if (node?.isFolder && !expanded.has(currentId)) {
            handleToggleExpand(currentId);
          }
        }
        break;
      }
      case 'ArrowLeft': {
        e.preventDefault();
        if (currentId && expanded.has(currentId)) {
          handleToggleExpand(currentId);
        }
        break;
      }
      case ' ': {
        e.preventDefault();
        if (currentId) {
          const node = visibleNodes.find((n) => n.externalId === currentId);
          if (node) handleToggleSelect(node);
        }
        break;
      }
      default:
        break;
    }
  }

  // ── Indeterminate state for folders ────────────────────────────────────────
  /**
   * Returns true when SOME but not ALL descendant files are selected — used to
   * render the "mixed" checkbox state on folders.
   */
  function isIndeterminate(node: FolderNode): boolean {
    if (!node.isFolder) return false;
    const descendants = collectFileIds(node);
    if (descendants.length === 0) return false;
    const selectedCount = descendants.filter((id) => selectedFileIds.has(id)).length;
    return selectedCount > 0 && selectedCount < descendants.length;
  }

  // ── Render ─────────────────────────────────────────────────────────────────

  if (isLoading) {
    return (
      <div
        className="flex items-center justify-center py-12"
        data-testid="drive-file-tree-loading"
        aria-label="Loading Drive folder tree"
        aria-busy="true"
      >
        <Loader2 className="h-6 w-6 animate-spin text-[var(--color-accent,#a78bfa)]" aria-hidden="true" />
        <span className="ml-2 text-sm text-slate-400">Loading folder tree…</span>
      </div>
    );
  }

  if (error) {
    return (
      <div
        className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-400"
        role="alert"
        data-testid="drive-file-tree-error"
      >
        {error}
      </div>
    );
  }

  if (roots.length === 0) {
    return (
      <div
        className="rounded-xl border border-dashed border-white/10 bg-white/[0.02] py-10 text-center"
        data-testid="drive-file-tree-empty"
      >
        <Folder className="mx-auto h-8 w-8 text-slate-600" aria-hidden="true" />
        <p className="mt-2 text-sm text-slate-400">
          No files found. Trigger a scan to populate the tree.
        </p>
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-1"
      data-testid="drive-file-tree"
    >
      {/* Tree */}
      <div
        role="tree"
        aria-label="Google Drive file tree"
        aria-multiselectable="true"
        className="outline-none"
        onKeyDown={handleKeyDown}
        tabIndex={0}
        onFocus={() => {
          // Focus the first node if nothing is focused yet
          if (!focusedIdRef.current && visibleNodes.length > 0) {
            const first = visibleNodes[0];
            focusedIdRef.current = first.externalId;
            rowEls.current[first.externalId]?.focus();
          }
        }}
      >
        <ul>
          {visibleNodes.map((node) => {
            const isSelected = node.isFolder
              ? selectedFolderExtIds.has(node.externalId)
              : selectedFileIds.has(node.id);

            /**
             * Compute depth from parent chain. We use a quick parent-lookup by
             * scanning visibleNodes rather than building a full depth map, which
             * would require a separate memoised pass. For typical Drive trees (< 500
             * visible nodes) this is fast enough.
             */
            let depth = 0;
            if (node.parentFolderId) {
              let pid: string | undefined = node.parentFolderId;
              while (pid) {
                depth++;
                const parent = visibleNodes.find((n) => n.externalId === pid);
                pid = parent?.parentFolderId;
                // Safety cap — prevent infinite loops on malformed data
                if (depth > 20) break;
              }
            }

            const isFocused = focusedIdRef.current === node.externalId;

            return (
              <TreeRow
                key={node.externalId}
                node={node}
                depth={depth}
                isExpanded={expanded.has(node.externalId)}
                isSelected={isSelected}
                isIndeterminate={isIndeterminate(node)}
                onToggleExpand={handleToggleExpand}
                onToggleSelect={handleToggleSelect}
                isFocused={isFocused}
                rowRef={(el) => {
                  rowEls.current[node.externalId] = el;
                }}
              />
            );
          })}
        </ul>
      </div>

      {/* Selection summary */}
      {(selectedFileIds.size > 0 || selectedFolderExtIds.size > 0) && (
        <p
          className="text-xs text-slate-500 pt-1"
          aria-live="polite"
          data-testid="drive-file-tree-selection-summary"
        >
          {selectedFileIds.size > 0 && (
            <span>{selectedFileIds.size} {selectedFileIds.size === 1 ? 'file' : 'files'} selected</span>
          )}
          {selectedFileIds.size > 0 && selectedFolderExtIds.size > 0 && ' · '}
          {selectedFolderExtIds.size > 0 && (
            <span>{selectedFolderExtIds.size} {selectedFolderExtIds.size === 1 ? 'folder' : 'folders'} selected</span>
          )}
        </p>
      )}
    </div>
  );
}
