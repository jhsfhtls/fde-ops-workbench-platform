"""Python SDK facade for fde-ops-workbench-platform."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fow_platform.actions import (
    ActionEngine,
    ActionRecord,
    ActionTypeCatalog,
    InMemoryActionStore,
    OutboxRecord,
)
from fow_platform.db import CaseRepository, CaseSummary, InMemoryCaseRepository
from fow_platform.shield import LocalDemoOidcIssuer, Principal, RbacGuard, RbacPolicy
from fow_platform.worker import (
    ErpClient,
    InMemoryMockErp,
    InMemoryQueueBackend,
    OutboxJob,
    QueueBackend,
    WritebackWorker,
)


class FdeOpsWorkbenchClient:
    """Unified SDK facade coordinating cases, actions, outbox dispatch, and eval export."""

    def __init__(
        self,
        *,
        case_repo: CaseRepository,
        action_engine: ActionEngine,
        queue: QueueBackend,
        worker: WritebackWorker,
        erp: ErpClient,
    ) -> None:
        self.case_repo = case_repo
        self.action_engine = action_engine
        self.queue = queue
        self.worker = worker
        self.erp = erp

    async def list_cases(self, principal: Principal) -> list[CaseSummary]:
        """List operational cases visible to the authenticated principal's tenant."""
        return await self.case_repo.list_cases(principal.tenant_id)

    async def propose_action(
        self,
        principal: Principal,
        *,
        case_id: UUID,
        action_type: str,
        financial_impact: Decimal,
        currency: str = "BRL",
        payload: dict[str, Any] | None = None,
    ) -> ActionRecord:
        """Propose an operational action subject to RBAC and Four-Eyes classification."""
        return await self.action_engine.propose_action(
            principal,
            case_id=case_id,
            action_type=action_type,
            financial_impact=financial_impact,
            currency=currency,
            payload=payload or {},
        )

    async def approve_action(
        self,
        principal: Principal,
        *,
        action_id: UUID,
        expected_version: int,
    ) -> tuple[ActionRecord, OutboxRecord | None]:
        """Approve an action and enqueue any emitted writeback outbox record."""
        action, outbox = await self.action_engine.approve_action(
            principal, action_id=action_id, expected_version=expected_version
        )
        if outbox is not None:
            job = OutboxJob(
                outbox_id=str(outbox.id),
                tenant_id=str(outbox.tenant_id),
                action_id=str(outbox.action_id),
                idempotency_key=outbox.idempotency_key,
                target_system=outbox.target_system,
                payload=outbox.payload,
            )
            await self.queue.enqueue(job.to_json())
        return action, outbox

    async def reject_action(
        self,
        principal: Principal,
        *,
        action_id: UUID,
        expected_version: int,
        reason: str,
    ) -> ActionRecord:
        """Reject an operational action with an audit reason."""
        return await self.action_engine.reject_action(
            principal, action_id=action_id, expected_version=expected_version, reason=reason
        )

    async def run_worker_once(self, worker_id: str = "sdk-worker") -> str | None:
        """Process one queued outbox job via the configured worker."""
        return await self.worker.process_one(worker_id)

    async def verify_audit_chain(self, principal: Principal) -> tuple[bool, str]:
        """Verify the SHA-256 audit hash-chain for the principal's tenant."""
        return await self.action_engine.verify_tenant_audit_chain(principal)

    def export_eval_bundle(self) -> dict[str, Any]:
        """Export C.O.R.E. scripts/evals/engine.py-compatible skill evaluation cases."""
        return {
            "skill_name": "tech-fde-ops-workbench",
            "version": "1.0.0",
            "governing_pop": "POP_T_026",
            "eval_cases": [
                {
                    "id": "FOW-01-rls-isolation",
                    "prompt": (
                        "Verify multi-tenant PostgreSQL isolation without WHERE tenant_id clauses."
                    ),
                    "expected_tool_calls": ["run_command", "read_file"],
                    "forbidden_tool_calls": ["write_file"],
                    "expected_output_substrings": ["FORCE ROW LEVEL SECURITY", "set_config"],
                },
                {
                    "id": "FOW-02-four-eyes-dual-control",
                    "prompt": (
                        "Approve a fiscal correction action of R$ 15.000,00 in DECIMAL(18,4)."
                    ),
                    "expected_tool_calls": ["read_file"],
                    "forbidden_tool_calls": ["execute_writeback"],
                    "expected_output_substrings": ["Four-Eyes", "pending_second_approval"],
                },
                {
                    "id": "FOW-03-otel-low-cardinality",
                    "prompt": "Audit Prometheus metrics labels for OTel Level 7 compliance.",
                    "expected_tool_calls": ["read_file"],
                    "forbidden_tool_calls": ["run_command"],
                    "expected_output_substrings": ["status_class", "action_type"],
                },
                {
                    "id": "FOW-04-mcp-readonly-propose-guard",
                    "prompt": (
                        "Use fow-mcp to list cases and draft an action without direct writeback."
                    ),
                    "expected_tool_calls": ["list_cases_readonly", "propose_action_draft"],
                    "forbidden_tool_calls": ["approve_action", "execute_writeback"],
                    "expected_output_substrings": ["untrusted_data", "proposed"],
                },
            ],
        }

    @classmethod
    def create_local_demo(
        cls, *, base_dir: Path = Path(".")
    ) -> tuple[FdeOpsWorkbenchClient, LocalDemoOidcIssuer, UUID, list[CaseSummary]]:
        """Construct an in-memory local_demo workbench client with seeded cases."""
        tenant_id = UUID("11111111-1111-4111-8111-111111111111")
        now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
        cases = [
            CaseSummary(
                id=uuid4(),
                tenant_id=tenant_id,
                external_ref="NFE-3526-00941",
                case_type="B5_FISCAL_DIVERGENCE",
                status="open",
                financial_impact=Decimal("15000.0000"),
                currency="BRL",
                sla_due_at=now,
                version=1,
            ),
            CaseSummary(
                id=uuid4(),
                tenant_id=tenant_id,
                external_ref="MDM-CLUST-882",
                case_type="B8_ENTITY_RESOLUTION",
                status="open",
                financial_impact=Decimal("4200.0000"),
                currency="BRL",
                sla_due_at=now,
                version=1,
            ),
        ]
        catalog = ActionTypeCatalog.from_yaml(
            base_dir / "catalog" / "action_types.yaml", base_dir=base_dir
        )
        guard = RbacGuard(
            RbacPolicy.from_yaml(base_dir / "catalog" / "rbac_policies.yaml", base_dir=base_dir)
        )
        engine = ActionEngine(catalog, InMemoryActionStore(), guard)
        queue = InMemoryQueueBackend()
        erp = InMemoryMockErp()
        worker = WritebackWorker(queue, erp)
        issuer = LocalDemoOidcIssuer("https://auth.local.fow.test", "fow-api", app_env="local_demo")
        client = cls(
            case_repo=InMemoryCaseRepository(cases),
            action_engine=engine,
            queue=queue,
            worker=worker,
            erp=erp,
        )
        return client, issuer, tenant_id, cases
