---
name: wiki-search
description: Searches the knowledge base using the hybrid search-api (BM25 + BGE-M3 semantic + RRF fusion). Wraps the search-api for CLI use by both humans and LLM tools. Returns top results formatted as a markdown table. Argument is the search query.
argument-hint: "[query] - search query string"
allowed-tools: Bash, Read
---

## What This Skill Does

Calls the search-api (port 8001) with hybrid search mode and formats results as a readable markdown table. Works as both a human-facing CLI tool and an LLM tool for larger query workflows.

## Step 0 — Resolve User ID

The search-api requires an `x-user-id` header. Resolve it in this order:
1. `$KMS_USER_ID` env var
2. `.env.dev` file: `grep '^KMS_USER_ID=' .env.dev | cut -d= -f2`
3. Ask user: "Please provide your KMS user ID (`KMS_USER_ID`)"

## Step 1 — Run Search

```bash
QUERY="${ARGUMENT}"
LIMIT="${SEARCH_LIMIT:-10}"
SEARCH_API="${SEARCH_API_URL:-http://localhost:8001}"
USER_ID="${KMS_USER_ID}"

curl -sf \
  -X POST \
  -H "Content-Type: application/json" \
  -H "x-user-id: ${USER_ID}" \
  -d "{
    \"query\": \"${QUERY}\",
    \"limit\": ${LIMIT},
    \"searchType\": \"hybrid\"
  }" \
  "${SEARCH_API}/search"
```

If curl fails (connection refused):
- Check if search-api is running: `docker compose -f docker-compose.kms.yml ps search-api`
- If not running: `docker compose -f docker-compose.kms.yml up -d search-api`
- Retry after 5s

## Step 2 — Format Results

Parse the JSON response and render as a markdown table:

```
## Search Results: "{query}"

| # | Score | File | Excerpt |
|---|-------|------|---------|
| 1 | 0.923 | path/to/file.md | First 80 chars of matching content... |
| 2 | 0.887 | path/to/other.pdf | Matching excerpt from this document... |

_Results: {total} · Mode: hybrid · Took: {took}ms_
```

Formatting rules:
- Score: 3 decimal places
- Filename: basename only (not full path), truncated to 40 chars
- Excerpt: first 80 chars of `content` field, newlines replaced with space, pipes escaped as `/`
- Sort: already sorted by relevance (highest score first)

## Step 3 — Optional: Drill Into Results

After showing the table, offer:
```
Found {N} results. Options:
  - Read a specific result: "show result 3"
  - Refine search: "search for X in {source}"  
  - Filter by type: "search for X in PDFs only"
```

If user asks to "show result N": read the corresponding file path and display the full relevant chunk with surrounding context.

## Step 4 — LLM Tool Mode

When called programmatically (not interactively), return raw JSON for the calling agent to process:

```bash
# Check if running in tool mode (no TTY)
if [ ! -t 1 ]; then
  # Return raw JSON, not formatted table
  curl -sf \
    -H "Content-Type: application/json" \
    -H "x-user-id: ${USER_ID}" \
    -d "{\"query\": \"${QUERY}\", \"limit\": ${LIMIT}, \"searchType\": \"hybrid\"}" \
    "${SEARCH_API}/search"
  exit 0
fi
```

## Fallback: scripts/wiki-search.sh

If the search-api is unavailable, fall back to the CLI script:
```bash
./scripts/wiki-search.sh "${QUERY}" "${LIMIT}"
```

Or grep directly in the wiki directory:
```bash
grep -r "${QUERY}" wiki/ --include="*.md" -l | head -10
```
