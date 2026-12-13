"""Unit tests for ActionEngine, Four-Eyes Dual-Control, SHA-256 audit chain, and Worker/DLQ."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from fow_platform.actions import (
    ActionConflictError,
    ActionEngine,
    ActionTypeCatalog,
    DualControlViolationError,
    InMemoryActionStore,
)
from fow_platform.db import verify_audit_chain
from fow_platform.shield import Principal, RbacGuard, RbacPolicy
from fow_platform.worker import InMemoryMockErp, InMemoryQueueBackend, OutboxJob, WritebackWorker


def _engine() -> tuple[ActionEngine, InMemoryActionStore]:
    catalog = ActionTypeCatalog.from_yaml(Path("catalog/action_types.yaml"), base_dir=Path("."))
    guard = RbacGuard(RbacPolicy.from_yaml(Path("catalog/rbac_policies.yaml"), base_dir=Path(".")))
    store = InMemoryActionStore()
    return ActionEngine(catalog, store, guard), store


@pytest.mark.asyncio
async def test_standard_action_single_approval_and_audit_chain() -> None:
    engine, store = _engine()
    tid = uuid4()
    op = Principal(sub="op-1", tenant_id=tid, roles=frozenset({"operator"}))
    appr = Principal(sub="appr-1", tenant_id=tid, roles=frozenset({"approver"}))

    proposed = await engine.propose_action(
        op,
        case_id=uuid4(),
        action_type="ESCALATE_SLA_BREACH",
        financial_impact=Decimal("2500.0000"),
        currency="BRL",
        payload={"priority": "P1"},
    )
    assert not proposed.requires_dual_control
    approved, outbox = await engine.approve_action(appr, action_id=proposed.id, expected_version=1)
    assert approved.status == "approved" and approved.version == 2 and outbox is not None
    assert len(store.outbox) == 1

    ok, msg = await engine.verify_tenant_audit_chain(appr)
    assert ok, msg
    tampered = replace(store.audit_events[1], payload={"tampered": True})
    assert not verify_audit_chain([store.audit_events[0], tampered])[0]


@pytest.mark.asyncio
async def test_four_eyes_dual_control_blocks_self_and_duplicate_approvers() -> None:
    engine, _ = _engine()
    tid = uuid4()
    creator = Principal(sub="dual-actor", tenant_id=tid, roles=frozenset({"operator", "approver"}))
    appr1 = Principal(sub="appr-1", tenant_id=tid, roles=frozenset({"approver"}))
    appr2 = Principal(sub="appr-2", tenant_id=tid, roles=frozenset({"approver"}))

    proposed = await engine.propose_action(
        creator,
        case_id=uuid4(),
        action_type="APPROVE_FISCAL_CORRECTION",
        financial_impact=Decimal("10000.0000"),
        currency="BRL",
        payload={"cfop": "5102"},
    )
    assert proposed.requires_dual_control
    with pytest.raises(DualControlViolationError):
        await engine.approve_action(creator, action_id=proposed.id, expected_version=1)

    stage1, outbox1 = await engine.approve_action(appr1, action_id=proposed.id, expected_version=1)
    assert stage1.status == "pending_second_approval" and stage1.version == 2 and outbox1 is None
    with pytest.raises(ActionConflictError):
        await engine.approve_action(appr2, action_id=proposed.id, expected_version=1)
    with pytest.raises(DualControlViolationError):
        await engine.approve_action(appr1, action_id=proposed.id, expected_version=2)

    final, outbox2 = await engine.approve_action(appr2, action_id=proposed.id, expected_version=2)
    assert (
        final.status == "approved" and final.second_approver_sub == "appr-2" and outbox2 is not None
    )


@pytest.mark.asyncio
async def test_worker_retries_dlq_replay_and_idempotent_concurrent_dispatch() -> None:
    queue, erp = InMemoryQueueBackend(), InMemoryMockErp(fail_times=2)
    worker = WritebackWorker(queue, erp, max_attempts=2, base_backoff_seconds=0.001)
    job = OutboxJob(
        str(uuid4()),
        str(uuid4()),
        str(uuid4()),
        "tenant:action:APPROVE_FISCAL_CORRECTION",
        "mock-erp",
        {"amount": "15000.0000"},
    )
    await queue.enqueue(job.to_json())
    assert await worker.process_one("w1") == "requeued"
    assert await worker.process_one("w1") == "dlq"
    assert await queue.dlq_length() == 1 and erp.effects_count == 0

    assert await queue.replay_dlq() == 1
    assert await worker.process_one("w1") == "dispatched"
    assert erp.effects_count == 1

    for _ in range(4):
        await queue.enqueue(job.to_json())
    await asyncio.gather(*(worker.process_one(f"w-{i}") for i in range(4)))
    assert erp.effects_count == 1
