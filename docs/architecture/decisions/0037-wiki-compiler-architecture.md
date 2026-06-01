# 0037 — Wiki Compiler Architecture: AMQP Push Trigger

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [wiki, amqp, architecture, python]

## Context and Problem Statement

The wiki compiler synthesises articles from already-indexed `kms_chunks` and writes them to the user's wiki directory. We need to decide how compilation is triggered: should wiki-compiler be triggered by incoming AMQP messages (push model, consistent with all existing workers), or should it run on a polling schedule (pull/cron model)?

## Decision Drivers

- Consistency with existing worker pattern (scan-worker, embed-worker, dedup-worker, graph-worker are all AMQP consumers)
- Backpressure: avoid thundering-herd when many files are indexed simultaneously
- On-demand triggering from Claude Code skill (`/wiki-compile`)
- Auto-triggering from kms-api after N files indexed on a topic

## Considered Options

- **Option A**: AMQP push — `wiki-compiler` is a `kms.wiki.compile` queue consumer; kms-api or Claude Code skill publishes `WikiCompileMessage`
- **Option B**: Cron pull — `wiki-compiler` runs on a schedule (e.g. every 15 minutes), queries PostgreSQL for topics above threshold, compiles without an external trigger
- **Option C**: HTTP trigger — kms-api calls wiki-compiler via HTTP POST

## Decision Outcome

Chosen: **Option A — AMQP push**.

The AMQP model is the established pattern for all six existing Python workers in the system. It provides natural backpressure (queue depth limits concurrent compilations), enables easy on-demand triggering from any AMQP producer (Claude Code skill, kms-api auto-trigger, tests), and fits the existing monitoring setup (RabbitMQ management UI shows queue depth, consumer count, and message rate).

### Consequences

**Good:**
- Zero new architectural patterns — same `aio-pika connect_robust()` + `nack/ack` pattern as every other worker
- Backpressure via RabbitMQ queue depth — no thundering-herd
- On-demand triggering from `/wiki-compile` skill is trivial (publish one message)
- Auto-trigger from kms-api `afterEmbedComplete()` hook is trivial (publish one message)
- DLX (dead-letter exchange) handles persistent failures without data loss

**Bad / Trade-offs:**
- Requires RabbitMQ to be running for any compilation to occur (same dependency as all other workers)
- On-demand trigger has async latency (message → queue → consumer pick-up) vs synchronous HTTP — acceptable for wiki synthesis which is not latency-sensitive

**Neutral:**
- Cron mode (Option B) is still achievable by having kms-api publish `WikiCompileMessage` on a schedule if needed in a future iteration

## Pros and Cons of the Options

### Option A: AMQP Push

- ✅ Consistent with all existing workers — no new patterns to learn
- ✅ Natural backpressure via queue depth
- ✅ DLX for dead-letter handling
- ✅ Easy on-demand + auto-trigger
- ❌ Async — `/wiki-compile` cannot block for the result

### Option B: Cron Pull

- ✅ Simple to implement (one cron loop + DB query)
- ✅ No external trigger required
- ❌ Fixed latency — new files not compiled until next cron tick
- ❌ Polling DB every N minutes adds unnecessary load when there is nothing to compile
- ❌ Inconsistent with worker pattern — separate mental model

### Option C: HTTP Trigger

- ✅ Synchronous — caller can block for result
- ❌ Requires HTTP service discovery (not how Python workers work in this system)
- ❌ No backpressure
- ❌ Inconsistent with worker pattern
