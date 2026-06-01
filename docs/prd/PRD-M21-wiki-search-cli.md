# PRD: M21 — Wiki Search CLI

## Status

`Draft`

**Created**: 2026-04-04
**Author**: Architecture
**Depends on**: M05 (Search), M17 (Wiki Compiler — for wiki-filtered search)

---

## Business Context

The `search-api` (port 8001) provides a fully-featured hybrid search HTTP service, but running a search from a terminal or from within a Claude Code tool call requires constructing a raw `curl` request with the correct headers and JSON body. This friction prevents human operators and LLM agents from using search as a lightweight, composable building block. `scripts/wiki-search.sh` provides a single-command search wrapper that returns results as a readable Markdown table, callable from any shell or Claude Code tool.

---

## User Stories

| As a... | I want to... | So that... |
|---------|-------------|-----------|
| Developer | Run `./scripts/wiki-search.sh "BGE-M3 sparse vectors"` | I get search results without constructing HTTP requests |
| LLM agent | Call `wiki-search` as a tool | I can search the knowledge base from inside a Claude Code session |
| Knowledge worker | Filter results to wiki articles only | I see synthesised content, not raw chunks |
| Developer | Pipe results to `jq` | I can compose search into shell scripts |

---

## Scope

**In scope:**
- `scripts/wiki-search.sh` — shell script wrapper over `search-api` HTTP endpoint
- Markdown table output format (human-readable) with optional `--json` flag for machine consumption
- `--wiki-only` flag to filter `wiki_source = true` results
- `--limit N` flag (default 10)
- `/wiki-search` Claude Code skill that wraps the script
- Basic auth handling via `KMS_API_KEY` env var or `~/.kms/credentials` file

**Out of scope:**
- Interactive TUI (curses-style) search
- Result caching in the CLI layer (caching is search-api's responsibility)
- New search-api endpoints (script calls existing `POST /search`)

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | `./scripts/wiki-search.sh "query"` calls `POST /search` on `search-api` and returns results | Must |
| FR-02 | Default output: Markdown table with columns `Score`, `Title`, `Path`, `Snippet` | Must |
| FR-03 | `--json` flag: output raw JSON from search-api (for programmatic use) | Should |
| FR-04 | `--wiki-only` flag: adds `filter: { wiki_source: true }` to request body | Should |
| FR-05 | `--limit N` flag: sets `limit` in request body (default 10, max 50) | Must |
| FR-06 | `--source-id UUID` flag: filter to a specific source | Could |
| FR-07 | Auth via `KMS_API_KEY` env var; falls back to `~/.kms/credentials` file | Must |
| FR-08 | Non-zero exit code on HTTP error; error message to stderr | Must |
| FR-09 | `/wiki-search` Claude Code skill calls the script and returns the Markdown table as skill output | Must |

---

## Non-Functional Requirements

| Concern | Requirement |
|---------|-------------|
| Latency | Round-trip including search-api p95 < 200 ms (FIND intent) |
| Dependencies | Only `curl` and `jq` required — no Python or Node.js needed to run the script |
| Portability | Works on Linux and macOS; uses `#!/usr/bin/env bash` |
| Auth | API key never echoed to stdout; redacted in error messages |

---

## Data Model Changes

None. The CLI is a read-only wrapper over existing search-api.

---

## API Contract

No new endpoints. Uses existing `POST /search` on `search-api` (port 8001).

Request body additions (new optional fields forwarded by script):
```json
{
  "query": "BGE-M3 sparse vectors",
  "limit": 10,
  "filter": {
    "wiki_source": true
  }
}
```

---

## Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    participant U as User / LLM Agent
    participant SH as wiki-search.sh
    participant SA as search-api (port 8001)
    participant QD as Qdrant + PostgreSQL (via search-api)

    U->>SH: ./scripts/wiki-search.sh "BGE-M3" --wiki-only --limit 5
    SH->>SH: read KMS_API_KEY from env / ~/.kms/credentials
    SH->>SH: build JSON body { query, limit, filter.wiki_source }
    SH->>SA: POST /search (x-api-key header)
    SA->>QD: hybrid search (BM25 + Qdrant)
    QD-->>SA: SearchResult[]
    SA-->>SH: { results: [...] }
    SH->>SH: format Markdown table
    SH-->>U: Markdown table (stdout)
```

---

## Decisions Required

| # | Question | Options | Decision | ADR |
|---|---------|---------|----------|-----|
| 1 | Credential file location | `~/.kms/credentials`, `.env`, env var only | `KMS_API_KEY` env var + optional `~/.kms/credentials` fallback | No ADR needed |

---

## ADRs Written

- [ ] No dedicated ADR required

---

## Sequence Diagrams Written

- [x] [28 — Enhanced Search Flow](../architecture/sequence-diagrams/28-enhanced-search-flow.md) (wiki-search.sh is the entry point shown in that diagram)

---

## Feature Guide Written

- [ ] [FOR-wiki-compiler.md](../development/FOR-wiki-compiler.md) (wiki-search CLI mentioned in Configuration section)

---

## Testing Plan

| Test Type | Scope | Coverage Target |
|-----------|-------|----------------|
| Unit | Script argument parsing (bats or bash unit tests) | Happy path + flag combinations |
| Integration | Script → search-api running in Docker → results returned | Must pass |
| Integration | `--wiki-only` filter correctly applied | Must cover |
| Integration | Auth failure (missing API key) → non-zero exit | Must cover |

---

## Rollout

| Item | Value |
|------|-------|
| Feature flag | None — script is always available; relies on search-api being up |
| Requires migration | No |
| Requires seed data | No |
| Dependencies | M05 (search-api running), `curl`, `jq` installed on host |
| Rollback plan | Remove or rename `scripts/wiki-search.sh`; `/wiki-search` skill stops working |

---

## Linked Resources

- Architecture: [SMART-WIKI-ARCHITECTURE.md](../delivery-plan/SMART-WIKI-ARCHITECTURE.md) §9 (wiki-search CLI listed as new service/skill)
