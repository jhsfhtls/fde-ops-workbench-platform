# fde-ops-workbench-platform

Open-Core Enterprise Forward Deployed Engineering (FDE) operational workbench with physical multi-tenant isolation (`PostgreSQL 16 FORCE ROW LEVEL SECURITY`), zero-downtime `Alembic` Expand-Migrate-Contract migrations, `OIDC` + `RBAC` dual-control, transactional `WritebackOutbox` via `Redis` worker, Next.js 15 keyboard-first cockpit, VPC IaC (`Docker Compose` / `Helm` / `Terraform`), and `OpenTelemetry` Level 7 observability.

## Phase 00 Status (Foundation, RLS Schema & Expand-Contract Gate)

- **ADRs (`docs/adr/ADR-001..005`):** Multi-tenancy RLS, zero-downtime migrations, OIDC/RBAC Four-Eyes, transactional outbox/hash-chain, and VPC IaC/OTel cardinality.
- **Security Shield (`src/fow_platform/shield/path_shield.py`):** `ClientPathShield` preventing path traversal, symlink escape, and secret file reads (`POP_T_154`).
- **PostgreSQL 16 Schema (`migrations/`):** `operational_cases`, `proposed_actions`, `writeback_outbox`, and `audit_events` protected by `ENABLE` + `FORCE ROW LEVEL SECURITY` (`AS RESTRICTIVE`) and non-superuser `fow_app_user`.
- **Zero-Downtime Gate (`migrations/lint_expand_contract.py`):** AST + SQL linter blocking destructive migration steps without an audited contract annotation.

## Local Verification

```bash
ruff check .
mypy src migrations tests
python migrations/lint_expand_contract.py migrations/versions
pytest tests/unit -v
```
