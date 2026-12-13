"""Adversarial integration test: Postgres 16 ACID outbox + Redis 7 concurrent idempotency."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from fow_platform.actions import ActionEngine, ActionTypeCatalog, PostgresActionStore
from fow_platform.db import DatabaseSessionManager
from fow_platform.shield import Principal, RbacGuard, RbacPolicy
from fow_platform.worker import InMemoryMockErp, OutboxJob, RedisQueueBackend, WritebackWorker

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_postgres_acid_outbox_audit_chain_and_redis_concurrent_idempotency() -> None:
    db_url = os.environ.get("FOW_TEST_APP_DATABASE_URL", "").strip()
    redis_url = os.environ.get("FOW_TEST_REDIS_URL", "").strip()
    if not db_url or not redis_url:
        pytest.skip("FOW_TEST_APP_DATABASE_URL / FOW_TEST_REDIS_URL not set.")

    manager = DatabaseSessionManager(db_url)
    queue = RedisQueueBackend(redis_url, namespace=f"fow:test:{uuid4().hex[:8]}")
    erp = InMemoryMockErp()
    tenant_id, case_id = uuid4(), uuid4()

    try:
        now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
        async with manager.tenant_session(tenant_id) as session:
            sql = (
                "INSERT INTO operational_cases (id, tenant_id, external_ref, case_type, status, "
                "financial_impact, currency, sla_due_at, evidence, version, "
                "created_at, updated_at) "
                "VALUES (:id, :tid, 'NF-HIGH-1', 'fiscal_divergence', 'open', 15000.0000, 'BRL', "
                ":sla, CAST(:ev AS jsonb), 1, :now, :now)"
            )
            await session.execute(
                text(sql),
                {
                    "id": case_id,
                    "tid": tenant_id,
                    "sla": now,
                    "ev": json.dumps({"nfe": "1"}),
                    "now": now,
                },
            )

        catalog = ActionTypeCatalog.from_yaml(Path("catalog/action_types.yaml"), base_dir=Path("."))
        guard = RbacGuard(
            RbacPolicy.from_yaml(Path("catalog/rbac_policies.yaml"), base_dir=Path("."))
        )
        engine = ActionEngine(catalog, PostgresActionStore(manager), guard)

        op = Principal(sub="op-ci", tenant_id=tenant_id, roles=frozenset({"operator"}))
        a1 = Principal(sub="appr-ci-1", tenant_id=tenant_id, roles=frozenset({"approver"}))
        a2 = Principal(sub="appr-ci-2", tenant_id=tenant_id, roles=frozenset({"approver"}))

        prop = await engine.propose_action(
            op,
            case_id=case_id,
            action_type="APPROVE_FISCAL_CORRECTION",
            financial_impact=Decimal("15000.0000"),
            currency="BRL",
            payload={"icms": "15000.0000"},
        )
        s1, o1 = await engine.approve_action(a1, action_id=prop.id, expected_version=1)
        assert o1 is None
        final, outbox = await engine.approve_action(a2, action_id=s1.id, expected_version=2)
        assert final.status == "approved" and outbox is not None
        assert (await engine.verify_tenant_audit_chain(a2))[0]

        job = OutboxJob(
            str(outbox.id),
            str(tenant_id),
            str(final.id),
            outbox.idempotency_key,
            outbox.target_system,
            outbox.payload,
        )
        for _ in range(5):
            await queue.enqueue(job.to_json())
        worker = WritebackWorker(queue, erp)
        await asyncio.gather(*(worker.process_one(f"w-{i}") for i in range(5)))
        while await queue.queue_length() > 0:
            await worker.process_one("drain")
        assert erp.effects_count == 1 and await queue.queue_length() == 0
    finally:
        await queue.close()
        await manager.dispose()
