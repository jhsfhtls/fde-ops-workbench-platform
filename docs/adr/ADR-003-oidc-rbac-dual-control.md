# ADR-003: OIDC/JWT Authentication, RBAC & Four-Eyes Dual-Control

- **Status:** Accepted
- **Date:** 2026-12-13

## Context
Enterprise operational writebacks require strong identity federation, least-privilege role enforcement (`POP_T_139`), and segregation of duties on high-value financial decisions.

## Decision
1. Authenticate requests via OIDC `RS256` JWTs verified against JWKS (`iss`, `aud`, `exp`, `nbf`, `sub`, `tenant_id`, `roles`), with `LocalDemoOidcIssuer` strictly restricted to `APP_ENV=local_demo`.
2. Enforce a deny-by-default RBAC matrix (`viewer`, `operator`, `approver`, `tenant_admin`) defined in `catalog/rbac_policies.yaml`.
3. Require **Four-Eyes Dual-Control** (`creator_sub != first_approver_sub != second_approver_sub` as applicable, enforcing two distinct approvers) whenever `financial_impact >= 10000.0000` (`DECIMAL(18, 4)`).

## Consequences
- Eliminates single-actor approval bypasses on high-impact writebacks.
- MCP tools remain strictly limited to read and `PROPOSE_ACTION` drafts.
