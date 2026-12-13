# ADR-005: VPC IaC Packaging & OpenTelemetry Level 7 Cardinality

- **Status:** Accepted
- **Date:** 2026-12-13

## Context
Enterprise security reviews require repeatable VPC/Kubernetes deployment manifests and observability without Prometheus series explosion (`POP_T_038`, `POP_T_040`, `POP_T_048`).

## Decision
1. Ship validated VPC artifacts: 1-command `docker-compose.yml`, non-root `Helm` chart (`runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `NetworkPolicy`, `PDB`, `HPA`), and credential-free `Terraform` VPC/RDS/Redis modules.
2. Propagate W3C `traceparent` across Next.js, FastAPI, Redis worker, and Mock ERP.
3. Restrict Prometheus metric labels to bounded cardinality (`action_type`, `status_class`, `role`), keeping `tenant_id` and `sub` in structured JSON logs and OTel trace spans/exemplars.

## Consequences
- Prevents Prometheus OOM/cardinality blowups under multi-tenant scale while preserving full trace-to-log correlation.
