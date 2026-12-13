# fde-ops-workbench-platform

> **Open-Core Enterprise Forward Deployed Operations Workbench:** Physical Multi-Tenancy (`PostgreSQL 16 FORCE ROW LEVEL SECURITY`), Zero-Downtime `Alembic` Expand-Migrate-Contract Migrations, Four-Eyes Dual Control (`DECIMAL(18,4)`), Transactional `WritebackOutbox` + `Redis` Worker, `Next.js 15` Cockpit, `Helm`/`Terraform` VPC IaC & `OpenTelemetry` (`Python`, `PostgreSQL`, `Redis`, `Next.js`, `FastAPI`, `MCP`).

---

## 1. Key Guarantees

- **Physical Multi-Tenant Isolation:** `PostgreSQL 16` enforces `FORCE ROW LEVEL SECURITY` scoped by tenant context, backed by an automated `Alembic` Expand-Migrate-Contract linter enforcing zero-downtime schema changes.
- **Four-Eyes Dual Control & Immutable Audit Trail:** Sensitive operational actions (`DECIMAL(18,4)`) require independent operator claim and supervisor approval in a single ACID transaction writing to a `WritebackOutbox` and `SHA-256` hash-chained audit ledger.
- **Reliable Idempotent Writeback:** Dedicated `Redis` queue worker consumes outbox events with lease locks, exponential backoff, Dead-Letter Queue (DLQ) handling, and `Idempotency-Key` headers against target ERP/CRM APIs.
- **Keyboard-First Accessible UI & VPC IaC:** `Next.js 15` (`WCAG 2.2 AA`) operational cockpit with keyboard triage (`j`/`k`, `a`, `e`, `r`, `?`), end-to-end `OpenTelemetry` trace propagation, and validated `Docker Compose` / `Helm` / `Terraform` manifests.

---

## 2. Architecture

```mermaid
flowchart TD
    UI["Next.js 15 Ops Workbench (127.0.0.1:3100)"] --> API["FastAPI Control Plane (127.0.0.1:8100)"]
    API --> PG[("PostgreSQL 16 (FORCE RLS + Expand-Contract)")]
    PG -- "Single ACID Tx" --> OUT["WritebackOutbox + SHA-256 Audit Chain"]
    OUT --> WRK["Redis Queue Worker (Lease Lock + Backoff + DLQ)"]
    WRK --> ERP["Target ERP / CRM API (Idempotency-Key)"]
    API --> OTEL["OTel Collector + Prometheus + Grafana"]
    WRK --> OTEL
    SDK["FdeOpsWorkbenchClient | fow CLI | fow-mcp"] --> API
    IAC["Docker Compose | Helm Chart | Terraform VPC"] -.-> API
```

---

## 3. Quickstart & Verification Gates

```bash
# Python quality, static typing, zero-downtime migration linter & unit tests
ruff check .
mypy src migrations tests
python migrations/lint_expand_contract.py migrations/versions
pytest tests/unit --cov=fow_platform --cov-report=term-missing -v

# Next.js 15 UI & WCAG 2.2 AA Playwright gate
npm --prefix web run typecheck && npm --prefix web run build && npm --prefix web run test:e2e

# VPC stack & IaC validation (local demo placeholders only)
docker compose config -q
helm lint deploy/helm/fde-workbench
terraform fmt -check -recursive deploy/terraform
```

### 4-Interface Parity (`SDK == CLI == REST/UI == MCP`)

- **Python SDK (`FdeOpsWorkbenchClient`):** Programmatic client in [`src/fow_platform/sdk.py`](src/fow_platform/sdk.py).
- **CLI (`fow`):** `fow migrate`, `fow seed-demo`, `fow eval` (plus full case triage, worker execution, and audit verification modules).
- **FastAPI REST (`127.0.0.1:8100`) & Next.js 15 Cockpit (`127.0.0.1:3100`):** Endpoints `/healthz`, `/readyz`, `/metrics`, `/api/v1/auth/whoami`, `/api/v1/cases`, `/api/v1/actions`, `/api/v1/actions/{action_id}/approve`, `/api/v1/actions/{action_id}/reject`, and `/api/v1/audit/verify`.
- **Governed MCP Server (`fow-mcp` stdio):** Exposes `list_cases_readonly` (`<untrusted_data>`) and `propose_action_draft` (strictly read/propose-only — never bypasses dual-control approval).

---

## 4. Repository Map

| Path | Purpose |
| :--- | :--- |
| [`docs/`](docs/) | Architecture Decision Records (`ADR-001..005`: RLS, Expand-Contract, OIDC/Dual-Control, Outbox, OTel/IaC) |
| [`catalog/`](catalog/) | Declarative `action_types.yaml` and `rbac_policies.yaml` |
| [`migrations/`](migrations/) | `Alembic` migrations and `lint_expand_contract.py` zero-downtime checker |
| [`src/fow_platform/`](src/fow_platform/) | Multi-tenant FastAPI control plane, outbox worker, SDK, CLI, and `fow-mcp` |
| [`web/`](web/) | Next.js 15 keyboard-first operational cockpit & Playwright WCAG 2.2 AA tests |
| [`deploy/`](deploy/) & [`scripts/`](scripts/) & [`tests/`](tests/) | Dockerfiles, OTel/Prometheus configs, Helm chart, Terraform VPC, bootstrap scripts, and test suites |

---

## 5. Stateless Design & Security

- Zero production credentials, tenant dumps, or live customer secrets exist in the repository; all local configs use synthetic demo placeholders and `CI` enforces typechecking, migration linting, and E2E accessibility checks.
