# fde-ops-workbench-platform

Open-Core Enterprise **Forward Deployed Engineering (FDE)** operational workbench with physical multi-tenancy (`PostgreSQL 16 FORCE ROW LEVEL SECURITY`), zero-downtime `Alembic` Expand-Migrate-Contract migrations, `OIDC` + `RBAC` + Four-Eyes dual-control (`DECIMAL(18,4)`), transactional `WritebackOutbox` via `Redis` worker, Next.js 15 keyboard-first cockpit (`127.0.0.1:3100`), VPC IaC (`Docker Compose` / `Helm` / `Terraform`), and `OpenTelemetry` Level 7 observability.

## Architecture

```mermaid
flowchart TD
    UI["Next.js 15 Ops Workbench 127.0.0.1:3100<br/>OIDC Auth + Keyboard Triage + Diff + Traceparent"] --> API["FastAPI Control Plane 127.0.0.1:8100<br/>JWT OIDC + RBAC + ActionEngine"]
    API --> PG[("PostgreSQL 16<br/>FORCE ROW LEVEL SECURITY<br/>Alembic Expand-Contract")]
    PG -- "Single ACID Transaction" --> OUT["WritebackOutbox + SHA-256 Audit Chain<br/>Four-Eyes Dual-Control"]
    OUT --> WRK["Redis Queue Worker<br/>Lease Lock + Backoff + DLQ"]
    WRK --> ERP["Target ERP / CRM API<br/>Idempotency-Key Header"]
    API --> OTEL["OTel Collector + Prometheus + Grafana<br/>Low Cardinality POP_T_048"]
    WRK --> OTEL
    SDK["FdeOpsWorkbenchClient + fow CLI + fow-mcp"] --> API
    IAC["Docker Compose + Helm Chart + Terraform VPC"] -.-> API
```

## 4-Interface Parity

1. **Python SDK (`FdeOpsWorkbenchClient`):** `src/fow_platform/sdk.py`
2. **CLI (`fow`):** `fow migrate`, `fow seed-demo`, `fow cases list|claim|approve|reject`, `fow worker run`, `fow audit verify-chain`, `fow eval`
3. **REST API + Next.js 15 UI:** `/api/v1/*` (`127.0.0.1:8100`) and keyboard-first WCAG 2.2 AA UI (`127.0.0.1:3100`, shortcuts `j`/`k`, `a`, `e`, `r`, `?`)
4. **MCP Server (`fow-mcp`):** stdio JSON-RPC 2.0 strictly restricted to `list_cases_readonly` (`<untrusted_data>`) and `propose_action_draft` (never executes direct writeback or approval)

## Quickstart & Verification

```bash
# 1-command bootstrap (Windows / Linux & macOS)
powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
./scripts/bootstrap.sh

# Python quality, static typing, zero-downtime migration linter & tests
ruff check .
mypy src migrations tests
python migrations/lint_expand_contract.py migrations/versions
pytest tests/unit --cov=fow_platform --cov-report=term-missing -v

# Next.js 15 UI & WCAG 2.2 AA Playwright gate
npm --prefix web run typecheck && npm --prefix web run build && npm --prefix web run test:e2e

# 1-Command VPC Stack & IaC validation (local demo placeholders only)
docker compose config -q
helm lint deploy/helm/fde-workbench
terraform fmt -check -recursive deploy/terraform
```
