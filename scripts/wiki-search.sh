#!/usr/bin/env bash
# wiki-search.sh — Search the KMS knowledge base from the command line
#
# Usage:
#   ./scripts/wiki-search.sh "your query" [limit] [search_type]
#
# Arguments:
#   query        Required. The search string.
#   limit        Optional. Number of results (default: 10, max: 50).
#   search_type  Optional. hybrid | keyword | semantic  (default: hybrid)
#
# Environment:
#   SEARCH_API_URL   Base URL of search-api (default: http://localhost:8001)
#   KMS_USER_ID      Your KMS user UUID (auto-loaded from .env.dev if not set)
#
# Examples:
#   ./scripts/wiki-search.sh "BGE-M3 embedding pipeline"
#   ./scripts/wiki-search.sh "RAG tiered retrieval" 20
#   ./scripts/wiki-search.sh "Qdrant vector store" 10 semantic
#   KMS_USER_ID=abc-123 ./scripts/wiki-search.sh "knowledge graph"

set -euo pipefail

# ─── Arguments ───────────────────────────────────────────────────────────────

QUERY="${1:-}"
LIMIT="${2:-10}"
SEARCH_TYPE="${3:-hybrid}"
SEARCH_API_URL="${SEARCH_API_URL:-http://localhost:8001}"

if [[ -z "${QUERY}" ]]; then
  echo "Usage: $0 \"search query\" [limit] [hybrid|keyword|semantic]" >&2
  exit 1
fi

# ─── Resolve user ID ─────────────────────────────────────────────────────────

USER_ID="${KMS_USER_ID:-}"

if [[ -z "${USER_ID}" ]] && [[ -f ".env.dev" ]]; then
  USER_ID=$(grep -E '^KMS_USER_ID=' .env.dev | head -1 | cut -d= -f2 | tr -d '"' || true)
fi

if [[ -z "${USER_ID}" ]]; then
  echo "Error: KMS_USER_ID is not set." >&2
  echo "  export KMS_USER_ID=<your-uuid>  or add it to .env.dev" >&2
  exit 1
fi

# Clamp limit
if [[ "${LIMIT}" -gt 50 ]]; then LIMIT=50; fi
if [[ "${LIMIT}" -lt 1  ]]; then LIMIT=1;  fi

# Validate search type
case "${SEARCH_TYPE}" in
  hybrid|keyword|semantic) ;;
  *) echo "Warning: unknown search type '${SEARCH_TYPE}', using hybrid" >&2; SEARCH_TYPE="hybrid" ;;
esac

# ─── Make search request ─────────────────────────────────────────────────────

# Safely JSON-encode the query string
QUERY_JSON=$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "${QUERY}")

RESPONSE=$(curl -sf \
  --max-time 30 \
  -X POST \
  -H "Content-Type: application/json" \
  -H "x-user-id: ${USER_ID}" \
  -d "{\"query\": ${QUERY_JSON}, \"limit\": ${LIMIT}, \"searchType\": \"${SEARCH_TYPE}\"}" \
  "${SEARCH_API_URL}/search") || {
  echo "Error: Failed to reach search-api at ${SEARCH_API_URL}/search" >&2
  echo "  Start it: docker compose -f docker-compose.kms.yml up -d search-api" >&2
  exit 1
}

# ─── Raw JSON mode when not interactive (LLM tool use) ───────────────────────

if [[ ! -t 1 ]]; then
  printf '%s\n' "${RESPONSE}"
  exit 0
fi

# ─── Format results as markdown table ────────────────────────────────────────

printf '%s\n' "${RESPONSE}" | python3 - "${QUERY}" "${SEARCH_TYPE}" << 'PYEOF'
import json, sys, os

query       = sys.argv[1]
mode        = sys.argv[2]
data        = json.load(sys.stdin)
results     = data.get("results", [])
total       = data.get("total", len(results))
took        = data.get("took", "?")

print(f'\n## Search Results: "{query}"\n')

if not results:
    print("_No results found. Try a different query or search type._\n")
    print(f"_Mode: {mode} · Took: {took}ms_")
    sys.exit(0)

print("| # | Score | File | Excerpt |")
print("|---|-------|------|---------|")

for i, r in enumerate(results, 1):
    score    = f"{r.get('score', 0):.3f}"
    filename = os.path.basename(r.get("filename") or "unknown")[:40]
    content  = (r.get("content") or "").replace("\n", " ").replace("|", "/").strip()
    excerpt  = content[:80] + ("…" if len(content) > 80 else "")
    print(f"| {i} | {score} | {filename} | {excerpt} |")

print(f"\n_Results: {total} · Mode: {mode} · Took: {took}ms_\n")
PYEOF