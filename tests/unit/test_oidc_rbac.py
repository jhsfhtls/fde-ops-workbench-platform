"""Unit tests for OIDC/JWT RS256 verification, RBAC matrix, and security guardrails."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from fow_platform.api import create_app
from fow_platform.db import (
    CaseSummary,
    DatabaseSessionManager,
    InMemoryCaseRepository,
    InvalidTenantContextError,
    SuperuserConnectionError,
    validate_tenant_id,
)
from fow_platform.shield import (
    LocalDemoOidcIssuer,
    OidcSettings,
    OidcVerifier,
    RbacGuard,
    RbacPolicy,
)

ISSUER = "https://auth.local.fow.test"
AUDIENCE = "fow-api"
POLICY_PATH = Path("catalog/rbac_policies.yaml")


def _build_test_client(tenant_a: str, tenant_b: str) -> tuple[TestClient, LocalDemoOidcIssuer]:
    issuer = LocalDemoOidcIssuer(issuer=ISSUER, audience=AUDIENCE, app_env="local_demo")
    verifier = OidcVerifier(
        OidcSettings(
            issuer=ISSUER, audience=AUDIENCE, app_env="local_demo", static_jwks=issuer.jwks()
        )
    )
    policy = RbacPolicy.from_yaml(POLICY_PATH, base_dir=Path("."))
    guard = RbacGuard(policy)
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
    cases = [
        CaseSummary(
            id=uuid4(),
            tenant_id=validate_tenant_id(tenant_a),
            external_ref="NF-1001",
            case_type="fiscal_divergence",
            status="open",
            financial_impact=Decimal("12500.5000"),
            currency="BRL",
            sla_due_at=now,
            version=1,
        ),
        CaseSummary(
            id=uuid4(),
            tenant_id=validate_tenant_id(tenant_b),
            external_ref="NF-2002",
            case_type="fiscal_divergence",
            status="open",
            financial_impact=Decimal("900.0000"),
            currency="BRL",
            sla_due_at=now,
            version=1,
        ),
    ]
    app = create_app(verifier, guard, InMemoryCaseRepository(cases))
    return TestClient(app), issuer


def test_local_demo_issuer_fails_closed_in_production() -> None:
    with pytest.raises(RuntimeError, match="APP_ENV=local_demo"):
        LocalDemoOidcIssuer(issuer=ISSUER, audience=AUDIENCE, app_env="production")


def test_valid_token_whoami_cases_and_owasp_headers() -> None:
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    client, issuer = _build_test_client(tenant_a, tenant_b)
    token = issuer.issue_token(sub="usr-op-1", tenant_id=tenant_a, roles=["operator"])

    resp = client.get("/api/v1/cases", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["content-security-policy"] == "default-src 'self'"
    assert "traceparent" in resp.headers
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["tenant_id"] == tenant_a
    assert items[0]["financial_impact"] == "12500.5000"
    assert items[0]["sla_due_at"].endswith("Z")

    who = client.get("/api/v1/auth/whoami", headers={"Authorization": f"Bearer {token}"})
    assert who.status_code == 200
    assert who.json() == {"sub": "usr-op-1", "tenant_id": tenant_a, "roles": ["operator"]}


def test_rejects_invalid_and_tampered_tokens_with_401() -> None:
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    client, issuer = _build_test_client(tenant_a, tenant_b)

    assert client.get("/api/v1/cases").status_code == 401

    expired = issuer.issue_token(
        sub="u1", tenant_id=tenant_a, roles=["viewer"], expires_in_seconds=-10
    )
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {expired}"}).status_code
        == 401
    )

    wrong_iss = issuer.issue_token(
        sub="u1", tenant_id=tenant_a, roles=["viewer"], issuer_override="https://evil"
    )
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {wrong_iss}"}).status_code
        == 401
    )

    wrong_aud = issuer.issue_token(
        sub="u1", tenant_id=tenant_a, roles=["viewer"], audience_override="other"
    )
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {wrong_aud}"}).status_code
        == 401
    )

    unsigned = jwt.encode(
        {"sub": "u1", "tenant_id": tenant_a, "roles": ["viewer"]}, key="", algorithm="none"
    )
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {unsigned}"}).status_code
        == 401
    )

    valid = issuer.issue_token(sub="u1", tenant_id=tenant_a, roles=["viewer"])
    tampered = f"{valid[:-4]}zzzz"
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {tampered}"}).status_code
        == 401
    )

    bad_tid = issuer.issue_token(sub="u1", tenant_id="not-a-uuid", roles=["viewer"])
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {bad_tid}"}).status_code
        == 401
    )

    empty_roles = issuer.issue_token(sub="u1", tenant_id=tenant_a, roles=[])
    assert (
        client.get("/api/v1/cases", headers={"Authorization": f"Bearer {empty_roles}"}).status_code
        == 401
    )


def test_rbac_matrix_and_cross_tenant_header_spoof() -> None:
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    client, issuer = _build_test_client(tenant_a, tenant_b)
    policy = RbacPolicy.from_yaml(POLICY_PATH, base_dir=Path("."))
    guard = RbacGuard(policy)
    verifier = OidcVerifier(
        OidcSettings(
            issuer=ISSUER, audience=AUDIENCE, app_env="local_demo", static_jwks=issuer.jwks()
        )
    )

    viewer = verifier.verify_token(
        issuer.issue_token(sub="v1", tenant_id=tenant_a, roles=["viewer"])
    )
    operator = verifier.verify_token(
        issuer.issue_token(sub="o1", tenant_id=tenant_a, roles=["operator"])
    )
    approver = verifier.verify_token(
        issuer.issue_token(sub="a1", tenant_id=tenant_a, roles=["approver"])
    )
    admin = verifier.verify_token(
        issuer.issue_token(sub="ad1", tenant_id=tenant_a, roles=["tenant_admin"])
    )

    guard.authorize(viewer, "cases:read")
    with pytest.raises(Exception, match="denied"):
        guard.authorize(viewer, "actions:approve_standard")
    with pytest.raises(Exception, match="denied"):
        guard.authorize(viewer, "actions:propose")

    guard.authorize(operator, "cases:claim")
    guard.authorize(operator, "actions:propose")
    with pytest.raises(Exception, match="denied"):
        guard.authorize(operator, "actions:approve_high_value")

    guard.authorize(approver, "actions:approve_high_value")
    guard.authorize(approver, "actions:reject")
    with pytest.raises(Exception, match="denied"):
        guard.authorize(approver, "dlq:replay")

    guard.authorize(admin, "dlq:replay")
    guard.authorize(admin, "tenant:manage")

    token_a = issuer.issue_token(sub="v1", tenant_id=tenant_a, roles=["viewer"])
    spoof = client.get(
        "/api/v1/cases",
        headers={"Authorization": f"Bearer {token_a}", "X-Tenant-Id": tenant_b},
    )
    assert spoof.status_code == 403


def test_session_manager_blocks_superuser_and_invalid_tenant() -> None:
    with pytest.raises(SuperuserConnectionError):
        DatabaseSessionManager("postgresql+asyncpg://postgres:pw@127.0.0.1:5432/fow_test")
    with pytest.raises(InvalidTenantContextError):
        validate_tenant_id("   ")
    with pytest.raises(InvalidTenantContextError):
        validate_tenant_id("invalid-uuid")
