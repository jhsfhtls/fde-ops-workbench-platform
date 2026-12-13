# ADR-001: Multi-Tenancy Pool Model with PostgreSQL 16 FORCE RLS

- **Status:** Accepted
- **Date:** 2026-12-13

## Context
Filtering `tenant_id` solely in application ORM queries risks catastrophic cross-tenant data leakage on any omitted `WHERE` clause (`POP_T_026`, `POP_T_112`).

## Decision
1. Adopt the shared-schema **Pool Model** in PostgreSQL 16 with `tenant_id UUID NOT NULL` on every operational table (`operational_cases`, `proposed_actions`, `writeback_outbox`, `audit_events`).
2. Enforce `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` with `AS RESTRICTIVE` policies bound to `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid` in both `USING` and `WITH CHECK`.
3. Run application sessions exclusively as non-superuser role `fow_app_user` (`NOSUPERUSER NOBYPASSRLS`) with transactional `SET LOCAL app.current_tenant_id`.
4. Lead composite indexes with `tenant_id`, store timestamps in UTC (`TIMESTAMPTZ`), and store monetary impacts in `NUMERIC(18, 4)` + ISO 4217 `CHAR(3)`.

## Consequences
- Even a raw `SELECT * FROM operational_cases` without `WHERE` returns only the active tenant rows (and `0` rows when unset).
- Requires setting `app.current_tenant_id` on every database transaction.
