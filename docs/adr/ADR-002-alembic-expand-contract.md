# ADR-002: Zero-Downtime Alembic Expand-Migrate-Contract Gate

- **Status:** Accepted
- **Date:** 2026-12-13

## Context
Blocking DDL statements (`DROP COLUMN`, `ALTER COLUMN TYPE`, `SET NOT NULL` without defaults, non-concurrent index builds) lock busy OLTP tables and break rolling API deployments.

## Decision
1. Enforce the **Expand-Migrate-Contract** pattern on all Alembic revisions in `migrations/versions/`.
2. Run `migrations/lint_expand_contract.py` in CI (`lint-type-unit`) using Python AST inspection + SQL pattern checks to reject destructive DDL in `upgrade()`.
3. Allow explicit contract-phase cleanup only when documented with `# expand-contract: approved-contract-phase`.

## Consequences
- Rolling deployments of API and worker pods remain backward-compatible during schema evolution.
- Cleanup migrations require deliberate multi-release separation and explicit review annotation.
