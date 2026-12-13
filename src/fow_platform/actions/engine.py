"""ActionTypes catalog, Four-Eyes dual-control engine, and ACID outbox/audit persistence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

import yaml
from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from fow_platform.db.audit import GENESIS_HASH, AuditRecord, compute_event_hash, verify_audit_chain
from fow_platform.db.models import AuditEvent, ProposedAction, WritebackOutbox
from fow_platform.db.session import DatabaseSessionManager
from fow_platform.shield.oidc import Principal
from fow_platform.shield.path_shield import ClientPathShield
from fow_platform.shield.rbac import RbacGuard


class ActionError(Exception):
    """Base error for operational action lifecycle failures."""


class UnknownActionTypeError(ActionError):
    """Raised when an action_type is not registered in catalog/action_types.yaml."""


class ActionConflictError(ActionError):
    """Raised on missing action or optimistic locking version mismatch."""


class ActionStateError(ActionError):
    """Raised when an action transition is invalid for its current status."""


class DualControlViolationError(ActionError):
    """Raised when Four-Eyes separation of duties is violated."""


@dataclass(frozen=True)
class ActionTypeSpec:
    """Declarative specification for an operational Action Type."""

    name: str
    target_system: str
    dual_control_threshold: Decimal
    standard_permission: str
    high_value_permission: str


@dataclass(frozen=True)
class ActionTypeCatalog:
    """Immutable catalog of allowed operational Action Types."""

    specs: dict[str, ActionTypeSpec]

    @classmethod
    def from_yaml(cls, path: Path, base_dir: Path | None = None) -> ActionTypeCatalog:
        shield = ClientPathShield((base_dir or path.parent).resolve())
        raw = yaml.safe_load(shield.validate(path.resolve()).read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("action_types"), dict):
            raise ValueError("action_types.yaml must contain an 'action_types' mapping.")
        return cls(
            specs={
                k: ActionTypeSpec(
                    k,
                    str(c["target_system"]),
                    Decimal(str(c["dual_control_threshold"])),
                    str(c["standard_permission"]),
                    str(c["high_value_permission"]),
                )
                for k, c in raw["action_types"].items()
            }
        )

    def get(self, action_type: str) -> ActionTypeSpec:
        spec = self.specs.get(action_type)
        if spec is None:
            raise UnknownActionTypeError(f"Unknown action_type '{action_type}'.")
        return spec


@dataclass(frozen=True)
class ActionRecord:
    """Domain projection of a proposed operational action."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    action_type: str
    status: str
    financial_impact: Decimal
    currency: str
    payload: dict[str, Any]
    creator_sub: str
    first_approver_sub: str | None
    second_approver_sub: str | None
    requires_dual_control: bool
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OutboxRecord:
    """Domain projection of a writeback outbox item."""

    id: UUID
    tenant_id: UUID
    action_id: UUID
    idempotency_key: str
    target_system: str
    payload: dict[str, Any]
    status: str
    attempts: int
    created_at: datetime


@dataclass(frozen=True)
class ActionTransition:
    """Atomic transition spec applied to ProposedAction + optional Outbox + AuditEvent."""

    tenant_id: UUID
    action_id: UUID
    expected_version: int
    new_status: str
    first_approver_sub: str | None
    second_approver_sub: str | None
    actor_sub: str
    event_type: str
    event_payload: dict[str, Any]
    outbox: OutboxRecord | None = None


class ActionStore(Protocol):
    """Persistence contract for atomic action, outbox, and audit-chain operations."""

    async def create_action(
        self, action: ActionRecord, *, actor_sub: str, event_payload: dict[str, Any]
    ) -> ActionRecord: ...
    async def get_action(self, tenant_id: UUID, action_id: UUID) -> ActionRecord: ...
    async def transition_action(self, tr: ActionTransition) -> ActionRecord: ...
    async def list_audit_events(self, tenant_id: UUID) -> list[AuditRecord]: ...


def _from_orm(cls: type[Any], row: Any) -> Any:
    return cls(**{f.name: getattr(row, f.name) for f in fields(cls)})


def _new_audit(
    prev_hash: str,
    tid: UUID,
    eid: UUID,
    etype: str,
    actor: str,
    payload: dict[str, Any],
    now: datetime,
) -> AuditRecord:
    digest = compute_event_hash(
        prev_hash=prev_hash,
        tenant_id=tid,
        entity_type="proposed_action",
        entity_id=eid,
        event_type=etype,
        actor_sub=actor,
        payload=payload,
        created_at=now,
    )
    return AuditRecord(
        uuid4(), tid, "proposed_action", eid, etype, actor, payload, prev_hash, digest, now
    )


class PostgresActionStore:
    """ACID PostgreSQL store executing inside tenant_session under FORCE RLS."""

    def __init__(self, session_manager: DatabaseSessionManager) -> None:
        self._sessions = session_manager

    @staticmethod
    async def _last_hash(session: AsyncSession) -> str:
        stmt = (
            select(AuditEvent.event_hash)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
        return (await session.scalars(stmt)).first() or GENESIS_HASH

    async def create_action(
        self, action: ActionRecord, *, actor_sub: str, event_payload: dict[str, Any]
    ) -> ActionRecord:
        async with self._sessions.tenant_session(action.tenant_id) as session:
            prev_hash = await self._last_hash(session)
            row = ProposedAction(**asdict(action))
            session.add(row)
            await session.flush()
            rec = _new_audit(
                prev_hash,
                action.tenant_id,
                action.id,
                "action.proposed",
                actor_sub,
                event_payload,
                action.created_at,
            )
            session.add(AuditEvent(**asdict(rec)))
            res: ActionRecord = _from_orm(ActionRecord, row)
            return res

    async def get_action(self, tenant_id: UUID, action_id: UUID) -> ActionRecord:
        async with self._sessions.tenant_session(tenant_id) as session:
            stmt = select(ProposedAction).where(ProposedAction.id == action_id)
            row = (await session.scalars(stmt)).first()
            if row is None:
                raise ActionConflictError(f"Action '{action_id}' not found.")
            res: ActionRecord = _from_orm(ActionRecord, row)
            return res

    async def transition_action(self, tr: ActionTransition) -> ActionRecord:
        now = datetime.now(UTC)
        async with self._sessions.tenant_session(tr.tenant_id) as session:
            stmt = (
                update(ProposedAction)
                .where(
                    and_(
                        ProposedAction.id == tr.action_id,
                        ProposedAction.version == tr.expected_version,
                    )
                )
                .values(
                    status=tr.new_status,
                    first_approver_sub=tr.first_approver_sub,
                    second_approver_sub=tr.second_approver_sub,
                    version=tr.expected_version + 1,
                    updated_at=now,
                )
                .returning(ProposedAction)
            )
            updated = (await session.scalars(stmt)).first()
            if updated is None:
                raise ActionConflictError("Action not found or version conflict detected.")
            if tr.outbox is not None:
                session.add(
                    WritebackOutbox(**asdict(tr.outbox), next_attempt_at=now, updated_at=now)
                )
            prev_hash = await self._last_hash(session)
            rec = _new_audit(
                prev_hash,
                tr.tenant_id,
                tr.action_id,
                tr.event_type,
                tr.actor_sub,
                tr.event_payload,
                now,
            )
            session.add(AuditEvent(**asdict(rec)))
            res: ActionRecord = _from_orm(ActionRecord, updated)
            return res

    async def list_audit_events(self, tenant_id: UUID) -> list[AuditRecord]:
        async with self._sessions.tenant_session(tenant_id) as session:
            stmt = select(AuditEvent).order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
            return [_from_orm(AuditRecord, r) for r in (await session.scalars(stmt)).all()]


class InMemoryActionStore:
    """In-memory atomic store for fast unit tests."""

    def __init__(self) -> None:
        self.actions: dict[UUID, ActionRecord] = {}
        self.outbox: list[OutboxRecord] = []
        self.audit_events: list[AuditRecord] = []

    def _append(
        self, tid: UUID, eid: UUID, etype: str, actor: str, payload: dict[str, Any], now: datetime
    ) -> None:
        prev = next(
            (e.event_hash for e in reversed(self.audit_events) if e.tenant_id == tid), GENESIS_HASH
        )
        self.audit_events.append(_new_audit(prev, tid, eid, etype, actor, payload, now))

    async def create_action(
        self, action: ActionRecord, *, actor_sub: str, event_payload: dict[str, Any]
    ) -> ActionRecord:
        self.actions[action.id] = action
        self._append(
            action.tenant_id,
            action.id,
            "action.proposed",
            actor_sub,
            event_payload,
            action.created_at,
        )
        return action

    async def get_action(self, tenant_id: UUID, action_id: UUID) -> ActionRecord:
        rec = self.actions.get(action_id)
        if rec is None or rec.tenant_id != tenant_id:
            raise ActionConflictError(f"Action '{action_id}' not found.")
        return rec

    async def transition_action(self, tr: ActionTransition) -> ActionRecord:
        cur = await self.get_action(tr.tenant_id, tr.action_id)
        if cur.version != tr.expected_version:
            raise ActionConflictError("Action version conflict detected.")
        now = datetime.now(UTC)
        updated = replace(
            cur,
            status=tr.new_status,
            first_approver_sub=tr.first_approver_sub,
            second_approver_sub=tr.second_approver_sub,
            version=cur.version + 1,
            updated_at=now,
        )
        self.actions[tr.action_id] = updated
        if tr.outbox is not None:
            self.outbox.append(tr.outbox)
        self._append(tr.tenant_id, tr.action_id, tr.event_type, tr.actor_sub, tr.event_payload, now)
        return updated

    async def list_audit_events(self, tenant_id: UUID) -> list[AuditRecord]:
        return [e for e in self.audit_events if e.tenant_id == tenant_id]


class ActionEngine:
    """Orchestrates action proposals, Four-Eyes Dual-Control, and transactional outbox creation."""

    def __init__(
        self, catalog: ActionTypeCatalog, store: ActionStore, rbac_guard: RbacGuard
    ) -> None:
        self._catalog, self._store, self._rbac = catalog, store, rbac_guard

    async def propose_action(
        self,
        principal: Principal,
        *,
        case_id: UUID,
        action_type: str,
        financial_impact: Decimal,
        currency: str,
        payload: dict[str, Any],
    ) -> ActionRecord:
        self._rbac.authorize(principal, "actions:propose")
        spec = self._catalog.get(action_type)
        now = datetime.now(UTC)
        action = ActionRecord(
            uuid4(),
            principal.tenant_id,
            case_id,
            spec.name,
            "proposed",
            financial_impact,
            currency,
            payload,
            principal.sub,
            None,
            None,
            financial_impact >= spec.dual_control_threshold,
            1,
            now,
            now,
        )
        return await self._store.create_action(
            action,
            actor_sub=principal.sub,
            event_payload={"action_type": spec.name, "financial_impact": str(financial_impact)},
        )

    async def approve_action(
        self, principal: Principal, *, action_id: UUID, expected_version: int
    ) -> tuple[ActionRecord, OutboxRecord | None]:
        cur = await self._store.get_action(principal.tenant_id, action_id)
        spec = self._catalog.get(cur.action_type)
        perm = spec.high_value_permission if cur.requires_dual_control else spec.standard_permission
        self._rbac.authorize(principal, perm, target_tenant_id=cur.tenant_id)
        if cur.version != expected_version:
            raise ActionConflictError("Action version conflict detected.")

        if cur.requires_dual_control:
            if principal.sub == cur.creator_sub:
                raise DualControlViolationError(
                    "Action creator cannot approve dual-control action."
                )
            if cur.status == "proposed":
                tr = ActionTransition(
                    cur.tenant_id,
                    cur.id,
                    expected_version,
                    "pending_second_approval",
                    principal.sub,
                    None,
                    principal.sub,
                    "action.first_approved",
                    {"stage": 1},
                )
                return await self._store.transition_action(tr), None
            if cur.status != "pending_second_approval":
                raise ActionStateError(f"Cannot approve action in status '{cur.status}'.")
            if principal.sub == cur.first_approver_sub:
                raise DualControlViolationError("Second approver must differ from first approver.")
            first_approver, second_approver = cur.first_approver_sub, principal.sub
        else:
            if cur.status != "proposed":
                raise ActionStateError(f"Cannot approve action in status '{cur.status}'.")
            first_approver, second_approver = principal.sub, None

        outbox = OutboxRecord(
            uuid4(),
            cur.tenant_id,
            cur.id,
            f"{cur.tenant_id}:{cur.id}:{cur.action_type}",
            spec.target_system,
            cur.payload,
            "pending",
            0,
            datetime.now(UTC),
        )
        tr = ActionTransition(
            cur.tenant_id,
            cur.id,
            expected_version,
            "approved",
            first_approver,
            second_approver,
            principal.sub,
            "action.approved",
            {"idempotency_key": outbox.idempotency_key},
            outbox,
        )
        return await self._store.transition_action(tr), outbox

    async def reject_action(
        self, principal: Principal, *, action_id: UUID, expected_version: int, reason: str
    ) -> ActionRecord:
        cur = await self._store.get_action(principal.tenant_id, action_id)
        self._rbac.authorize(principal, "actions:reject", target_tenant_id=cur.tenant_id)
        if cur.status not in {"proposed", "pending_second_approval"}:
            raise ActionStateError(f"Cannot reject action in status '{cur.status}'.")
        return await self._store.transition_action(
            ActionTransition(
                cur.tenant_id,
                cur.id,
                expected_version,
                "rejected",
                cur.first_approver_sub,
                cur.second_approver_sub,
                principal.sub,
                "action.rejected",
                {"reason": reason},
            )
        )

    async def verify_tenant_audit_chain(self, principal: Principal) -> tuple[bool, str]:
        self._rbac.authorize(principal, "audit:verify")
        return verify_audit_chain(await self._store.list_audit_events(principal.tenant_id))
