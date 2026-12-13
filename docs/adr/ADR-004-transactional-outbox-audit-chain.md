# ADR-004: Transactional Writeback Outbox & SHA-256 Audit Chain

- **Status:** Accepted
- **Date:** 2026-12-13

## Context
Calling external ERP/CRM endpoints inside HTTP request handlers causes partial failures, duplicate mutations on retries, and broken audit trails (`POP_T_190`).

## Decision
1. Persist approved `proposed_actions`, `writeback_outbox` entries, and `audit_events` in a **single PostgreSQL ACID transaction**.
2. Chain `audit_events` per tenant using `SHA-256` (`prev_hash` -> `event_hash`) with append-only DB grants (`SELECT, INSERT` only for `fow_app_user`).
3. Dispatch outbox records asynchronously via a `Redis` queue worker using lease locks, exponential backoff, `Idempotency-Key` headers, and a replayable Dead-Letter Queue (DLQ).

## Consequences
- Guarantees at-least-once delivery from DB to worker and exactly-once logical effect at idempotent ERP targets.
- Provides tamper-evident audit history verifiable via `fow audit verify-chain`.
