"""Adversarial integration tests proving physical PostgreSQL 16 FORCE RLS isolation."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fow_platform.api import create_app
from fow_platform.db import DatabaseSessionManager, PostgresCaseRepository
from fow_platform.shield import (
    LocalDemoOidcIssuer,
    OidcSettings,
    OidcVerifier,
    RbacGuard,
    RbacPolicy,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _get_app_db_url() -> str:
    url = os.environ.get("FOW_TEST_APP_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("FOW_TEST_APP_DATABASE_URL is not set; skipping live Postgres RLS tests.")
    return url


async def _seed_case(
    manager: DatabaseSessionManager,
    *,
    case_id: UUID,
    tenant_id: UUID,
    external_ref: str,
    impact: Decimal,
) -> None:
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
    async with manager.tenant_session(tenant_id) as session:
        await session.execute(
            text(
                """
                INSERT INTO operational_cases (
                    id, tenant_id, external_ref, case_type, status,
                    financial_impact, currency, sla_due_at, evidence, version,
                    created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, :external_ref, 'fiscal_divergence', 'open',
                    :impact, 'BRL', :sla_due_at, CAST(:evidence AS jsonb), 1,
                    :created_at, :updated_at
                )
                """
            ),
            {
                "id": case_id,
                "tenant_id": tenant_id,
                "external_ref": external_ref,
                "impact": impact,
                "sla_due_at": now,
                "evidence": json.dumps({"source": "b5-nfe"}),
                "created_at": now,
                "updated_at": now,
            },
        )


async def test_postgres_force_rls_blocks_cross_tenant_reads_and_mutations() -> None:
    manager = DatabaseSessionManager(_get_app_db_url())
    tenant_a, tenant_b = uuid4(), uuid4()
    case_a, case_b = uuid4(), uuid4()

    try:
        await _seed_case(
            manager,
            case_id=case_a,
            tenant_id=tenant_a,
            external_ref="NF-A1",
            impact=Decimal("5000.0000"),
        )
        await _seed_case(
            manager,
            case_id=case_b,
            tenant_id=tenant_b,
            external_ref="NF-B1",
            impact=Decimal("15000.0000"),
        )

        # 1. Raw SELECT with NO WHERE clause inside Tenant A context returns 0 rows of Tenant B
        async with manager.tenant_session(tenant_a) as session:
            rows = (
                await session.execute(text("SELECT id, tenant_id FROM operational_cases"))
            ).all()
            returned_ids = {row[0] for row in rows}
            returned_tenants = {row[1] for row in rows}
            assert case_a in returned_ids
            assert case_b not in returned_ids
            assert returned_tenants == {tenant_a}

        # 2. Raw SELECT without app.current_tenant_id returns 0 rows (fail-closed)
        async with manager.raw_session() as session:
            rows = (await session.execute(text("SELECT id FROM operational_cases"))).all()
            assert rows == []

        # 3. Adversarial cross-tenant INSERT inside Tenant A context rejected by WITH CHECK
        with pytest.raises(DBAPIError):
            await _seed_case_with_spoofed_context(
                manager, session_tenant=tenant_a, row_tenant=tenant_b
            )

        # 4. Adversarial cross-tenant UPDATE inside Tenant A context affects 0 rows
        async with manager.tenant_session(tenant_a) as session:
            res = await session.execute(
                text(
                    "UPDATE operational_cases SET status = 'hijacked' "
                    "WHERE id = :target_id RETURNING id"
                ),
                {"target_id": case_b},
            )
            assert res.all() == []

        async with manager.tenant_session(tenant_b) as session:
            status = (
                await session.execute(
                    text("SELECT status FROM operational_cases WHERE id = :target_id"),
                    {"target_id": case_b},
                )
            ).scalar_one()
            assert status == "open"

        # 5. Append-only audit_events blocks DELETE for fow_app_user
        with pytest.raises(DBAPIError):
            async with manager.tenant_session(tenant_a) as session:
                await session.execute(text("DELETE FROM audit_events"))

        # 6. End-to-end API + PostgresCaseRepository isolation
        issuer = LocalDemoOidcIssuer(
            issuer="https://auth.ci.test", audience="fow-api", app_env="local_demo"
        )
        verifier = OidcVerifier(
            OidcSettings(
                issuer="https://auth.ci.test",
                audience="fow-api",
                app_env="local_demo",
                static_jwks=issuer.jwks(),
            )
        )
        guard = RbacGuard(
            RbacPolicy.from_yaml(Path("catalog/rbac_policies.yaml"), base_dir=Path("."))
        )
        app = create_app(verifier, guard, PostgresCaseRepository(manager))

        tok_a = issuer.issue_token(sub="op-a", tenant_id=tenant_a, roles=["operator"])
        tok_b = issuer.issue_token(sub="op-b", tenant_id=tenant_b, roles=["operator"])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp_a = await client.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok_a}"})
            resp_b = await client.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok_b}"})

        assert resp_a.status_code == 200
        assert {item["id"] for item in resp_a.json()["items"]} == {str(case_a)}
        assert resp_b.status_code == 200
        assert {item["id"] for item in resp_b.json()["items"]} == {str(case_b)}
    finally:
        await manager.dispose()


async def _seed_case_with_spoofed_context(
    manager: DatabaseSessionManager, *, session_tenant: UUID, row_tenant: UUID
) -> None:
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
    async with manager.tenant_session(session_tenant) as session:
        await session.execute(
            text(
                """
                INSERT INTO operational_cases (
                    id, tenant_id, external_ref, case_type, status,
                    financial_impact, currency, sla_due_at, evidence, version,
                    created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, 'SPOOF', 'fiscal_divergence', 'open',
                    100.0000, 'BRL', :sla_due_at, CAST('{}' AS jsonb), 1,
                    :created_at, :updated_at
                )
                """
            ),
            {
                "id": uuid4(),
                "tenant_id": row_tenant,
                "sla_due_at": now,
                "created_at": now,
                "updated_at": now,
            },
        )
